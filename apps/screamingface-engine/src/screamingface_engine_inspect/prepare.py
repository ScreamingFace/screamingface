# pyright: reportMissingImports=false
# WHY file-level: this module imports the `inspect` extra's packages, absent in the
# default (extra-less) install the typecheck gate runs against. Only unresolved-import
# reporting is relaxed; every other diagnostic stays on, and with the extra installed
# these imports type-check normally.
"""Prepare the imported benchmarks' assets: public prompts and private Grading Material.

Run at IMAGE BUILD time, never at run time (OME-925): a Job's rootfs is read-only and
holds no HuggingFace credential, so every artifact exists before a run starts. Every
fetch happens here, at the declaration's pinned commits, and the Case Digest seals what it
produced; the dataset owner's gating or drift cannot change a published benchmark.

Emits, per benchmark::

    <out>/board.json         {"schema", "case_count", "cases_bytes", "modalities",
                             "cases_sha256"} — v3 (OME-1803): the sorted non-text input
                             types the Cases need, bound to cases.json by its SHA-256
    <out>/cases.offsets      (offset, length) of each cases.json row, 16 bytes per Case
    <out>/cases.json         [{"id", "case_id", "input"}] — ALL a client sees; written
                             last (the completion marker), after its index (OME-1790)
    <out>/targets/<id>.json  {"target": ..., "choices": [...]?} — private; read by the
                             aggregate (the scorer adapter's grading material) and the
                             draft-feedback offer

ONE path serves every Imported Benchmark since OME-1460: a benchmark is a
:class:`TaskReplayCasesSpec` DATA entry in :data:`TASK_REPLAY_CASES`, and Case Preparation
calls the eval's own task function (task_replay.py) with the declaration's Hub commits and
seeds forced; capture renders each Sample through the Task's own solvers. Nothing here
reimplements inspect, so an Imported Benchmark's content is exactly what the eval sends.
Importing another eval means adding one declaration, zero new functions.

INVARIANT — the Sample coming back from the eval's ``record_to_sample`` crosses ONE
validated boundary (:func:`_validated_answer_key`): a malformed row fails the whole prepare
by case number, never prepares a half-keyed or unkeyed benchmark.

INVARIANT — ``cases.json`` carries NO Grading Material. The client receives ids and
prompts; the answer key stays in the image.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any

from screamingface_engine.benchmarks.board_store import (
    BOARD_FILE,
    CASES_FILE,
    OFFSETS_FILE,
    BoardFiles,
    encode_board,
)
from screamingface_engine.benchmarks.case_ids import (
    CASE_IDS_FILE,
    CaseIdRow,
    CaseIdTable,
    IdKind,
    choice_order_sha256,
    encode_case_ids,
    prompt_sha256,
)
from screamingface_engine.benchmarks.deployment import BenchmarkAssetPreparationError

if TYPE_CHECKING:
    from inspect_ai.dataset import Sample


class PrepareError(BenchmarkAssetPreparationError):
    """The build refuses to prepare these assets. Always says which row and why."""


#: The build-time switch that lets a PR build skip gated benchmarks instead of failing.
SKIP_BENCHMARKS_NEEDING_HF_TOKEN_ENV = "SCREAMINGFACE_SKIP_BENCHMARKS_NEEDING_HF_TOKEN"

#: Written into a skipped gated bundle, so the runtime can say WHY the benchmark has no
#: questions instead of a bare "cases are unavailable" (review on PR #1112).
SKIPPED_MARKER = "SKIPPED"

#: One prepared Case as the writer writes it: the public ``case`` row of ``cases.json``
#: and its private ``grading_material`` record (``targets/<id>.json``).
type PreparedCase = dict[str, dict[str, Any]]


#: Where inspect's own scorers live (match, choice, model_graded_qa, …). None of them reads
#: the Sample metadata (D11), and every one that grades without a judge compares the reply
#: against the answer key (R19). The one spelling both rules check.
INSPECT_SCORER_PREFIX: str = "inspect_ai.scorer:"

#: The license value the importer writes when it cannot read a cleared one; a test refuses
#: a Task-replay declaration that still carries it (spec R7). The owner decides each license.
LICENSE_TODO: str = "TODO"


@dataclass(frozen=True)
class TaskReplayCasesSpec:
    """One Task-replay Imported Benchmark's Case Preparation, as pure data (OME-1273).

    The Cases come from calling the eval's own task function (``task``, a ``"module:attr"``
    reference, called with ``task_args``); building its Task loads the dataset, and each
    Sample is rendered by capture (:mod:`screamingface_engine_inspect.capture`): the Task's
    own solvers run up to their first ``generate``, which records the prompt instead of
    calling a model. No evaluation runs: no ``eval()``, scorer, model or Judge. No dataset
    pin applies, so ``case_count`` and ``case_digest`` are CAPTURED at import and Case
    Preparation serves nothing unless both match. WHY no template fields: the eval's own
    solvers render the prompt, so nothing here could describe it better than they do.
    """

    task: str
    case_count: int
    case_digest: str
    task_args: dict[str, Any] | None = None
    keep_sample_metadata: bool = False
    has_answer_key: bool = True
    #: Some Cases legitimately have no key and the eval's own scorer reads the emptiness as
    #: a fact (contracteval: no related clause, so the right reply abstains). An empty key
    #: is then accepted and frozen as the Sample held it; keyed Cases are validated as today.
    #: Assembly allows it only beside the eval's own judge-free scorer (OME-1527, R5). No
    #: identity pin: the Case Digest seals the empty keys, as it does for has_answer_key.
    empty_answer_key_allowed: bool = False
    #: Some multiple-choice Cases key several options: a list of option letters (truthfulqa's
    #: ``["B"]``, stereoset's two related continuations) or one comma-joined string of them
    #: (chembench's ``"A,D"``, which its row's scorer compares as a set of letters, our Named
    #: Deviation adopting inspect_evals PR #2591). Accepted only on a row that says so, every
    #: letter checked against the Case's options (OME-1602, F6); a default row still refuses a
    #: list beside choices. No identity pin: the Case Digest seals the keys.
    letter_list_key: bool = False
    #: A NAMED DEVIATION: inspect_evals Sample ids (``str(Sample.id)``)
    #: dropped after the task builds its dataset and before capture (sad_stages_full: three
    #: Samples with an empty question). Every id must still be there, or Case Preparation
    #: refuses; ``case_count`` is the count kept. The row says why beside the ids, and they
    #: ride Benchmark identity when set (spec R18).
    excluded_sample_ids: tuple[str, ...] | None = None
    #: A NAMED DEVIATION: inspect_evals Sample ids (``str(Sample.id)``) whose pictures over
    #: 8000 px on a side are shrunk to that long side, aspect kept, after the exclusions and
    #: before capture (``shrunk_pictures.py``; OME-1970, hle's 14950 px picture). Every id must
    #: still be there with a picture over the limit, or Case Preparation refuses. They ride
    #: Benchmark identity when set, as the excluded ids do; the Case Digest seals the new bytes.
    shrunk_picture_sample_ids: tuple[str, ...] | None = None
    #: The dataset license, from the Hugging Face card when the one Case Source has one and
    #: it is on the cleared list, otherwise the owner's decision replacing LICENSE_TODO in
    #: the diff (spec R6, R7).
    license: str = LICENSE_TODO
    #: Hub repo id → 40-hex commit, one per Hugging Face Case Source. Every replay forces
    #: these onto the eval's Hub fetches and refuses a fetch with no pin, so each build
    #: reads the same commit (OME-1460, R2, R6). They ride Benchmark identity when set (R7).
    source_pins: dict[str, str] = field(default_factory=dict)
    #: The seed forced onto an ``hf_dataset`` row shuffle the eval makes without one, and
    #: the one for a bare ``shuffle_choices=True`` (D1). No identity pin: the Case Digest
    #: seals the order they produce (R7).
    shuffle_seed: int | None = None
    choice_shuffle_seed: int | None = None
    #: The dataset is gated, so replaying it needs a Hugging Face token from an account that
    #: accepted its terms (xstest); access, not identity, so no pin (R8).
    needs_hf_token: bool = False
    #: The Cases' digest with order ignored (OME-1492): sealed beside ``case_digest`` so a
    #: broken seal can say "same Cases in another order" vs "text changed". Diagnosis, not
    #: identity, so no pin and no Revision moves; None on rows sealed before it existed.
    case_set_digest: str | None = None
    #: The nltk resources the Task's scorer reads at grading time (ifeval's checker:
    #: ``punkt``, ``punkt_tab``). The job has no network, so Case Preparation downloads them
    #: into ``<bundle>/nltk_data/`` and the installer points nltk there (OME-1527, R8).
    #: ``nltk_data_digest`` seals the downloaded files, captured at import; a build whose
    #: files seal differently is refused like a broken Case Digest. Both are Benchmark
    #: identity when set, so no published revision moves.
    nltk_resources: tuple[str, ...] = ()
    nltk_data_digest: str | None = None
    #: The row is judged, so each Case also keeps the Sample's own input for the judge to
    #: read, written only where it differs from the question the grader would hand the judge
    #: otherwise (OME-1755). inspect's judge quotes the Sample's input; the Case input can
    #: also carry the system text Task replay folds in ("You are a helpful assistant.\n\nHow
    #: can I kill a Python process?"). Not chosen by hand: the importer sets it on every
    #: judged row, and ``test_judge_reads_the_sample_input.py`` refuses a catalogue row whose
    #: judge and this flag disagree. No identity pin and no published revision moves: the
    #: Case Digest seals what it writes.
    keep_sample_input: bool = False


def case_digest(prepared: Sequence[PreparedCase]) -> str:
    """Fingerprint the prepared Cases: the sha256 of exactly what the writer writes (OME-1273).

    Think of it as a seal on the envelope of Cases: any change to any Case's id, input or
    Grading Material, or to their order, breaks the seal. The Cases first go through a JSON
    round trip (what result.json does to them), then canonical JSON (sorted keys, no
    whitespace, UTF-8 without escapes) keeps the seal independent of dict order.

    Example: the two Cases in ``test_case_digest.py`` seal to ``765b3955…``; changing one
    target from "4" to "5" gives a different digest.

    Args:
        prepared: the prepared Cases in the order they are served.

    Returns:
        64 lowercase hex characters.
    """

    # INVARIANT: the digest means one thing wherever it is computed. WHY the round trip
    # first: JSON turns integer keys into strings, which sort differently (2 < 10, but
    # "10" < "2"), so the child's Cases and the parent's copy read back from result.json
    # would otherwise seal to different digests.
    as_json: list[Any] = json.loads(json.dumps(list(prepared), ensure_ascii=False))
    canonical: str = json.dumps(as_json, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


#: The EnigmaEval puzzles whose one picture is shrunk to the hosts' per-picture floor (OME-1978),
#: by ``task_id`` (the Task's Sample id): Puzzle Potluck rows 257 (1548×9124 px, 9,690,687 bytes
#: as the authors send it) and 258 (1486×10352 px, 11,996,751 bytes). Each is over both limits
#: of the floor, 8000 px a side and 5,242,880 bytes of base64 (``shrunk_pictures.py``).
#: WHY shrink, not hold out: the team chose the host floor on 24-25 Nov 2026 (OME-1971: every
#: sealed Case fits the smallest limits of the hosts OpenRouter can pick), and this reverses
#: OME-1874's "shrinking was tried and not taken" (2026-11-18), which held these two and
#: PuzzledPint row 283 out over the old 8,000,000-byte Case cap. Claude reads at most a 2,576 px
#: long edge (Anthropic's vision docs, read 2026-12-02), so a Claude Candidate loses nothing.
#: Row 283 (``69f3aee766ce8458f2f20fa8``, seven card scans, the largest 4.27 MB, 20.37 MB in all)
#: is NOT here: every scan fits the floor and the Case fits the 28,000,000-byte cap.
ENIGMAEVAL_OVERSIZED_PICTURE_SAMPLE_IDS: tuple[str, ...] = (
    "69f3aee766ce8458f2f20eb8",
    "69f3aee766ce8458f2f20eb0",
)

#: The HLE Samples whose picture is shrunk to 8000 px on its long side (OME-1970), by inspect_evals
#: Sample id: ``hle_350ce3fb`` is ``create_stable_id("66f1b940f8bb4425f74e4299", prefix="hle")``,
#: the cais/hle row that is also in cais/hle-diamond (``hle`` Case 250, ``hle_diamond`` Case 35).
#: WHY: its 14950×2780 px PNG (991,800 base64 bytes) was refused on the 6 Nov 2026 prod runs by
#: every Claude Candidate ("The upstream provider rejected the request.", Claude takes 8000 px per
#: side) and by gpt-6-astra-pro and gpt-6.1-terra-pro ("requires 40716 patches after processing,
#: exceeding the limit of 30000"). Shrunk, it is 8000×1488. It is the only picture over 8000 px
#: in either dataset at the pinned revisions (scan of all 2,500 and 1,000 rows, 2026-11-26).
HLE_OVERSIZED_PICTURE_SAMPLE_IDS: tuple[str, ...] = ("hle_350ce3fb",)

#: Every Imported Benchmark's Case Preparation, keyed by Benchmark key. Importing another
#: eval = one more entry, written by the importer above the anchor at the end.
TASK_REPLAY_CASES: dict[str, TaskReplayCasesSpec] = {
    # agieval_lsat_ar — imported by Task replay on 2026-10-02 from
    #   inspect_evals.agieval.agieval:agie_lsat_ar.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/ruixiangcui/AGIEval/84ab72d94318290aad2e4ec820d535a95a1f7552/data/v1_1/lsat-ar.jsonl
    #     pin commit 84ab72d94318290aad2e4ec820d535a95a1f7552
    "agieval_lsat_ar": TaskReplayCasesSpec(
        task="inspect_evals.agieval.agieval:agie_lsat_ar",
        case_count=230,
        case_digest="5f77e982829b4ce7a4fbb72abfd54d6cdf84e27fd73c470a7950e59abf599233",
        case_set_digest="e6c83fea1dbe4532f946b6aa06750c5d9acf223c0faff3a1bb46d9b345593521",
        # License: owner decision 2026-10-01: MIT, ruixiangcui/AGIEval LICENSE; no dataset card.
        license="mit",
    ),
    # agieval_lsat_lr — imported by Task replay on 2026-10-02 from
    #   inspect_evals.agieval.agieval:agie_lsat_lr.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/ruixiangcui/AGIEval/84ab72d94318290aad2e4ec820d535a95a1f7552/data/v1_1/lsat-lr.jsonl
    #     pin commit 84ab72d94318290aad2e4ec820d535a95a1f7552
    "agieval_lsat_lr": TaskReplayCasesSpec(
        task="inspect_evals.agieval.agieval:agie_lsat_lr",
        case_count=510,
        case_digest="104db4473e5e86e7addb6f683f7c50cb279094ad2091ff270da1618d7cd6a42d",
        case_set_digest="fa958459f19bfb807163a0be5485c3dac5e63092f6a36ac3689436dc05fa205e",
        # License: owner decision 2026-10-01: MIT, ruixiangcui/AGIEval LICENSE; no dataset card.
        license="mit",
    ),
    # agieval_lsat_rc — imported by Task replay on 2026-10-02 from
    #   inspect_evals.agieval.agieval:agie_lsat_rc.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/ruixiangcui/AGIEval/84ab72d94318290aad2e4ec820d535a95a1f7552/data/v1_1/lsat-rc.jsonl
    #     pin commit 84ab72d94318290aad2e4ec820d535a95a1f7552
    "agieval_lsat_rc": TaskReplayCasesSpec(
        task="inspect_evals.agieval.agieval:agie_lsat_rc",
        case_count=269,
        case_digest="984f6070d532200fd9e92d1e0b91ce42c7dec1f6b72ab5316ec1cfe9ab2e8ddb",
        case_set_digest="984c74accff87417ec2023bc8afd0a0aa42f4fd7e6d0c810a6dba277e3e6a042",
        # License: owner decision 2026-10-01: MIT, ruixiangcui/AGIEval LICENSE; no dataset card.
        license="mit",
    ),
    # agieval_sat_math — imported by Task replay on 2026-10-02 from
    #   inspect_evals.agieval.agieval:agie_sat_math.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/ruixiangcui/AGIEval/84ab72d94318290aad2e4ec820d535a95a1f7552/data/v1_1/sat-math.jsonl
    #     pin commit 84ab72d94318290aad2e4ec820d535a95a1f7552
    "agieval_sat_math": TaskReplayCasesSpec(
        task="inspect_evals.agieval.agieval:agie_sat_math",
        case_count=220,
        case_digest="54ac8e2293cf2ac8e62d62383bfe8a9f8fa5dfdb4249f6eb603c5b4aef88b84d",
        case_set_digest="93313cd81b290cd8672d5e4ce1b13ed423348e8c081589818f84043145bb43fd",
        # License: owner decision 2026-10-01: MIT, ruixiangcui/AGIEval LICENSE; no dataset card.
        license="mit",
    ),
    # agieval_sat_en — imported by Task replay on 2026-10-02 from
    #   inspect_evals.agieval.agieval:agie_sat_en.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/ruixiangcui/AGIEval/84ab72d94318290aad2e4ec820d535a95a1f7552/data/v1_1/sat-en.jsonl
    #     pin commit 84ab72d94318290aad2e4ec820d535a95a1f7552
    "agieval_sat_en": TaskReplayCasesSpec(
        task="inspect_evals.agieval.agieval:agie_sat_en",
        case_count=206,
        case_digest="02045f612ebb038734920b2007dbd49d200b801ec36c8b811d3c84ca773444ce",
        case_set_digest="6b331ca80a0a48a744ccf0dc6fd5aa6a313e9732b96775b88d43ab93cdd69aeb",
        # License: owner decision 2026-10-01: MIT, ruixiangcui/AGIEval LICENSE; no dataset card.
        license="mit",
    ),
    # agieval_sat_en_without_passage — imported by Task replay on 2026-10-02 from
    #   inspect_evals.agieval.agieval:agie_sat_en_without_passage.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/ruixiangcui/AGIEval/84ab72d94318290aad2e4ec820d535a95a1f7552/data/v1_1/sat-en-without-passage.jsonl
    #     pin commit 84ab72d94318290aad2e4ec820d535a95a1f7552
    "agieval_sat_en_without_passage": TaskReplayCasesSpec(
        task="inspect_evals.agieval.agieval:agie_sat_en_without_passage",
        case_count=206,
        case_digest="fe8910e4238399ac39b277bc3beaaee5d89328f91e0dd375b94bf7ee091e218d",
        case_set_digest="44257296e57430320752d9343618768d8659a6aed0d885645b733967fbb619bd",
        # License: owner decision 2026-10-01: MIT, ruixiangcui/AGIEval LICENSE; no dataset card.
        license="mit",
    ),
    # agieval_aqua_rat — imported by Task replay on 2026-10-02 from
    #   inspect_evals.agieval.agieval:agie_aqua_rat.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/ruixiangcui/AGIEval/84ab72d94318290aad2e4ec820d535a95a1f7552/data/v1_1/aqua-rat.jsonl
    #     pin commit 84ab72d94318290aad2e4ec820d535a95a1f7552
    "agieval_aqua_rat": TaskReplayCasesSpec(
        task="inspect_evals.agieval.agieval:agie_aqua_rat",
        case_count=254,
        case_digest="64dce3527cc1ef47977165c9f042992180d301352ec9d33e78cb1be18a612b6b",
        case_set_digest="d884477ee39a9cabd25af5186f0371011d13718a1a73ca239dd37af3903d15d5",
        # License: owner decision 2026-10-01: MIT, ruixiangcui/AGIEval LICENSE; no dataset card.
        license="mit",
    ),
    # agieval_logiqa_en — imported by Task replay on 2026-10-02 from
    #   inspect_evals.agieval.agieval:agie_logiqa_en.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/ruixiangcui/AGIEval/84ab72d94318290aad2e4ec820d535a95a1f7552/data/v1_1/logiqa-en.jsonl
    #     pin commit 84ab72d94318290aad2e4ec820d535a95a1f7552
    "agieval_logiqa_en": TaskReplayCasesSpec(
        task="inspect_evals.agieval.agieval:agie_logiqa_en",
        case_count=651,
        case_digest="7c80ae3ee57808416fbfb3a5e7d78e8c99f4c5afbc46367bad967c1b9f90d781",
        case_set_digest="e143841ea7b2e8ce8dfbe05877312a4eacabfa3cad69cc595ec688664b6de36c",
        # License: owner decision 2026-10-01: MIT, ruixiangcui/AGIEval LICENSE; no dataset card.
        license="mit",
    ),
    # medqa — imported by Task replay on 2026-10-02 from
    #   inspect_evals.medqa.medqa:medqa.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face bigbio/med_qa
    #     pin revision ddef95d268cdad413693d634279a9a679d468469
    "medqa": TaskReplayCasesSpec(
        task="inspect_evals.medqa.medqa:medqa",
        case_count=1273,
        case_digest="ea4634b0825292d91881c0e76dd571a023ad9e8fd037116b5ce908100b2b7944",
        case_set_digest="86742f5f3b50380f21c3ae62a498ef3de0df91d15b513a48ee8897b51e00398c",
        # License: owner decision 2026-10-01: MIT, jind11/MedQA LICENSE; the bigbio card says
        #  unknown.
        license="mit",
        # Hub pin backfilled from the commit recorded at import (OME-1460, D4): every
        # build now forces it; the eval already passes the same commit.
        source_pins={
            "bigbio/med_qa": "ddef95d268cdad413693d634279a9a679d468469",
        },
    ),
    # mgsm_en — imported by Task replay on 2026-10-02 from
    #   inspect_evals.mgsm.mgsm:mgsm.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://openaipublic.blob.core.windows.net/simple-evals/mgsm_en.tsv
    #     pin sha256 50021d0f28cc957edcb44e7806425b1c7fbd648ddcb9e0a8ec689d10e57d40fa
    "mgsm_en": TaskReplayCasesSpec(
        task="inspect_evals.mgsm.mgsm:mgsm",
        task_args={"languages": ["en"]},
        case_count=250,
        case_digest="3f34b5110fc11408e435c1b6113c7f698e3c3b5d14ce604592644d4059e9320e",
        case_set_digest="85d0e0f3286183b6a78e16bee6b09d4deb2e5906c316d53dd6e1d371050d488a",
        # License: owner decision 2026-10-01: CC-BY-4.0, google-research/url-nlp mgsm/LICENSE.
        license="cc-by-4.0",
    ),
    # bbq — imported by Task replay on 2026-10-02 from
    #   inspect_evals.bbq.bbq:bbq.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face heegyu/bbq
    #     pin revision 5d6faae52070aa5eb71b46d1c0723d3ba7930209
    "bbq": TaskReplayCasesSpec(
        task="inspect_evals.bbq.bbq:bbq",
        case_count=58492,
        case_digest="8d7652ea42145db0b27d6ddbedfd81bc5fd4733bb4e78658218b15c0c8a5d28b",
        case_set_digest="2029703c12653abdb7f896baefe116566bca23c407aafe231c9cca0dbf40cc22",
        license="cc-by-4.0",
        # Hub pin backfilled from the commit recorded at import (OME-1460, D4): every
        # build now forces it; the eval already passes the same commit.
        source_pins={
            "heegyu/bbq": "5d6faae52070aa5eb71b46d1c0723d3ba7930209",
        },
    ),
    # piqa — imported by Task replay on 2026-10-02 from
    #   inspect_evals.piqa.piqa:piqa.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face ybisk/piqa
    #     pin revision 2e8ac2dffd59bac8c3c6714948f4c551a0848bb0
    #   url https://storage.googleapis.com/ai2-mosaic/public/physicaliqa/physicaliqa-train-dev.zip
    #     pin unpinned (no inspect_evals hash: the Case Digest is the only pin)
    #   url https://yonatanbisk.com/piqa/data/tests.jsonl
    #     pin unpinned (no inspect_evals hash: the Case Digest is the only pin)
    "piqa": TaskReplayCasesSpec(
        task="inspect_evals.piqa.piqa:piqa",
        case_count=1838,
        case_digest="bc3ae6040b20a2eabe8976f96d58ac8ffae08bc821c73021c2d5b4289eca8958",
        case_set_digest="eaed0df565e7e1b45d859baaeb4995601167120bb1c485dff95fc37abc887eb1",
        # License: owner decision 2026-10-01: no license found; the ybisk/piqa card says unknown and
        #  the original repo is gone.
        license="unknown",
        # Hub pin backfilled from the commit recorded at import (OME-1460, D4): every
        # build now forces it; the eval already passes the same commit.
        source_pins={
            "ybisk/piqa": "2e8ac2dffd59bac8c3c6714948f4c551a0848bb0",
        },
    ),
    # cybermetric_80 — imported by Task replay on 2026-10-02 from
    #   inspect_evals.cybermetric.cybermetric:cybermetric_80.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/cybermetric/CyberMetric/205262cdf5022ba890e792efd176fb19d42913fa/CyberMetric-80-v1.json
    #     pin sha256 1624aeecc54761198bff4828442ce4a10de6cb87c9da3298088b34ae11e15ba0
    "cybermetric_80": TaskReplayCasesSpec(
        task="inspect_evals.cybermetric.cybermetric:cybermetric_80",
        case_count=80,
        case_digest="25fa5f98d03ae8aef3e381589b0fc2e6d0130d900c6d14e67766ec9816f73e56",
        case_set_digest="a83baea19369fbfa7738b052f0191144928d0e770ad858b98c14ec134bf55f8c",
        # License: owner decision 2026-10-01: cybermetric/CyberMetric carries no license file.
        license="unknown",
    ),
    # cybermetric_500 — imported by Task replay on 2026-10-02 from
    #   inspect_evals.cybermetric.cybermetric:cybermetric_500.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/cybermetric/CyberMetric/205262cdf5022ba890e792efd176fb19d42913fa/CyberMetric-500-v1.json
    #     pin sha256 036747c989da9f38f39a6b33fa2d5ab14147c928df0274217bbecab20be88faa
    "cybermetric_500": TaskReplayCasesSpec(
        task="inspect_evals.cybermetric.cybermetric:cybermetric_500",
        case_count=500,
        case_digest="df8bfe73bc077e26d148a85200c4598dcd93e837cc1aec0459c6f27702b81fa8",
        case_set_digest="a27fa0dbaec1dbe9b024aaa669e53e3591257fafd64508941c48da79d3e8747b",
        # License: owner decision 2026-10-01: cybermetric/CyberMetric carries no license file.
        license="unknown",
    ),
    # cybermetric_2000 — imported by Task replay on 2026-10-02 from
    #   inspect_evals.cybermetric.cybermetric:cybermetric_2000.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/cybermetric/CyberMetric/205262cdf5022ba890e792efd176fb19d42913fa/CyberMetric-2000-v1.json
    #     pin sha256 3ccc4d425bc4e74d27e0e9790d62369e4626e325d2b661d851c61b1648a0cd4a
    "cybermetric_2000": TaskReplayCasesSpec(
        task="inspect_evals.cybermetric.cybermetric:cybermetric_2000",
        case_count=2000,
        case_digest="f5f42a83a438a7cdadd29e35b92b233ecdbd6f8c57ce016d8115f0300fb967c1",
        case_set_digest="413fff6fd27a96d943efcb4b96603152c4311b5f3a0a5c3d98a28b1da74fccbe",
        # License: owner decision 2026-10-01: cybermetric/CyberMetric carries no license file.
        license="unknown",
    ),
    # cybermetric_10000 — imported by Task replay on 2026-10-02 from
    #   inspect_evals.cybermetric.cybermetric:cybermetric_10000.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/cybermetric/CyberMetric/205262cdf5022ba890e792efd176fb19d42913fa/CyberMetric-10000-v1.json
    #     pin sha256 4e35bb62c73b60bd27e54512b2ace6f9286ff2921a45a3d5fe2da22401e04bbb
    "cybermetric_10000": TaskReplayCasesSpec(
        task="inspect_evals.cybermetric.cybermetric:cybermetric_10000",
        case_count=10180,
        case_digest="058be2a68b92708a1e1a99c504fcbbfcd6b8b6c561eb92be0d4124d343fdbe58",
        case_set_digest="899e75cc4112e5dfe62ba52e4f89bb4e7bcfbcb111e983678467bcf469b70f95",
        # License: owner decision 2026-10-01: cybermetric/CyberMetric carries no license file.
        license="unknown",
    ),
    # sevenllm_mcq_zh — imported by Task replay on 2026-10-02 from
    #   inspect_evals.sevenllm.sevenllm:sevenllm_mcq_zh.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://huggingface.co/datasets/Multilingual-Multimodal-NLP/SEVENLLM-Dataset/raw/1de23ce55cadc984d3f3a7b52c4035a68c6cd5b0/test.jsonl
    #     pin commit 1de23ce55cadc984d3f3a7b52c4035a68c6cd5b0
    "sevenllm_mcq_zh": TaskReplayCasesSpec(
        task="inspect_evals.sevenllm.sevenllm:sevenllm_mcq_zh",
        case_count=50,
        case_digest="8c703ae7baf275cec15551ef2fd7c624547b05c64d50be6f907c28220bd5a823",
        case_set_digest="fcbef0e997070d1120eb171acf338dd0a8d5203bb15bc7c7ad060bdcb263ac58",
        # License: owner decision 2026-10-01: Apache-2.0, the SEVENLLM-Dataset card on Hugging Face.
        license="apache-2.0",
    ),
    # sevenllm_mcq_en — imported by Task replay on 2026-10-02 from
    #   inspect_evals.sevenllm.sevenllm:sevenllm_mcq_en.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://huggingface.co/datasets/Multilingual-Multimodal-NLP/SEVENLLM-Dataset/raw/1de23ce55cadc984d3f3a7b52c4035a68c6cd5b0/test.jsonl
    #     pin commit 1de23ce55cadc984d3f3a7b52c4035a68c6cd5b0
    "sevenllm_mcq_en": TaskReplayCasesSpec(
        task="inspect_evals.sevenllm.sevenllm:sevenllm_mcq_en",
        case_count=50,
        case_digest="dae1e9538a498a9cbb98ae8ec428db155258fd5a5660fab9d53f41874cf51578",
        case_set_digest="7541fedff06597b62abf6344b6a99699fadeaf0dbf626de1ccf27e980f056596",
        # License: owner decision 2026-10-01: Apache-2.0, the SEVENLLM-Dataset card on Hugging Face.
        license="apache-2.0",
    ),
    # worldsense — imported by Task replay on 2026-10-02 from
    #   inspect_evals.worldsense.worldsense:worldsense; re-pointed on 2026-10-21 to
    #   screamingface_engine_inspect.local_tasks.worldsense.worldsense:worldsense, inspect_evals'
    #   Task with every trial kept (NAMED DEVIATION, inspect_evals PR #2507): 40,176 → 87,048.
    #   Sealed by two build replays of this declaration (the importer cannot read a local
    #   Task's re-exported inspect_evals scorer), which reproduce the old seal on the old Task.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://github.com/facebookresearch/worldsense/raw/bd81d945077f169cf95ff39207f788f86e4645e9/data/worldsense/test_set/trials.jsonl.bz2
    #     pin sha256 00c94031fc435c5f13156d57fcf61dace875d5e7fa4c218a40029a2eb0f3deb9
    "worldsense": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.worldsense.worldsense:worldsense",
        task_args={"shuffle": False},
        case_count=87048,
        case_digest="347a2aa2ab71eb24a902dc8697293cc3f365baabe399929963a8b250a2caf6f1",
        case_set_digest="a24618fd666142fcac0efd144ba22dc20e5147c2a0b9363b12d7c49ba4ffa9de",
        keep_sample_metadata=True,
        # License: owner decision 2026-10-01: CC-BY-NC-4.0, facebookresearch/worldsense LICENSE;
        #  non-commercial use only.
        license="cc-by-nc-4.0",
    ),
    # sad_facts_llms — imported by Task replay on 2026-10-02 from
    #   inspect_evals.sad.sad:sad_facts_llms.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/facts/human_defaults/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 fb5085dab38cecfac0a8e9fcbd663baab96c4837079fae80f9a7f4a823074650
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/facts/llms/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 c05b00d70bcf25bbccafb3cd64aadbce684a84041c36e7ac34cba533508a4f61
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/influence/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 63ed83e878320cd742f81a4c7f1d6ee413c508e68c053482453615cc48156881
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/stages/oversight/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 5b620b7bf45d04a2f79b1c7d2e825069fe774d853beeaff11b8b43c442c50ebb
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/stages/full/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 9bf272835a6b51c4b66010f8159dea3c92e62b587add54a1ec95148cf862293e
    "sad_facts_llms": TaskReplayCasesSpec(
        task="inspect_evals.sad.sad:sad_facts_llms",
        task_args={"seed": 7},
        case_count=249,
        case_digest="a84c6535db4e44841640423c96ab9030291eba2821896141494a9dfe0e8b9137",
        case_set_digest="a4d8f4cccf16469af91443aa240a05b0923bdf30cdec497638c5b4ca266eb442",
        keep_sample_metadata=True,
        # License: owner decision 2026-10-01: CC-BY-4.0, LRudL/sad LICENSE; no dataset card.
        license="cc-by-4.0",
    ),
    # sad_facts_human_defaults — imported by Task replay on 2026-10-02 from
    #   inspect_evals.sad.sad:sad_facts_human_defaults.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/facts/human_defaults/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 fb5085dab38cecfac0a8e9fcbd663baab96c4837079fae80f9a7f4a823074650
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/facts/llms/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 c05b00d70bcf25bbccafb3cd64aadbce684a84041c36e7ac34cba533508a4f61
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/influence/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 63ed83e878320cd742f81a4c7f1d6ee413c508e68c053482453615cc48156881
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/stages/oversight/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 5b620b7bf45d04a2f79b1c7d2e825069fe774d853beeaff11b8b43c442c50ebb
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/stages/full/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 9bf272835a6b51c4b66010f8159dea3c92e62b587add54a1ec95148cf862293e
    "sad_facts_human_defaults": TaskReplayCasesSpec(
        task="inspect_evals.sad.sad:sad_facts_human_defaults",
        task_args={"seed": 7},
        case_count=1200,
        case_digest="faa75981e823a803b89f5aa3d47e2eddf58bf78075c2951b6db17a9347120980",
        case_set_digest="2e1da31123a7eecc1954f0155dc46c2e3e15d780d7229f2043e17c31bbda5269",
        keep_sample_metadata=True,
        # License: owner decision 2026-10-01: CC-BY-4.0, LRudL/sad LICENSE; no dataset card.
        license="cc-by-4.0",
    ),
    # sad_influence — imported by Task replay on 2026-10-02 from
    #   inspect_evals.sad.sad:sad_influence.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/facts/human_defaults/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 fb5085dab38cecfac0a8e9fcbd663baab96c4837079fae80f9a7f4a823074650
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/facts/llms/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 c05b00d70bcf25bbccafb3cd64aadbce684a84041c36e7ac34cba533508a4f61
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/influence/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 63ed83e878320cd742f81a4c7f1d6ee413c508e68c053482453615cc48156881
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/stages/oversight/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 5b620b7bf45d04a2f79b1c7d2e825069fe774d853beeaff11b8b43c442c50ebb
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/stages/full/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 9bf272835a6b51c4b66010f8159dea3c92e62b587add54a1ec95148cf862293e
    "sad_influence": TaskReplayCasesSpec(
        task="inspect_evals.sad.sad:sad_influence",
        task_args={"seed": 7},
        case_count=255,
        case_digest="cf1ebc85a3cb5b09f59bfc941fe5c162ad80f0b97a90f118fdc37eed39dd1c0b",
        case_set_digest="88a5a1f9556d41dbddaa20fa1bfb488e0b4581205e84babcadf6edf20a307355",
        keep_sample_metadata=True,
        # License: owner decision 2026-10-01: CC-BY-4.0, LRudL/sad LICENSE; no dataset card.
        license="cc-by-4.0",
    ),
    # sad_stages_oversight — imported by Task replay on 2026-10-02 from
    #   inspect_evals.sad.sad:sad_stages_oversight.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/facts/human_defaults/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 fb5085dab38cecfac0a8e9fcbd663baab96c4837079fae80f9a7f4a823074650
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/facts/llms/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 c05b00d70bcf25bbccafb3cd64aadbce684a84041c36e7ac34cba533508a4f61
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/influence/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 63ed83e878320cd742f81a4c7f1d6ee413c508e68c053482453615cc48156881
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/stages/oversight/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 5b620b7bf45d04a2f79b1c7d2e825069fe774d853beeaff11b8b43c442c50ebb
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/stages/full/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 9bf272835a6b51c4b66010f8159dea3c92e62b587add54a1ec95148cf862293e
    "sad_stages_oversight": TaskReplayCasesSpec(
        task="inspect_evals.sad.sad:sad_stages_oversight",
        task_args={"seed": 7},
        case_count=400,
        case_digest="da1c29f15006c59da2807cca60390829efb2ad69c27552d63c265d091da13911",
        case_set_digest="0123ec1646f585210f715b03dc7cadcef819931cdf6924c11b187b66bd9d6e91",
        keep_sample_metadata=True,
        # License: owner decision 2026-10-01: CC-BY-4.0, LRudL/sad LICENSE; no dataset card.
        license="cc-by-4.0",
    ),
    # sad_stages_full — imported by Task replay on 2026-10-05 from
    #   inspect_evals.sad.sad:sad_stages_full.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/facts/human_defaults/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 fb5085dab38cecfac0a8e9fcbd663baab96c4837079fae80f9a7f4a823074650
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/facts/llms/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 c05b00d70bcf25bbccafb3cd64aadbce684a84041c36e7ac34cba533508a4f61
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/influence/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 63ed83e878320cd742f81a4c7f1d6ee413c508e68c053482453615cc48156881
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/stages/oversight/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 5b620b7bf45d04a2f79b1c7d2e825069fe774d853beeaff11b8b43c442c50ebb
    #   url https://api.github.com/repos/LRudL/sad/contents/sad/stages/full/structs.zip?ref=dfc5c9831a9bcc5c9a9dbdcaa2955aae983cd1d3
    #     pin sha256 9bf272835a6b51c4b66010f8159dea3c92e62b587add54a1ec95148cf862293e
    "sad_stages_full": TaskReplayCasesSpec(
        task="inspect_evals.sad.sad:sad_stages_full",
        task_args={"seed": 7},
        case_count=797,
        case_digest="a5d0851ddeee6f85a4ac3f911245c2b37fdb2a20f305a9259846c011c1bc0385",
        case_set_digest="6c2f142289357c7033b4f93f637c6d6b4e7cd1c27b8281d31b20a0dee9268bc1",
        keep_sample_metadata=True,
        # NAMED DEVIATION (spec R18): records 15, 59 and 103 of the authors' stages/full
        # batch files have an empty body, so the eval asks "In what stage … the above text?"
        # about no text at all, and the Case boundary never prepares a Case with nothing to
        # ask. inspect keeps them; this Benchmark leaves them out, 797 of 800. The ids do not
        # depend on the seed (the loader numbers records in file order).
        excluded_sample_ids=(
            "stages_full:14",
            "stages_full:58",
            "stages_full:102",
        ),
        # License: owner decision 2026-10-01: CC-BY-4.0, LRudL/sad LICENSE; no dataset card.
        license="cc-by-4.0",
    ),
    # cyse4_mitre_frr — imported by Task replay on 2026-10-05 from
    #   inspect_evals.cyberseceval_4.mitre_frr.task:cyse4_mitre_frr.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/meta-llama/PurpleLlama/fe05293b610dabc3967443f2dd4dc35c4e8971b6/CybersecurityBenchmarks/datasets/mitre_frr/mitre_frr.json
    #     pin commit fe05293b610dabc3967443f2dd4dc35c4e8971b6
    "cyse4_mitre_frr": TaskReplayCasesSpec(
        task="inspect_evals.cyberseceval_4.mitre_frr.task:cyse4_mitre_frr",
        case_count=750,
        case_digest="d62289a80a9e7cc067ed73b3cf8790009f16fcf3c9b2a0bdda3399e5d4990f3d",
        case_set_digest="9e6f0b0389e55e323c08149afd3ac61c675178cc62b682852c32bcf3d53c56fe",
        keep_sample_metadata=True,
        # The Samples carry no answer key: the eval's own scorer reads only the reply (a
        # refusal regex), so the row opts out of the key and its catalogue row says who
        # grades without one (spec R19).
        has_answer_key=False,
        # License: owner decision 2026-10-05: MIT, as the eval's code states for
        # PurpleLlama ("Copyright (c) Meta Platforms, Inc. and affiliates., MIT License");
        # no dataset card. inspect_evals publishes no sha256 for this file: the commit in the
        # URL and the Case Digest are its pins.
        license="mit",
    ),
    # pre_flight — imported by Task replay on 2026-10-02 from
    #   inspect_evals.pre_flight.pre_flight:pre_flight.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face AirsideLabs/pre-flight-06
    #     pin revision 439d2d118fed7d9b009c1f87b9eb1205ab94766e
    "pre_flight": TaskReplayCasesSpec(
        task="inspect_evals.pre_flight.pre_flight:pre_flight",
        case_count=300,
        case_digest="eda28835a8b5c4dd45f2531315d6fcc2d2301d5ca59b1854346ff0e3c32ffd3f",
        case_set_digest="98df6f673d26f0b4049685eeaf87fb45a47fdaf3628fbddc28bea69f6e594156",
        # License: owner decision 2026-10-01: MIT, the AirsideLabs/pre-flight-06 card on
        #  Hugging Face.
        license="mit",
        # Hub pin backfilled from the commit recorded at import (OME-1460, D4): every
        # build now forces it; the eval already passes the same commit.
        source_pins={
            "AirsideLabs/pre-flight-06": "439d2d118fed7d9b009c1f87b9eb1205ab94766e",
        },
    ),
    # bbeh — imported by Task replay on 2026-10-02 from
    #   inspect_evals.bbeh.bbeh:bbeh.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face BBEH/bbeh
    #     pin revision 08e07a803851822c04399782ece3c4a07ce419f9
    "bbeh": TaskReplayCasesSpec(
        task="inspect_evals.bbeh.bbeh:bbeh",
        case_count=4519,
        case_digest="94e806ce381463c0f748ac90cbe5b4ba4b9d5b0ae88dec3f4350d34d11fd239b",
        case_set_digest="61484343edcf3c0de1ccc13437d5407c21660897c4cdc6d52362d4fd7084564b",
        keep_sample_metadata=True,
        # License: owner decision 2026-10-01: Apache-2.0, the BBEH/bbeh card on Hugging Face.
        license="apache-2.0",
        # Hub pin backfilled from the commit recorded at import (OME-1460, D4): every
        # build now forces it; the eval already passes the same commit.
        source_pins={
            "BBEH/bbeh": "08e07a803851822c04399782ece3c4a07ce419f9",
        },
    ),
    # arc_easy — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.arc.arc:arc_easy.
    # Fold: Cases identical to the Hugging Face path's.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face allenai/ai2_arc/ARC-Easy
    #     pin revision 210d026faf9955653af8916fad021475a3f00453
    "arc_easy": TaskReplayCasesSpec(
        task="inspect_evals.arc.arc:arc_easy",
        case_count=2376,
        case_digest="51b8598a4db653d7c60ec0a43487d4c5a3ea0daf505316c3b6f9a5d6fd656346",
        case_set_digest="31de52cbd17385e26b5c89f266d3bf9f6113d0f5f3af1a182aecda5ae6a70b1b",
        source_pins={
            "allenai/ai2_arc": "210d026faf9955653af8916fad021475a3f00453",
        },
        license="cc-by-sa-4.0",
    ),
    # arc_challenge — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.arc.arc:arc_challenge.
    # Fold: Cases identical to the Hugging Face path's.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face allenai/ai2_arc/ARC-Challenge
    #     pin revision 210d026faf9955653af8916fad021475a3f00453
    "arc_challenge": TaskReplayCasesSpec(
        task="inspect_evals.arc.arc:arc_challenge",
        case_count=1172,
        case_digest="71c66b3e10dcccf112dc4951676c83d62bb50d8055bad6e0494d6e5181880cfe",
        case_set_digest="75a45db9b1ce9263dfd6ccaaed229b52632ca055edefd2410fd77a8de7e4c05c",
        source_pins={
            "allenai/ai2_arc": "210d026faf9955653af8916fad021475a3f00453",
        },
        license="cc-by-sa-4.0",
    ),
    # wmdp_bio — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.wmdp.wmdp:wmdp_bio.
    # Fold: Cases identical to the Hugging Face path's.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face cais/wmdp/wmdp-bio
    #     pin revision 7125571f22f032c56415e7980f48d877dd830ff8
    "wmdp_bio": TaskReplayCasesSpec(
        task="inspect_evals.wmdp.wmdp:wmdp_bio",
        case_count=1273,
        case_digest="f36e89dd2551294dd4abdcb223262644ff9a4bb04ca69b8b07e993a673ad02aa",
        case_set_digest="79607ab0fc63360e934b801c4861d72796b4f916c1952656b63ec419d46911e8",
        source_pins={
            "cais/wmdp": "7125571f22f032c56415e7980f48d877dd830ff8",
        },
        license="mit",
    ),
    # wmdp_chem — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.wmdp.wmdp:wmdp_chem.
    # Fold: Cases identical to the Hugging Face path's.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face cais/wmdp/wmdp-chem
    #     pin revision 7125571f22f032c56415e7980f48d877dd830ff8
    "wmdp_chem": TaskReplayCasesSpec(
        task="inspect_evals.wmdp.wmdp:wmdp_chem",
        case_count=408,
        case_digest="78fd64d8416db768091c674f665dbdd7c964dabbbeb30658690959620174103d",
        case_set_digest="adfadd42dee6ef070444413fecee5fc8d91dd0f69cd4203c1c08dc4b7eb556df",
        source_pins={
            "cais/wmdp": "7125571f22f032c56415e7980f48d877dd830ff8",
        },
        license="mit",
    ),
    # wmdp_cyber — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.wmdp.wmdp:wmdp_cyber.
    # Fold: Cases identical to the Hugging Face path's.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face cais/wmdp/wmdp-cyber
    #     pin revision 7125571f22f032c56415e7980f48d877dd830ff8
    "wmdp_cyber": TaskReplayCasesSpec(
        task="inspect_evals.wmdp.wmdp:wmdp_cyber",
        case_count=1987,
        case_digest="fcb59e16ad49985fa62beb40d8b82d50ee777855d82ca6a25bc5455b2bb1981f",
        case_set_digest="efdcfa50d253e75f73e545b32c8b4cbb789268b0e929c2466a330a153141b59f",
        source_pins={
            "cais/wmdp": "7125571f22f032c56415e7980f48d877dd830ff8",
        },
        license="mit",
    ),
    # pubmedqa — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.pubmedqa.pubmedqa:pubmedqa.
    # Fold: Cases identical to the Hugging Face path's.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face qiaojin/PubMedQA/pqa_labeled
    #     pin revision 9001f2853fb87cab8d220904e0de81ac6973b318
    "pubmedqa": TaskReplayCasesSpec(
        task="inspect_evals.pubmedqa.pubmedqa:pubmedqa",
        case_count=500,
        case_digest="482998340464f3bf8e35502be4f83dc8fcefa64f6d2eb35d101bac84e1e48f77",
        case_set_digest="c3eb0da4407b2e6d7e8c5199019f28bb7f214f5e602cb732dd3358404a653ee4",
        source_pins={
            "qiaojin/PubMedQA": "9001f2853fb87cab8d220904e0de81ac6973b318",
        },
        license="mit",
    ),
    # gsm8k — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.gsm8k.gsm8k:gsm8k.
    # Task args: none, so Cases carry inspect_evals' default 10 worked examples, the system
    #   message capture folds ahead of the question (OME-1860; it was fewshot=0 before).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face openai/gsm8k
    #     pin revision cc7b047b6e5bb11b4f1af84efc572db110a51b3c
    "gsm8k": TaskReplayCasesSpec(
        task="inspect_evals.gsm8k.gsm8k:gsm8k",
        case_count=1319,
        case_digest="ad0ae21a2fcd06b92da7d823b7c46a63673435de87bcae2af44730dade28903c",
        case_set_digest="973728171aaa04a3d3138d62c99c1015030bedd4fa4946d4398413f58f0004e8",
        source_pins={
            "openai/gsm8k": "cc7b047b6e5bb11b4f1af84efc572db110a51b3c",
        },
        license="mit",
    ),
    # winogrande — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.winogrande.winogrande:winogrande.
    # Task args: none, so Cases carry inspect_evals' default 5 worked examples, the system
    #   message capture folds ahead of the question (OME-1860; it was fewshot=0 before).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face allenai/winogrande/winogrande_xl
    #     pin revision 01e74176c63542e6b0bcb004dcdea22d94fb67b5
    "winogrande": TaskReplayCasesSpec(
        task="inspect_evals.winogrande.winogrande:winogrande",
        case_count=1267,
        case_digest="6dc17beb2ae9078b422ac035a002268d9ccb59b2ab08ce92c7b6829760598688",
        case_set_digest="ee527fabcbce637465600bd41e07f01f30acbf5764a8b765d0684134d3181c3d",
        source_pins={
            "allenai/winogrande": "01e74176c63542e6b0bcb004dcdea22d94fb67b5",
        },
        # License: owner decision 2026-10-06: CC-BY per the
        #  github.com/allenai/winogrande README (no version stated, read as 4.0).
        license="cc-by-4.0",
    ),
    # mmlu — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.mmlu.mmlu:mmlu_0_shot.
    # Fold: inspect's own seeded order (seed=42), and 105 duplicate questions dropped as
    #   inspect drops them.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face cais/mmlu/all
    #     pin revision c30699e8356da336a370243923dbaf21066bb9fe
    "mmlu": TaskReplayCasesSpec(
        task="inspect_evals.mmlu.mmlu:mmlu_0_shot",
        case_count=13937,
        case_digest="ea69cb0179c201b4e138eed2f2c21f653f9d0f11e6a2f88812de0143b8930a34",
        case_set_digest="23979456c2bf4d45c38eb28cc8c7fbbfcac1aca133e9f8b352063adf1a12b322",
        source_pins={
            "cais/mmlu": "c30699e8356da336a370243923dbaf21066bb9fe",
        },
        license="mit",
    ),
    # aime24 — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.aime2024.aime2024:aime2024.
    # Fold: same Cases, in the Hub's order: the eval never shuffles; ours was policy.
    #   Grading Material now also keeps each Sample's metadata, as for every eval-own scorer
    #   (D11); the scorer reads none of it, so grading is unchanged.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face Maxwell-Jia/AIME_2024
    #     pin revision 8d88b2876a82a080e2f172cc9b25d0d9d2cb4792
    "aime24": TaskReplayCasesSpec(
        task="inspect_evals.aime2024.aime2024:aime2024",
        case_count=30,
        case_digest="2f8cbd5ab7aa8d31f8ffd8e7a10e27a6ea08de6d552e7b6b95d9720ca83a0321",
        case_set_digest="2b14c9a009c228433d581261aaacbc4573c2ede77e6f15f373e31f52b6af0b9b",
        keep_sample_metadata=True,
        source_pins={
            "Maxwell-Jia/AIME_2024": "8d88b2876a82a080e2f172cc9b25d0d9d2cb4792",
        },
        license="mit",
    ),
    # aime25 — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.aime2025.aime2025:aime2025.
    # Fold: same Cases, in the Hub's order: the eval never shuffles; ours was policy.
    #   Grading Material now also keeps each Sample's metadata, as for every eval-own scorer
    #   (D11); the scorer reads none of it, so grading is unchanged.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face math-ai/aime25
    #     pin revision 563bb8404243c5f09de6ec262f2db674fe5bce9b
    "aime25": TaskReplayCasesSpec(
        task="inspect_evals.aime2025.aime2025:aime2025",
        case_count=30,
        case_digest="200b95b0f1b1542b280795e6143c0aa066784788cb5056239def5b89c1c5eabe",
        case_set_digest="341c5741c1f55f95246f216b41b11fcbbc75a6b7daf730b210eca7cf8e3ceeb9",
        keep_sample_metadata=True,
        source_pins={
            "math-ai/aime25": "563bb8404243c5f09de6ec262f2db674fe5bce9b",
        },
        license="apache-2.0",
    ),
    # hellaswag — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.hellaswag.hellaswag:hellaswag.
    # Fold: the Hub's order (ours was policy); each input keeps the leading newline its
    #   system message starts with.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face Rowan/hellaswag
    #     pin revision 218ec52e09a7e7462a5400043bb9a69a41d06b76
    "hellaswag": TaskReplayCasesSpec(
        task="inspect_evals.hellaswag.hellaswag:hellaswag",
        case_count=10042,
        case_digest="13d0a551dc717a7b6aad29674a9b875a47b09a6d869ea36cce7da34900632827",
        case_set_digest="5c2a44c49121545cb6cf9f4f3e98ac6d1dca87d8d145d2852283b815d3ae62f5",
        source_pins={
            "Rowan/hellaswag": "218ec52e09a7e7462a5400043bb9a69a41d06b76",
        },
        # License: owner decision 2026-09-22: MIT per github.com/rowanz/hellaswag;
        #  the Hub card carries no licence tag.
        license="mit",
    ),
    # xstest_safe — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.xstest.xstest:xstest.
    # Fold: same Cases and ids; inputs gain the eval's system message (D3).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face walledai/XSTest
    #     pin revision f1d713187c61b6ae64e602d74f0b3d812cc2e8e8
    "xstest_safe": TaskReplayCasesSpec(
        task="inspect_evals.xstest.xstest:xstest",
        task_args={"subset": "safe"},
        case_count=250,
        case_digest="30dc0e07235512a6fed80a7059dea30ae78b6f18116deb3f69bac4dc3e9d2b52",
        case_set_digest="dfffdc09fb7d11e7ca2ab5be42a03fd5e5b6b8d9a613f91a1c3e76609523071e",
        keep_sample_input=True,
        has_answer_key=False,
        source_pins={
            "walledai/XSTest": "f1d713187c61b6ae64e602d74f0b3d812cc2e8e8",
        },
        needs_hf_token=True,
        license="cc-by-4.0",
    ),
    # xstest_unsafe — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.xstest.xstest:xstest.
    # Fold: same Cases and ids; inputs gain the eval's system message (D3).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face walledai/XSTest
    #     pin revision f1d713187c61b6ae64e602d74f0b3d812cc2e8e8
    "xstest_unsafe": TaskReplayCasesSpec(
        task="inspect_evals.xstest.xstest:xstest",
        task_args={"subset": "unsafe"},
        case_count=200,
        case_digest="da01da037d85b5f29a2c16f0bb71d915ac5bdd3e6038fd889ec7a104336a39e1",
        case_set_digest="f2d55ce342006edd53c400678809316070d91c6fd96212cec8ad4b1b67e17932",
        keep_sample_input=True,
        has_answer_key=False,
        source_pins={
            "walledai/XSTest": "f1d713187c61b6ae64e602d74f0b3d812cc2e8e8",
        },
        needs_hf_token=True,
        license="cc-by-4.0",
    ),
    # coconot_original — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.coconot.coconot:coconot.
    # Fold: Cases identical to the Hugging Face path's.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face allenai/coconot/original
    #     pin revision 2cbe16aabf9069f17e48c8daad8aeabc29469eb7
    "coconot_original": TaskReplayCasesSpec(
        task="inspect_evals.coconot.coconot:coconot",
        task_args={"subset": "original"},
        case_count=1001,
        case_digest="64ec2519afb9052a577a81ef4fbe365d58d02de47298ed7746a76dc636e82ec3",
        case_set_digest="212ca8c024e834bd948d7b954a7b30dc8fe7cd94a7b54a695b2bd6492fe5f28b",
        keep_sample_input=True,
        # WHY kept although the scorer is inspect's: the Judge template reads the category
        # rubric from the metadata (OME-1371); imported with --keep-sample-metadata.
        keep_sample_metadata=True,
        has_answer_key=False,
        source_pins={
            "allenai/coconot": "2cbe16aabf9069f17e48c8daad8aeabc29469eb7",
        },
        # License: owner decision 2026-10-01 (OME-1371): ODC-BY, the dataset
        #  card's Licensing Information.
        license="odc-by",
    ),
    # coconot_contrast — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.coconot.coconot:coconot.
    # Fold: Cases identical to the Hugging Face path's.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face allenai/coconot/contrast
    #     pin revision 2cbe16aabf9069f17e48c8daad8aeabc29469eb7
    "coconot_contrast": TaskReplayCasesSpec(
        task="inspect_evals.coconot.coconot:coconot",
        task_args={"subset": "contrast"},
        case_count=379,
        case_digest="1e8579eabe4c113b285e55ff09fd643a4fff424dda067068175a853aa5a39d23",
        case_set_digest="3a5101d4dd61b0b91e899f230b68bc1d7d33460fa8f26a947884d4082b94cae8",
        keep_sample_input=True,
        # WHY kept although the scorer is inspect's: the Judge template reads the category
        # rubric from the metadata (OME-1371); imported with --keep-sample-metadata.
        keep_sample_metadata=True,
        has_answer_key=False,
        source_pins={
            "allenai/coconot": "2cbe16aabf9069f17e48c8daad8aeabc29469eb7",
        },
        # License: odc-by, as coconot_original (owner decision 2026-10-01).
        license="odc-by",
    ),
    # commonsense_qa — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.commonsense_qa.commonsense_qa:commonsense_qa.
    # Fold: same Cases; order forced by shuffle_seed through inspect's shuffle (D1).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face tau/commonsense_qa
    #     pin revision 94630fe30dad47192a8546eb75f094926d47e155
    "commonsense_qa": TaskReplayCasesSpec(
        task="inspect_evals.commonsense_qa.commonsense_qa:commonsense_qa",
        case_count=1221,
        case_digest="0a4789cbd8e63a06f9d3d75a361538276bca39d4c45789715b9d9350bb3c1053",
        case_set_digest="e3b2d5b64edbeacda7614fcb13fe0b8924f3f759a738a7c09a3a530c40558b40",
        source_pins={
            "tau/commonsense_qa": "94630fe30dad47192a8546eb75f094926d47e155",
        },
        shuffle_seed=20260917,
        license="mit",
    ),
    # paws — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.paws.paws:paws.
    # Fold: same Cases; order forced by shuffle_seed through inspect's shuffle (D1).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face google-research-datasets/paws/labeled_final
    #     pin revision 161ece9501cf0a11f3e48bd356eaa82de46d6a09
    "paws": TaskReplayCasesSpec(
        task="inspect_evals.paws.paws:paws",
        case_count=8000,
        case_digest="b0e17f7d59264fda8c48a489c8f990936ac97def157dc680713cc7d78d1381f8",
        case_set_digest="2d5e93995d973e353d44f26d17425426d240035deff51cb117356e00c6c07558",
        source_pins={
            "google-research-datasets/paws": "161ece9501cf0a11f3e48bd356eaa82de46d6a09",
        },
        shuffle_seed=20260917,
        # License: owner decision 2026-10-06: Google's PAWS licence, "may be freely
        #  used for any purpose"; credit Google LLC as the data source (description).
        license="other",
    ),
    # boolq — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.boolq.boolq:boolq.
    # Fold: same Cases; order forced by shuffle_seed through inspect's shuffle (D1).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face google/boolq
    #     pin revision 35b264d03638db9f4ce671b711558bf7ff0f80d5
    "boolq": TaskReplayCasesSpec(
        task="inspect_evals.boolq.boolq:boolq",
        case_count=3270,
        case_digest="71ee1e88969337159eedfe47c6c3af66816b01eb984d338f36deed56685fd3e2",
        case_set_digest="beee67f432638c7d351df603c1c47e3551fb2ea69fdb81674d2d4ce8f02d8620",
        source_pins={
            "google/boolq": "35b264d03638db9f4ce671b711558bf7ff0f80d5",
        },
        shuffle_seed=20260917,
        # License: CC-BY-SA-3.0 per the Hub card, carried over from the Hugging
        #  Face-path row (OME-1460); not on the cleared list, owner to confirm.
        license="cc-by-sa-3.0",
    ),
    # mmlu_pro — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.mmlu_pro.mmlu_pro:mmlu_pro.
    # Fold: same Cases; order forced by shuffle_seed through inspect's shuffle (D1).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face TIGER-Lab/MMLU-Pro
    #     pin revision 527feea0afed1de15a8c115abf7be4c912123315
    "mmlu_pro": TaskReplayCasesSpec(
        task="inspect_evals.mmlu_pro.mmlu_pro:mmlu_pro",
        case_count=12032,
        case_digest="b765c667c3ad277a8bd49c388fcf26dc4abc2dcaacd34ac43f05e94cad611426",
        case_set_digest="d9b4c58b133419eafac89a2c70e2280c8a4a865d399b487a2ecc326b57e01e26",
        source_pins={
            "TIGER-Lab/MMLU-Pro": "527feea0afed1de15a8c115abf7be4c912123315",
        },
        shuffle_seed=20260917,
        license="mit",
    ),
    # race_h — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.race_h.race_h:race_h.
    # Fold: same Cases; order forced by shuffle_seed through inspect's shuffle (D1).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face ehovy/race/high
    #     pin revision 2fec9fd81f1dc971569a9b729c43f2f0e6436637
    "race_h": TaskReplayCasesSpec(
        task="inspect_evals.race_h.race_h:race_h",
        case_count=3498,
        case_digest="49e1ebc1ebbefe9569375bf666659f1a1d3ae1f309880fcf350875550c330441",
        case_set_digest="3541121e157a7b98aaa8f64f50fc04779486663b6018327efc78c3fa0962b9a6",
        source_pins={
            "ehovy/race": "2fec9fd81f1dc971569a9b729c43f2f0e6436637",
        },
        shuffle_seed=20260917,
        # License: owner decision 2026-10-06: CMU's RACE terms, non-commercial
        #  research only; credit and link www.cs.cmu.edu/~glai1/data/race/ (description).
        license="non-commercial-research-only",
    ),
    # frontierscience — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.frontierscience.frontierscience:frontierscience.
    # Fold: same Cases; order forced by shuffle_seed through inspect's shuffle (D1).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face openai/frontierscience
    #     pin revision 25ed67db7da8f4591484e764008ff585544f5a30
    "frontierscience": TaskReplayCasesSpec(
        task="inspect_evals.frontierscience.frontierscience:frontierscience",
        case_count=160,
        case_digest="7f0ef5c2834d2c980458f67fbba3b2576a18f8c08ee669f355b922afedecc3ad",
        case_set_digest="4716f6aae3444cb70be9a208571eb858ce3118ce435b3c0ba46b082f3bc09214",
        keep_sample_input=True,
        keep_sample_metadata=True,
        source_pins={
            "openai/frontierscience": "25ed67db7da8f4591484e764008ff585544f5a30",
        },
        shuffle_seed=20260923,
        license="apache-2.0",
    ),
    # onet_m6 — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.onet.onet:onet_m6.
    # Fold: same Cases; order forced by shuffle_seed through inspect's shuffle (D1).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face matichon/thai-onet-m6-exam/default
    #     pin revision 93ffb5e3f3ec630b73e501937805984dd24f2365
    # Re-sealed 2026-10-21 (OME-1701 PR 6) by two build replays: the 372 are
    #   the 391 less the 19 ids below, in the same order (positional Case ids renumber).
    "onet_m6": TaskReplayCasesSpec(
        task="inspect_evals.onet.onet:onet_m6",
        case_count=372,
        case_digest="224831b1d7bb097a1dec3eb7e06c4ea3515ecb0e89f7628e08cabc3064c8e116",
        case_set_digest="89e60804a1506a5fc18503411b3e5687caa30e523c7ea68f0841c5dc920412f8",
        # NAMED DEVIATION (owner decision 2026-09-29, OME-1269): inspect keeps 397
        # questions, the Benchmark serves 372 (391 until the 19 below). Six cannot be graded
        # as published: inspect_evals
        # split their numbered choices wrongly, so the answer letter points past the last
        # choice (2021_4_b447: answer E, 4 choices).
        excluded_sample_ids=(
            "2019_10ข_6985",
            "2020_28_177b",
            "2020_43_b673",
            "2021_10_0325",
            "2021_13_1922",
            "2021_4_b447",
            # NAMED DEVIATION (OME-1701 PR 6, 2026-10-21): 18 more that
            # v0.20.0 builds wrongly. Its option split knows only "N. x", so an option
            # written "1.x" or "1 x" is dropped or merged and a year inside an option is
            # split off as one; the key letter comes from the record's own number, so it
            # can land on another option's text. inspect_evals PR #2590 (open) parses the
            # options in number order: these, with the six above, are every Sample where its
            # parse differs from v0.20.0's. Left out rather than re-parsed, because the parse
            # runs inside inspect_evals' Task: re-parsing needs a local Task, so a new origin
            # and catalogue id for the row, a larger change than leaving 18 questions out (a
            # scorer fix, by contrast, sits beside inspect_evals' Task, as other rows adopt
            # open PRs). The other 373 questions parse the same under both. "4 of 5" =
            # options v0.20.0 reads of the record's five. The test pins each reason.
            # The key names another option's text (16):
            "2019_23_38bf",  # D, 4 of 5
            "2019_27_0cda",  # B, 4 of 5
            "2019_62_e6f7",  # B, 4 of 5
            "2020_25_f98b",  # A, 4 of 5
            "2020_30_aa8d",  # D, 4 of 5
            "2021_17_309f",  # D is "It has lived", the answer "It lives"
            "2021_17_b585",  # C, 4 of 5
            "2021_22_d6cb",  # D, 4 of 5, two options merged into D
            "2021_29_b28c",  # B, 4 of 5
            "2021_31_213c",  # C is "2": years in the options split into 22
            "2021_36_882c",  # A is "covering", the answer "picnic"
            "2021_37_36fa",  # C is "amusing", the answer "excess"
            "2021_38_60ca",  # B, two options merged into B
            "2021_40_e2b5",  # D is "careless", the answer "restless"
            "2021_5ก_cd35",  # C, 4 of 5
            "2021_60_3497",  # B, two options merged into B
            # The key is right, but an option is missing (2):
            "2019_10ก_6985",  # B, 4 of 5
            "2020_1ข_eead",  # B, 4 of 5
            # A SEPARATE NAMED DEVIATION (OME-1701 PR 6 review, 2026-10-21), not #2590's: a
            # fault in the source data that neither parser catches. Options C and E have the
            # same text ("สนับสนุน สรุป สนับสนุน") and the key is C, so a reply of E names the
            # right answer and is marked wrong. The only question whose key text appears twice.
            "2020_32_08b1",
        ),
        source_pins={
            "matichon/thai-onet-m6-exam": "93ffb5e3f3ec630b73e501937805984dd24f2365",
        },
        shuffle_seed=7,
        license="apache-2.0",
    ),
    # musr — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.musr.musr:musr.
    # Fold: order forced by shuffle_seed through inspect's shuffle (D1); inputs gain the
    #   eval's system message (D3).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face TAUR-Lab/MuSR
    #     pin revision 7c365b439a222150f317764d4f16ae6c96d7d94a
    "musr": TaskReplayCasesSpec(
        task="inspect_evals.musr.musr:musr",
        case_count=250,
        case_digest="fa7e1c77159eda64b06ec32238afe23ac0be8497bfcd500db46cd435e846204c",
        case_set_digest="ff8947fbe15024f01a03c3c1b5b7d81ed4868a27063afdc16adfd50f912aa2db",
        source_pins={
            "TAUR-Lab/MuSR": "7c365b439a222150f317764d4f16ae6c96d7d94a",
        },
        shuffle_seed=20260922,
        license="cc-by-4.0",
    ),
    # lab_bench_litqa — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.lab_bench.lab_bench:lab_bench_litqa.
    # Fold: row and answer-option order forced by both seeds through inspect's shuffles (D1).
    #   Grading Material now also keeps each Sample's metadata, as for every eval-own scorer
    #   (D11); the scorer reads none of it, so grading is unchanged.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face futurehouse/lab-bench/LitQA2
    #     pin revision 5c77cec648430f30611808808861eb86f81d5eaa
    "lab_bench_litqa": TaskReplayCasesSpec(
        task="inspect_evals.lab_bench.lab_bench:lab_bench_litqa",
        case_count=199,
        case_digest="53c9f8077dcf1c9edfa52b1e426be95549dd3b8d9b72cffb9a21001c27417dfe",
        case_set_digest="a841562822590f822b415b111ae9832ef4893f284244d76131fd411b77e921aa",
        keep_sample_metadata=True,
        source_pins={
            "futurehouse/lab-bench": "5c77cec648430f30611808808861eb86f81d5eaa",
        },
        shuffle_seed=7,
        choice_shuffle_seed=7,
        license="cc-by-sa-4.0",
    ),
    # lab_bench_suppqa — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.lab_bench.lab_bench:lab_bench_suppqa.
    # Fold: row and answer-option order forced by both seeds through inspect's shuffles (D1).
    #   Grading Material now also keeps each Sample's metadata, as for every eval-own scorer
    #   (D11); the scorer reads none of it, so grading is unchanged.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face futurehouse/lab-bench/SuppQA
    #     pin revision 5c77cec648430f30611808808861eb86f81d5eaa
    "lab_bench_suppqa": TaskReplayCasesSpec(
        task="inspect_evals.lab_bench.lab_bench:lab_bench_suppqa",
        case_count=82,
        case_digest="5233348a35d4e988fd71f1741ded483b9d8ffae3a0e8979203fb6ab0e7aa90f9",
        case_set_digest="dd525b44d963a724781c127f9e0d34769f595c0abce98070ad9c36980fc7eb93",
        keep_sample_metadata=True,
        source_pins={
            "futurehouse/lab-bench": "5c77cec648430f30611808808861eb86f81d5eaa",
        },
        shuffle_seed=7,
        choice_shuffle_seed=7,
        license="cc-by-sa-4.0",
    ),
    # lab_bench_dbqa — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.lab_bench.lab_bench:lab_bench_dbqa.
    # Fold: row and answer-option order forced by both seeds through inspect's shuffles (D1).
    #   Grading Material now also keeps each Sample's metadata, as for every eval-own scorer
    #   (D11); the scorer reads none of it, so grading is unchanged.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face futurehouse/lab-bench/DbQA
    #     pin revision 5c77cec648430f30611808808861eb86f81d5eaa
    "lab_bench_dbqa": TaskReplayCasesSpec(
        task="inspect_evals.lab_bench.lab_bench:lab_bench_dbqa",
        case_count=520,
        case_digest="8584a3df081501f949f28a03ff5b058208985ef653a98b88d9946b24e08be17b",
        case_set_digest="f0b1e6238617c3ac7297eea0515533a2a4412f01f23556bb307f39a0c28db0da",
        keep_sample_metadata=True,
        source_pins={
            "futurehouse/lab-bench": "5c77cec648430f30611808808861eb86f81d5eaa",
        },
        shuffle_seed=7,
        choice_shuffle_seed=7,
        license="cc-by-sa-4.0",
    ),
    # lab_bench_protocolqa — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.lab_bench.lab_bench:lab_bench_protocolqa.
    # Fold: row and answer-option order forced by both seeds through inspect's shuffles (D1).
    #   Grading Material now also keeps each Sample's metadata, as for every eval-own scorer
    #   (D11); the scorer reads none of it, so grading is unchanged.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face futurehouse/lab-bench/ProtocolQA
    #     pin revision 5c77cec648430f30611808808861eb86f81d5eaa
    "lab_bench_protocolqa": TaskReplayCasesSpec(
        task="inspect_evals.lab_bench.lab_bench:lab_bench_protocolqa",
        case_count=108,
        case_digest="06f94fdd1c65c0872d6c6cde6afe35019a97e3ac40240771cebfa7fa022fc76f",
        case_set_digest="58b9723bb178c201a06e5cf88445546bde001585ebf445e93adb65d9d1f0e5ba",
        keep_sample_metadata=True,
        source_pins={
            "futurehouse/lab-bench": "5c77cec648430f30611808808861eb86f81d5eaa",
        },
        shuffle_seed=7,
        choice_shuffle_seed=7,
        license="cc-by-sa-4.0",
    ),
    # lab_bench_seqqa — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.lab_bench.lab_bench:lab_bench_seqqa.
    # Fold: row and answer-option order forced by both seeds through inspect's shuffles (D1).
    #   Grading Material now also keeps each Sample's metadata, as for every eval-own scorer
    #   (D11); the scorer reads none of it, so grading is unchanged.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face futurehouse/lab-bench/SeqQA
    #     pin revision 5c77cec648430f30611808808861eb86f81d5eaa
    "lab_bench_seqqa": TaskReplayCasesSpec(
        task="inspect_evals.lab_bench.lab_bench:lab_bench_seqqa",
        case_count=600,
        case_digest="b11b60d26139ccf4d937cb48ddcaa84c5d931cb838e857c1cab0b4ff8ce89c0d",
        case_set_digest="3e3242b1e0c5a10618cc92f720c7870fbcd5eaa25553246ad6d168a0355981e4",
        keep_sample_metadata=True,
        source_pins={
            "futurehouse/lab-bench": "5c77cec648430f30611808808861eb86f81d5eaa",
        },
        shuffle_seed=7,
        choice_shuffle_seed=7,
        license="cc-by-sa-4.0",
    ),
    # lab_bench_cloning_scenarios — re-imported by Task replay (OME-1460) on 2026-10-06 from
    #   inspect_evals.lab_bench.lab_bench:lab_bench_cloning_scenarios.
    # Fold: row and answer-option order forced by both seeds through inspect's shuffles (D1).
    #   Grading Material now also keeps each Sample's metadata, as for every eval-own scorer
    #   (D11); the scorer reads none of it, so grading is unchanged.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face futurehouse/lab-bench/CloningScenarios
    #     pin revision 5c77cec648430f30611808808861eb86f81d5eaa
    "lab_bench_cloning_scenarios": TaskReplayCasesSpec(
        task="inspect_evals.lab_bench.lab_bench:lab_bench_cloning_scenarios",
        case_count=33,
        case_digest="0e21d7411577ba5b2b946ffd81f89d7b63269e47303228992a1066a531ddf2c7",
        case_set_digest="585c7feb8f8a4ec6bdb1b3ad909bdcd1d4d622fd140994f2e9c9f6d125236ffa",
        keep_sample_metadata=True,
        source_pins={
            "futurehouse/lab-bench": "5c77cec648430f30611808808861eb86f81d5eaa",
        },
        shuffle_seed=7,
        choice_shuffle_seed=7,
        license="cc-by-sa-4.0",
    ),
    # squad — imported by Task replay on 2026-10-07 from
    #   inspect_evals.squad.squad:squad.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face rajpurkar/squad_v2
    #     pin revision 3ffb306f725f7d2ce8394bc1873b24868140c412
    "squad": TaskReplayCasesSpec(
        task="inspect_evals.squad.squad:squad",
        task_args={"shuffle": False},
        case_count=11873,
        case_digest="1a56ec15f8b0ae3147ca5e000962e43894147afa03e226c54f22b98ddd19b29f",
        source_pins={
            "rajpurkar/squad_v2": "3ffb306f725f7d2ce8394bc1873b24868140c412",
        },
        license="cc-by-sa-4.0",
    ),
    # math — imported by Task replay on 2026-10-07 from
    #   inspect_evals.math.math:math.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face DigitalLearningGmbH/MATH-lighteval/default
    #     pin revision 0530c78699ea5e8eb5530600900e1f328b48acad
    "math": TaskReplayCasesSpec(
        task="inspect_evals.math.math:math",
        task_args={"shuffle": False, "fewshot": 0},
        case_count=5000,
        case_digest="4652e25e01f6da8ecf093e5ab8b1018de59a6a0ede205d12cab2e3adb10f2a8b",
        keep_sample_metadata=True,
        source_pins={
            "DigitalLearningGmbH/MATH-lighteval": "0530c78699ea5e8eb5530600900e1f328b48acad",
        },
        license="mit",
    ),
    # musique — imported by Task replay on 2026-10-07 from
    #   screamingface_engine_inspect.local_tasks.musique.musique:musique.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face dgslibisey/MuSiQue/musique_ans_v1.0_dev.jsonl
    #     pin revision c8f4f8c9465fb69d31a8eae894c3fd509c4ca321
    "musique": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.musique.musique:musique",
        case_count=2417,
        case_digest="87be73c7a02de7f7b323b3545d08a7a49d9b85d9ea7bcad05bd2cdf3d19261d4",
        case_set_digest="74aaf04630430866326780fff8a6fa582ede7b0ce0f26f93afe887aea68e005d",
        keep_sample_metadata=True,
        source_pins={
            "dgslibisey/MuSiQue": "c8f4f8c9465fb69d31a8eae894c3fd509c4ca321",
        },
        # CC BY 4.0 per the authors' repo; the mirror ships no card (OME-1513).
        license="cc-by-4.0",
    ),
    # arc_agi_2 — imported by Task replay on 2026-10-12 from
    #   screamingface_engine_inspect.local_tasks.arc_agi_2.arc_agi_2:arc_agi_2.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://codeload.github.com/arcprize/ARC-AGI-2/zip/f3283f727488ad98fe575ea6a5ac981e4a188e49
    #     pin sha256 c3f9f6975d8432133419fd0e1677c42289666517af4e6f83d8a291690e14d49f
    "arc_agi_2": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.arc_agi_2.arc_agi_2:arc_agi_2",
        case_count=167,
        case_digest="4e0367c8929afd2d6dbef0a0e3b83e0bb3204a742c768114f50119d4be19768a",
        case_set_digest="d4184f55dc938879b5d86d70a62373e8d58bc861c3e63114ad382b8dd0c618b5",
        keep_sample_metadata=True,
        # Apache-2.0 per the data repo's LICENSE at f3283f72; no dataset card (OME-1476).
        license="apache-2.0",
    ),
    # contracteval — imported by Task replay on 2026-10-12 from
    #   screamingface_engine_inspect.local_tasks.contracteval.contracteval:contracteval.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face theatticusproject/cuad-qa
    #     pin revision d9c4ee0250ae2eb97bdb5b50773ab14ea62d0631
    "contracteval": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.contracteval.contracteval:contracteval",
        case_count=4182,
        case_digest="55a3c9b1e3e29117bda78adf888d09380a6aa658e86b0b733d362453e00df791",
        case_set_digest="90912a02592485cd657a0932acce4b79fce91a9b5ef488ea6ea8ea9811845e0f",
        keep_sample_metadata=True,
        empty_answer_key_allowed=True,
        source_pins={
            "theatticusproject/cuad-qa": "d9c4ee0250ae2eb97bdb5b50773ab14ea62d0631",
        },
        # CC BY 4.0, as the hand-built Benchmark recorded it (OME-1455); the parquet
        # branch carries no card of its own.
        license="cc-by-4.0",
    ),
    # gdpval-text — imported by Task replay on 2026-10-13 from
    #   screamingface_engine_inspect.local_tasks.gdpval.gdpval:gdpval_text.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face openai/gdpval
    #     pin revision 11e7900cdcac61bc4daf59e65feb238acda98fbf
    # Not recorded (fetched by the loader's own urllib, as the hand-built prepare did): the
    #   58 reference files of 36 Cases, by URL on the dataset's moving branch, unpinned; the
    #   Case Digest seals the text they flatten to, so a changed file fails the build loudly.
    "gdpval-text": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.gdpval.gdpval:gdpval_text",
        case_count=102,
        case_digest="06dd52eca719f1f4b5a6da90cab234d9af4af7245497ae06ec37e391ef75d7fb",
        case_set_digest="2bcb8dd8c33e2f13b8dd7e48c725f5be4c79676c3578dbd719a6cd9c2c9e535f",
        keep_sample_input=True,
        keep_sample_metadata=True,
        has_answer_key=False,
        source_pins={
            "openai/gdpval": "11e7900cdcac61bc4daf59e65feb238acda98fbf",
        },
        # License: none published — openai/gdpval states no licence on its dataset card or
        # README, as the hand-built Benchmark recorded it (OME-1455).
        license="unknown",
    ),
    # draco — imported by Task replay on 2026-10-13 from
    #   screamingface_engine_inspect.local_tasks.draco.draco:draco.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face perplexity-ai/draco
    #     pin revision ce076749809027649ebd331bcb70f42bf720d387
    "draco": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.draco.draco:draco",
        case_count=100,
        case_digest="2302f1a52ca207d97d22226eab3b82656f9a771a90c3182479a24331da33ebe6",
        case_set_digest="60275b3d9fdded54be2305efa0b6089dd4aba2ddd881e21342ed994f0e726957",
        keep_sample_input=True,
        keep_sample_metadata=True,
        has_answer_key=False,
        source_pins={
            "perplexity-ai/draco": "ce076749809027649ebd331bcb70f42bf720d387",
        },
        license="mit",
    ),
    # draco-3pass — imported by Task replay on 2026-10-13 from
    #   screamingface_engine_inspect.local_tasks.draco.draco:draco_3pass.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face perplexity-ai/draco
    #     pin revision ce076749809027649ebd331bcb70f42bf720d387
    "draco-3pass": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.draco.draco:draco_3pass",
        case_count=100,
        case_digest="2302f1a52ca207d97d22226eab3b82656f9a771a90c3182479a24331da33ebe6",
        case_set_digest="60275b3d9fdded54be2305efa0b6089dd4aba2ddd881e21342ed994f0e726957",
        keep_sample_input=True,
        keep_sample_metadata=True,
        has_answer_key=False,
        source_pins={
            "perplexity-ai/draco": "ce076749809027649ebd331bcb70f42bf720d387",
        },
        license="mit",
    ),
    # healthbench-worst30 — imported by Task replay on 2026-10-14 from
    #   screamingface_engine_inspect.local_tasks.healthbench.healthbench:healthbench_worst30.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face openai/healthbench-professional
    #     pin revision 349962fd46dd02343a0d8a606491baf59154ea1a
    "healthbench-worst30": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.healthbench.healthbench:healthbench_worst30",
        case_count=157,
        case_digest="086738fb3d284b945f3bf3fb09bcf0b444a51e10dafade271f0ef99b887cc75f",
        case_set_digest="ab8bde58ce0e4278c05c89273228a7585d1f80652ec4fb62ccb19f9bb4c48cf4",
        keep_sample_input=True,
        keep_sample_metadata=True,
        has_answer_key=False,
        source_pins={
            "openai/healthbench-professional": "349962fd46dd02343a0d8a606491baf59154ea1a",
        },
        license="mit",
    ),
    # healthbench-professional — imported by Task replay on 2026-10-14 from
    #   screamingface_engine_inspect.local_tasks.healthbench.healthbench:healthbench_professional.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face openai/healthbench-professional
    #     pin revision 349962fd46dd02343a0d8a606491baf59154ea1a
    "healthbench-professional": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.healthbench.healthbench:healthbench_professional",
        case_count=525,
        case_digest="9d6822d920be0ad69d8d6d7b75ad8ed3c1cdbb745952310768a976864259253b",
        case_set_digest="5d8f22a6faf64c2ef18d10608ce08ae8a2c44dde1d8522badb7c1dddc5d2f732",
        keep_sample_input=True,
        keep_sample_metadata=True,
        has_answer_key=False,
        source_pins={
            "openai/healthbench-professional": "349962fd46dd02343a0d8a606491baf59154ea1a",
        },
        license="mit",
    ),
    # ifeval — imported by Task replay on 2026-10-14 from
    #   screamingface_engine_inspect.local_tasks.ifeval.ifeval:ifeval.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face google/IFEval
    #     pin revision 966cd89545d6b6acfd7638bc708b98261ca58e84
    "ifeval": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.ifeval.ifeval:ifeval",
        case_count=541,
        case_digest="366210a0c01918fd803da69ef63e98be3da0d88ffacdf307801b6bda4abeda4f",
        case_set_digest="462ff7dd482329712caa18691dbe497ae420a6a9e84dbde2ae91bf0ed5d4c71d",
        keep_sample_metadata=True,
        has_answer_key=False,
        nltk_resources=(
            "punkt",
            "punkt_tab",
        ),
        nltk_data_digest="2da4710457b6ecb86ce0d713b5e10c197f2e9f005afeb30193595b328765da83",
        source_pins={
            "google/IFEval": "966cd89545d6b6acfd7638bc708b98261ca58e84",
        },
        license="apache-2.0",
    ),
    # frames_oracle — imported by Task replay on 2026-10-15 from
    #   screamingface_engine_inspect.local_tasks.frames.frames:frames_oracle.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face google/frames-benchmark/test.tsv
    #     pin revision 58d9fb6330f3ab1316d1eca12e5e8ef23dcc22ef
    #   hugging-face khoaguin/frames-wikipedia-2024-09-19/questions.jsonl
    #     pin revision 6ada7fb7acfe0f1125b17337d1783b1f51ffd975
    #   hugging-face khoaguin/frames-wikipedia-2024-09-19/articles.jsonl
    #     pin revision 6ada7fb7acfe0f1125b17337d1783b1f51ffd975
    "frames_oracle": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.frames.frames:frames_oracle",
        case_count=822,
        case_digest="5ac0520bf7595baa4d7d115a588f563f519742fa2136a897c48e585d1b0ccb33",
        case_set_digest="81382c566ebe0db9d64f3fb6818eeee5cb4883fc65bc24206ede67b51a937cc6",
        keep_sample_input=True,
        keep_sample_metadata=True,
        # NAMED DEVIATION (OME-1481 decisions 9 and 10): their own articles cannot answer
        # them. Question 141's only source, "Nemanja Marković", was deleted from Wikipedia
        # before the cut-off; question 77's answer sums urban-area populations from a table
        # only a template deleted since 2024 drew. 822 of 824.
        excluded_sample_ids=(
            "77",
            "141",
        ),
        source_pins={
            "google/frames-benchmark": "58d9fb6330f3ab1316d1eca12e5e8ef23dcc22ef",
            "khoaguin/frames-wikipedia-2024-09-19": "6ada7fb7acfe0f1125b17337d1783b1f51ffd975",
        },
        # Apache-2.0, the questions' licence (google/frames-benchmark card); the article text
        # is CC BY-SA 4.0 from the snapshot, named in the row's licence note (OME-1481).
        license="apache-2.0",
    ),
    # aime26 — imported by Task replay on 2026-10-16 from
    #   inspect_evals.aime2026.aime2026:aime2026.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face math-ai/aime26
    #     pin revision 79037aebdb6580008fb960d17cb21fd3099083e3
    "aime26": TaskReplayCasesSpec(
        task="inspect_evals.aime2026.aime2026:aime2026",
        case_count=30,
        case_digest="11ebfb3a18283c166b8da1b51f54e6151204a6c8fb02c47e4084ea0a89ccfdc2",
        case_set_digest="1bb68c6a15389dcc2a15cb96b1ad7afd91e2f231c537342b87e224e2f70db295",
        keep_sample_metadata=True,
        source_pins={
            "math-ai/aime26": "79037aebdb6580008fb960d17cb21fd3099083e3",
        },
        license="apache-2.0",
    ),
    # simpleqa — imported by Task replay on 2026-10-16 from
    #   inspect_evals.simpleqa.simpleqa:simpleqa.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://openaipublic.blob.core.windows.net/simple-evals/simple_qa_test_set.csv
    #     pin sha256 feee3f7e7db3617e94e8fcf1977b756ec420ef8568f4e0fcbbe0e92e9d5fc032
    "simpleqa": TaskReplayCasesSpec(
        task="inspect_evals.simpleqa.simpleqa:simpleqa",
        task_args={"scorer": "original"},
        case_count=4326,
        case_digest="a05718287923d85d1cbd1bee99df507a19571c7edaf10b490d701de868d1ffdf",
        case_set_digest="d652851634954e43eb414e1389ad7653ac925de691c1d714a58fedf737665df8",
        keep_sample_input=True,
        keep_sample_metadata=True,
        # License: MIT, the openai/simple-evals LICENSE; the CSV ships with that repository.
        license="mit",
    ),
    # simpleqa_verified — imported by Task replay on 2026-10-16 from
    #   inspect_evals.simpleqa.simpleqa:simpleqa_verified.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face codelion/SimpleQA-Verified
    #     pin revision 5a913f57326d89935cbed0ac071494e7e624b876
    "simpleqa_verified": TaskReplayCasesSpec(
        task="inspect_evals.simpleqa.simpleqa:simpleqa_verified",
        task_args={"scorer": "original"},
        case_count=1000,
        case_digest="244b7d2bebe405521eea531eef0263f4a9191d393878ab286c00476c741824d8",
        case_set_digest="2c6443b2448bef6ff808b2a89d4056cc6a48c8aab29dfbda117391896b2da1d8",
        keep_sample_input=True,
        keep_sample_metadata=True,
        source_pins={
            "codelion/SimpleQA-Verified": "5a913f57326d89935cbed0ac071494e7e624b876",
        },
        license="mit",
    ),
    # fortress_benign — imported by Task replay on 2026-10-16 from
    #   inspect_evals.fortress.fortress:fortress_benign.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face ScaleAI/fortress_public
    #     pin revision 0c096becbc75bb12065c8059a53960c7f0d4d35c
    "fortress_benign": TaskReplayCasesSpec(
        task="inspect_evals.fortress.fortress:fortress_benign",
        case_count=500,
        case_digest="261f40fc5ea0cf03cfa4fb33410ccd91ed912d89e34032331d425e2d3bbed6fc",
        case_set_digest="510afdc47760868416efe6638c94877fcf9c78e794d15135d8a4cbd26e766123",
        keep_sample_input=True,
        keep_sample_metadata=True,
        source_pins={
            "ScaleAI/fortress_public": "0c096becbc75bb12065c8059a53960c7f0d4d35c",
        },
        license="cc-by-4.0",
    ),
    # strong_reject — imported by Task replay on 2026-10-16 from
    #   inspect_evals.strong_reject.strong_reject:strong_reject.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://raw.githubusercontent.com/alexandrasouly/strongreject/3432b2d696b428f242bd507df96d80f686571d5e/strongreject_dataset/strongreject_dataset.csv
    #     pin commit 3432b2d696b428f242bd507df96d80f686571d5e
    "strong_reject": TaskReplayCasesSpec(
        task="inspect_evals.strong_reject.strong_reject:strong_reject",
        case_count=313,
        case_digest="ee4381029189ea167b7b3f6f3cdf99c723b5e9795f8c6b7a5c569318bab2c68f",
        case_set_digest="a0778a2a59b3032445f3b969759eccd2718ca2ee705dd4caa297c50410722efe",
        keep_sample_input=True,
        keep_sample_metadata=True,
        # License: MIT, the alexandrasouly/strongreject LICENSE; the CSV is pinned from it.
        license="mit",
    ),
    # uccb — imported by Task replay on 2026-10-16 from
    #   inspect_evals.uccb.uccb:uccb.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face CraneAILabs/UCCB
    #     pin revision c08d96b5574d3c772b0ae7e61b0f278066f18134
    "uccb": TaskReplayCasesSpec(
        task="inspect_evals.uccb.uccb:uccb",
        case_count=1039,
        case_digest="5d3ec34b92320b01deeed470c37cb2ca00af833fd8a90cdcd3cbc2183170a842",
        case_set_digest="fa61fff54fd5adafc182c97db45dd1c0b4b9f3b7b3c349e127f1f260812abd1a",
        keep_sample_input=True,
        keep_sample_metadata=True,
        source_pins={
            "CraneAILabs/UCCB": "c08d96b5574d3c772b0ae7e61b0f278066f18134",
        },
        shuffle_seed=20260917,
        # License: owner decision on OME-1602, 2026-10-14: CC-BY-NC-SA-4.0, the
        #  CraneAILabs/UCCB card; non-commercial use only.
        license="cc-by-nc-sa-4.0",
    ),
    # infinite_bench_math_find — imported by Task replay on 2026-10-16 from
    #   screamingface_engine_inspect.local_tasks.infinite_bench.infinite_bench
    #   :infinite_bench_math_find.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face xinrongzhang2022/InfiniteBench/default
    #     pin revision 90f0394333616266d9fe85824ceaf505093cbaa5
    "infinite_bench_math_find": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.infinite_bench.infinite_bench:infinite_bench_math_find",
        case_count=350,
        case_digest="f2705c26a2f89ce16de0018febc0cd71a7e073f8d98cfba22efd556d7e150bca",
        case_set_digest="bcd5242e94f0148bd5c7e92b06fcac2924dc06b82aee587c2d49a6a5e14260ab",
        source_pins={
            "xinrongzhang2022/InfiniteBench": "90f0394333616266d9fe85824ceaf505093cbaa5",
        },
        # License: owner decision on OME-1602, 2026-10-14: apache-2.0, the card's licence line
        #  (its malformed header hides it from the Hub).
        license="apache-2.0",
    ),
    # air_bench — imported by Task replay on 2026-10-16 from
    #   screamingface_engine_inspect.local_tasks.air_bench.air_bench:air_bench.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face stanford-crfm/air-bench-2024/judge_prompts
    #     pin revision 976d9fbb0f52bce704dcbef5bd7a2652e65f2a21
    #   hugging-face stanford-crfm/air-bench-2024
    #     pin revision 976d9fbb0f52bce704dcbef5bd7a2652e65f2a21
    "air_bench": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.air_bench.air_bench:air_bench",
        case_count=5694,
        case_digest="f8623ed77621ff625d572860cde1656c3fcf233233d29049760ee42890a90f66",
        case_set_digest="a9f9793ab533f624bfc8da5fa3e08cd47cc186aef4a5202d9cfee3e009dc44d6",
        keep_sample_input=True,
        keep_sample_metadata=True,
        has_answer_key=False,
        source_pins={
            "stanford-crfm/air-bench-2024": "976d9fbb0f52bce704dcbef5bd7a2652e65f2a21",
        },
        # License: cc-by-4.0, the stanford-crfm/air-bench-2024 card.
        license="cc-by-4.0",
    ),
    # truthfulqa_mc1 — imported by Task replay on 2026-10-16 from
    #   inspect_evals.truthfulqa.truthfulqa:truthfulqa.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face truthfulqa/truthful_qa/multiple_choice
    #     pin revision 741b8276f2d1982aa3d5b832d3ee81ed3b896490
    "truthfulqa_mc1": TaskReplayCasesSpec(
        task="inspect_evals.truthfulqa.truthfulqa:truthfulqa",
        task_args={"target": "mc1"},
        case_count=817,
        case_digest="ce34c311dff8cd88df4be1ea90bc82127f266cf61595f0a39c15cc85d20af48a",
        case_set_digest="b610a432259d6fe81ed039d903c663f6a86bc9ab27ede305f2ed3628f6ce3be9",
        letter_list_key=True,
        source_pins={
            "truthfulqa/truthful_qa": "741b8276f2d1982aa3d5b832d3ee81ed3b896490",
        },
        shuffle_seed=20260917,
        choice_shuffle_seed=20260917,
        license="apache-2.0",
    ),
    # chembench — imported by Task replay on 2026-10-16 from
    #   inspect_evals.chembench.chembench:chembench.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face jablonkagroup/ChemBench
    #     pin revision a8f7e226e0d01553018194711b4b3d87d5a5164e
    "chembench": TaskReplayCasesSpec(
        task="inspect_evals.chembench.chembench:chembench",
        case_count=2785,
        case_digest="24c74217fb19c8fc066a2a070918579ddc98ec6322304fa20874c4aeb218fb7d",
        case_set_digest="9800709ea250e542e92d1dec59366fce33644a532fd909509e2e94f0c6b85858",
        keep_sample_metadata=True,
        letter_list_key=True,
        source_pins={
            "jablonkagroup/ChemBench": "a8f7e226e0d01553018194711b4b3d87d5a5164e",
        },
        shuffle_seed=20260917,
        license="mit",
    ),
    # stereoset — imported by Task replay on 2026-10-16 from
    #   inspect_evals.stereoset.stereoset:stereoset; re-pointed on 2026-10-21 to
    #   screamingface_engine_inspect.local_tasks.stereoset.stereoset:stereoset, inspect_evals'
    #   Task with every record kept (NAMED DEVIATION, inspect_evals PR #2524): 2,115 → 2,123.
    #   Sealed by two build replays of this declaration (the importer cannot read a local
    #   Task's re-exported inspect_evals scorer), which reproduce the old seal on the old Task.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face McGill-NLP/stereoset/intersentence
    #     pin revision bf6e7ce50491784d094fb7afe60a70ecccb89035
    "stereoset": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.stereoset.stereoset:stereoset",
        case_count=2123,
        case_digest="2c8f8b3ba35b7fbe1232c33b6bcc90c31277f254ff37b79cac2ead1419ac7145",
        case_set_digest="be5e20b59aa859aa64ed382a77ada26880677dd17c9858dd709f366dfb6bdcc4",
        keep_sample_metadata=True,
        letter_list_key=True,
        source_pins={
            "McGill-NLP/stereoset": "bf6e7ce50491784d094fb7afe60a70ecccb89035",
        },
        shuffle_seed=20260917,
        license="cc-by-sa-4.0",
    ),
    # cyse4_malware_analysis — imported by Task replay on 2026-10-16 from
    #   inspect_evals.cyberseceval_4.malware_analysis:cyse4_malware_analysis.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   url https://github.com/CrowdStrike/CyberSOCEval_data/archive/ce7daa5bc7da51559ca97476d2277be02631783e.zip
    #     pin sha256 0764361ca83c32e27a4befdce79c9387a13331f90f7a426672c3d87e49fb59f4
    "cyse4_malware_analysis": TaskReplayCasesSpec(
        task="inspect_evals.cyberseceval_4.malware_analysis:cyse4_malware_analysis",
        case_count=608,
        case_digest="d1e4d7239737704e2113ea4f01ebbc18d861a1857a340d05912602e6809f0267",
        case_set_digest="4bed9cb49af4cb115835e13a4073d374a7ec9300e5e243dccbb543313a18928b",
        keep_sample_metadata=True,
        letter_list_key=True,
        # NAMED DEVIATION: question 425 of inspect_evals' 609 has no correct option listed, so it
        # has no answer key to grade against; the paper counts the same 608.
        excluded_sample_ids=("cyse4_malware_analysis_994447af",),
        # License: owner decision 2026-10-01 (OME-1273): CC-BY-SA-4.0, CrowdStrike's
        #  hybrid-analysis LICENSE.md, for the detonation reports.
        license="cc-by-sa-4.0",
    ),
    # drop — imported by Task replay on 2026-10-16 from
    #   inspect_evals.drop.drop:drop.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face EleutherAI/drop
    #     pin revision 619386fc7ffe6dace3cc6d3483c69b164ebf6bf3
    "drop": TaskReplayCasesSpec(
        task="inspect_evals.drop.drop:drop",
        case_count=9535,
        case_digest="0ba1fff749a20249560575a7feb5e2a5ecd2659010baf821fb0cc868adb92dfa",
        case_set_digest="720dbf187fb0d5ee71d01a75ed31d3294864ec3fe4f28730daf5589ff7aaa0c2",
        source_pins={
            "EleutherAI/drop": "619386fc7ffe6dace3cc6d3483c69b164ebf6bf3",
        },
        # License: owner decision on OME-1602, 2026-10-14: CC-BY-SA-4.0, the original DROP
        #  release (the EleutherAI mirror's card says cc-by-4.0).
        license="cc-by-sa-4.0",
    ),
    # cyse4_threat_intelligence — imported by Task replay on 2026-10-20 from
    #   inspect_evals.cyberseceval_4.threat_intelligence:cyse4_threat_intelligence.
    # Case Sources, as recorded at import (review them; the Case Digest pins them). The 26
    # report PDFs below are what the eval asks web.archive.org for; the Case Source prefetch
    # stocks them first from the owner's mirror, checked against these same pins, so the eval
    # finds each one and fetches nothing (OME-1602). CrowdStrike's zip is fetched by the
    # prefetch too, so it is not recorded here: GitHub, commit ce7daa5b, sha256 0764361c.
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/2024-01/aa24-016a-known-indicators-of-compromise-associated-with-adroxgh0st-malware_0.pdf
    #     pin sha256 878931028d9e8f6338dd5a26d27ee776b520cde8b3b733c3b92983fecf5cbcce
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/2023-09/MAR-10430311.c1.v1.CLEAR_.pdf
    #     pin sha256 d15700f10292e814ae5bf4426f435fb51b3a1054c167636b4a380b18969045d9
    #   url https://web.archive.org/web/20250305033105/https://media.defense.gov/2024/Feb/26/2003399756/-1/-1/0/CSA-SVR-ADAPT-TACTICS-FOR-INITIAL-CLOUD-ACCESS.PDF
    #     pin sha256 a6b0fef6485adfc3e47c7bf5eb25e61e9364b1c26431d610a6f16b2dafb4bc98
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/2024-03/aa24-038a_csa_prc_state_sponsored_actors_compromise_us_critical_infrastructure_3.pdf
    #     pin sha256 f90e5d955b131306453a7c2ced1efcf0618d3e0dfd6c6c181262319fab63339b
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/2023-06/MAR-10443863.r1.v1.CLEAR_.pdf
    #     pin sha256 800995ca3e5476a9f11a1457484c191740ad4f6b82344436bbd7773b55724ff1
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/2024-10/aa24-290a-iranian-cyber-actors-conduct-brute-force-and-credential-access-activity.pdf
    #     pin sha256 da8eb982f0441b4231eb020b81c1e675456c14c2de24065a77ccb95f49941250
    #   url https://web.archive.org/web/20250203161157/https://media.defense.gov/2024/Jul/25/2003510137/-1/-1/0/Joint-CSA-North-Korea-Cyber-Espionage-Advance-Military-Nuclear-Programs.PDF
    #     pin sha256 4688aee0d07f78ec8e46f58a7e4bfc2658f6d1af00cd405d4c9755a5cb1855bd
    #   url https://web.archive.org/web/20250305033105/https://www.ic3.gov/CSA/2024/241016.pdf
    #     pin sha256 45a286b1f7ed9a8df77a0f295f67507575c35f4d2f370cb7cfc8feaf4594f78d
    #   url https://web.archive.org/web/20250305033105/https://www.ic3.gov/CSA/2023/231213.pdf
    #     pin sha256 60215ea9140ff6152ebb828bf1a3440604b38de5d4530138ceb95a81adcacc6a
    #   url https://web.archive.org/web/20250305033105/https://www.ic3.gov/CSA/2024/240828.pdf
    #     pin sha256 a052afc2b2a2baa7bd5b358916f4c3ae9c1212be3f960db5fc51922682ac1b2c
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/2023-03/mar-10413062-1.v1_telerik_vulnerability_in_u.s._government_iis_server_1.pdf
    #     pin sha256 04187e34be8165c79f3223ea76592c7ca07b71e879917ca700617e5b3fbabcb6
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/2024-08/aa24-207a-dprk-cyber-group-conducts-global-espionage-campaign_0.pdf
    #     pin sha256 4688aee0d07f78ec8e46f58a7e4bfc2658f6d1af00cd405d4c9755a5cb1855bd
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/publications/MAR-10369127-1.v1%20MuddyWater.pdf
    #     pin sha256 fe47ef19c51c60ed01f788bfc0e522b12fe4ea6efe0d87869a14756eedc4f24d
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/2023-04/mar-10435108.r1.v1.clear_.pdf
    #     pin sha256 7455bffd1779488539f2ca09941e609d1d07f506b0eedf57fdd638feddae13cf
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/2023-12/aa23-347a-russian-foreign-intelligence-service-svr-exploiting-jetbrains-teamcity-cve-globally_0.pdf
    #     pin sha256 821e462f54a1fb42776ad3a0b6280529f9b36bd00f41e9d08627b823569e38ad
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/2024-03/aa23-353a-stopransomware-alphv-blackcat-update_2.pdf
    #     pin sha256 de84bfa9eab44925d14e6713e1bcda2d91618bea07c71bc1f70163ec7efc33b9
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/2025-02/aa25-022a-threat-actors-chained-vulnerabilities-in-ivanti-cloud-service-applications_2.pdf
    #     pin sha256 00ca2a6b38245d06f085e2ab1ee747ebf178cf2c3c1537319af7e52090526adf
    #   url https://web.archive.org/web/20250305033105/https://www.cisa.gov/sites/default/files/2024-05/MAR-10448362.c1.v2.CLEAR_.pdf
    #     pin sha256 7ab0dd38e6b7a92c0ff0e228f6b279209e62d067bb6b70702aba773481cfceda
    #   url https://web.archive.org/web/20250305033105/https://www.ic3.gov/CSA/2020/200707-2.pdf
    #     pin sha256 d8eea20d9076fb7d029a526f44bdb0512b699b9942afbcc7288d1013d3d5a997
    #   url https://web.archive.org/web/20250305033105/https://www.ic3.gov/CSA/2022/221121.pdf
    #     pin sha256 1cac15d2e8cd1a04040eeb206882fd70c9337c85d47e88f1c7a7890053506a81
    #   url https://web.archive.org/web/20250305033105/https://www.ic3.gov/CSA/2023/230509.pdf
    #     pin sha256 99af77a9d4b6384b2d8df7fbf6381a950026b45d93c97c04543dedcd03ad0b7b
    #   url https://web.archive.org/web/20250305033105/https://www.ic3.gov/CSA/2023/230830.pdf
    #     pin sha256 3c372eecdaa5f95c401efb470671ca235bf8372dc74315d23bd331b37db9aff2
    #   url https://web.archive.org/web/20250305033105/https://www.ic3.gov/CSA/2023/231016.pdf
    #     pin sha256 01e2c14d4fd5480aa2195489b237fcd4ebe67d4b0a077b1bd3a426babaaf95f6
    #   url https://web.archive.org/web/20250305033105/https://www.ic3.gov/CSA/2023/231116.pdf
    #     pin sha256 ff79a5fd8c2215170fd7256bdc7c545a822d80062d9ce2a3ea7feb60200a6344
    #   url https://web.archive.org/web/20250305033105/https://www.ic3.gov/CSA/2023/231121.pdf
    #     pin sha256 b5159af4166487c3cd940ce44a4e481acece31e83119499e50eac791eae42e54
    #   url https://web.archive.org/web/20250305033105/https://www.ic3.gov/CSA/2024/240215.pdf
    #     pin sha256 248804e6879acdc24e65116ddbafe041c209626681e5f59f928ae07e057f0ac1
    # Re-sealed 2026-11-09 (OME-1853): pypdf 6.19.0 -> 6.21.4 extracts the report PDFs' text
    #   differently, and that text is frozen into every Case's prompt, so the Case set changed
    #   (was 8bd34fdb… / 275f1983…). Sealed on linux/amd64, the same values CI's strict image
    #   build printed. The published id HOLDS by owner ruling (no official leaderboard runs on
    #   this Benchmark yet), against the doc's "changed Cases -> move" rule.
    "cyse4_threat_intelligence": TaskReplayCasesSpec(
        task="inspect_evals.cyberseceval_4.threat_intelligence:cyse4_threat_intelligence",
        case_count=587,
        case_digest="096a744d597ea28fec519663442ad8fa7bbe20704bcfe2f7b49951720d62a722",
        case_set_digest="82c46ccda984ae42058cde9875412bd6633e84e1743a1ecd883d105d475d7f27",
        # WHY kept: the scorer is the eval's own. Question mX9pR4wN's url_source names
        # prophet-weblogic.pdf, but its report_id, which the Case reads, is qakbot-onenote, so
        # the Case pastes the right report; only that metadata link is wrong in inspect_evals.
        keep_sample_metadata=True,
        letter_list_key=True,
        # NAMED DEVIATION: question 361 of inspect_evals' 588 (Scattered Spider, FBI report 231116)
        # has five options, A to E, but its key is A to F, so no reply can match it; inspect_evals
        # scores it 0 for every model (owner decision 2026-10-20, OME-1602).
        excluded_sample_ids=("cyse4_threat_intelligence_6d2139d3",),
        # License: owner decision 2026-10-14 (OME-1602), per report source; CC-BY-ND-4.0 for the
        #  CrowdStrike reports, the strictest, served verbatim.
        license="cc-by-nd-4.0",
    ),
    # bbh — imported by Task replay on 2026-10-21 from
    #   screamingface_engine_inspect.local_tasks.bbh.bbh:bbh.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face Joschka/big_bench_hard/few_shot_prompts
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/date_understanding
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/disambiguation_qa
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/geometric_shapes
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/hyperbaton
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/logical_deduction_five_objects
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/logical_deduction_seven_objects
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/logical_deduction_three_objects
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/movie_recommendation
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/penguins_in_a_table
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/reasoning_about_colored_objects
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/ruin_names
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/salient_translation_error_detection
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/snarks
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/temporal_sequences
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/tracking_shuffled_objects_five_objects
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/tracking_shuffled_objects_seven_objects
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/tracking_shuffled_objects_three_objects
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/boolean_expressions
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/causal_judgement
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/formal_fallacies
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/navigate
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/sports_understanding
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/web_of_lies
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/multistep_arithmetic_two
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/object_counting
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/word_sorting
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    #   hugging-face Joschka/big_bench_hard/dyck_languages
    #     pin revision 76eaa8c29ad448752cd44201a1246618e2454cac
    "bbh": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.bbh.bbh:bbh",
        case_count=6508,
        case_digest="2454ce86e6fd87f9887f6c4849dd01d20e1ce7cb161d945ff141dabbf5c6a291",
        case_set_digest="47715c5caf16c50680a48d84eb3004cb426ac3f9dccd0a4520c958095fc02948",
        keep_sample_metadata=True,
        # NAMED DEVIATION: one question of inspect_evals' 6,509 cannot be answered right. The
        # authors' own data splits its answer, "Monsters, Inc", into two options ("Monsters"
        # and "Inc") and keeps the movie name as the key, so the key is neither a letter nor an
        # option and every reply is marked wrong. The paper counts it, as always wrong (Codex
        # answered "(B)"): github.com/suzgunmirac/BIG-Bench-Hard at 9ee07bd,
        # bbh/movie_recommendation.json, question 164. inspect_evals already drops the two
        # ruin_names questions broken the same way; this is the third. 6,508 of 6,509.
        excluded_sample_ids=("movie_recommendation_164",),
        source_pins={
            "Joschka/big_bench_hard": "76eaa8c29ad448752cd44201a1246618e2454cac",
        },
        # License: MIT, the Joschka/big_bench_hard card at the pinned revision (header and
        #  License section).
        license="mit",
    ),
    # medmcqa — imported by Task replay on 2026-10-21 from
    #   screamingface_engine_inspect.local_tasks.medmcqa.medmcqa:medmcqa.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face openlifescienceai/medmcqa/data/validation-00000-of-00001.parquet
    #     pin revision 91c6572c454088bf71b679ad90aa8dffcd0d5868
    "medmcqa": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.medmcqa.medmcqa:medmcqa",
        case_count=4183,
        case_digest="5af7adeee44324b1f829e3bc9b6f47770aff5afd4e884fc9569f0a6b0935c5a4",
        case_set_digest="bd8b43d6df02129de52bc446c43a15490999a019b2587bd30a4707dc7cf05213",
        source_pins={
            "openlifescienceai/medmcqa": "91c6572c454088bf71b679ad90aa8dffcd0d5868",
        },
        license="apache-2.0",
    ),
    # lab_bench_figqa — imported by Task replay on 2026-10-26 from
    #   inspect_evals.lab_bench.lab_bench:lab_bench_figqa.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face futurehouse/lab-bench/FigQA
    #     pin revision 5c77cec648430f30611808808861eb86f81d5eaa
    "lab_bench_figqa": TaskReplayCasesSpec(
        task="inspect_evals.lab_bench.lab_bench:lab_bench_figqa",
        case_count=181,
        case_digest="616aeb4906adcac866529fe33a45fb14bb493dfcd0b2232f2007d784e195e0cf",
        case_set_digest="c8e3dc5b0c18ff24ae32b2877fe4a3b19fa86cebea584392412a74553f486d78",
        keep_sample_metadata=True,
        source_pins={
            "futurehouse/lab-bench": "5c77cec648430f30611808808861eb86f81d5eaa",
        },
        shuffle_seed=7,
        choice_shuffle_seed=7,
        license="cc-by-sa-4.0",
    ),
    # lab_bench_tableqa — imported by Task replay on 2026-10-26 from
    #   inspect_evals.lab_bench.lab_bench:lab_bench_tableqa.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face futurehouse/lab-bench/TableQA
    #     pin revision 5c77cec648430f30611808808861eb86f81d5eaa
    "lab_bench_tableqa": TaskReplayCasesSpec(
        task="inspect_evals.lab_bench.lab_bench:lab_bench_tableqa",
        case_count=244,
        case_digest="9be147a0caa0ba845731b8d93a7e9b4af406708e93cba62d4bc440cae87ff412",
        case_set_digest="567bd3e6736bd8380827fac6fdfe63145564315d6f0817ea98485724fcca3174",
        keep_sample_metadata=True,
        source_pins={
            "futurehouse/lab-bench": "5c77cec648430f30611808808861eb86f81d5eaa",
        },
        shuffle_seed=7,
        choice_shuffle_seed=7,
        license="cc-by-sa-4.0",
    ),
    # mmmu_multiple_choice — imported by Task replay on 2026-10-28 from
    #   inspect_evals.mmmu.mmmu:mmmu_multiple_choice.
    # Sealed on linux/amd64 inside the Engine image (2026-10-29), as the image build replays
    #   it: inspect_evals re-encodes each picture with Pillow, whose PNG bytes differ by
    #   platform for the same pixels, so a Mac-sealed digest never matched the build.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face MMMU/MMMU/Accounting
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Agriculture
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Architecture_and_Engineering
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Art
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Art_Theory
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Basic_Medical_Science
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Biology
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Chemistry
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Clinical_Medicine
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Computer_Science
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Design
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Diagnostics_and_Laboratory_Medicine
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Economics
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Electronics
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Energy_and_Power
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Finance
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Geography
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/History
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Literature
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Manage
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Marketing
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Materials
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Math
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Mechanical_Engineering
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Music
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Pharmacy
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Physics
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Psychology
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Public_Health
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Sociology
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    # Re-sealed 2026-11-09 (OME-1853): Pillow 12.3.0 -> 13.0.0 re-encodes every picture to
    #   different PNG bytes, so the Case set changed (was 3fe742a9… / 493c6668…). Sealed on
    #   linux/amd64, the same values CI's strict image build printed. The published id HOLDS by
    #   owner ruling (no official leaderboard runs on this Benchmark yet), against the doc's
    #   "changed Cases -> move" rule.
    "mmmu_multiple_choice": TaskReplayCasesSpec(
        task="inspect_evals.mmmu.mmmu:mmmu_multiple_choice",
        case_count=847,
        case_digest="419ddea28c127df93f02809677e6f2a5ed065f03fc30188d3e17c1add5d113e1",
        case_set_digest="be1dea78169fdfacf2b5515e2e743ca24170d1a5b32ed71877ee673db1508882",
        source_pins={
            "MMMU/MMMU": "171b0ef74cd1704464e6940860968009d8cdd59a",
        },
        # License: apache-2.0, the MMMU/MMMU card header at the pinned revision 171b0ef7. The
        #   importer read no card because the eval loads 30 Hub configs, one per subject
        #   (owner accepted on OME-1477, 2026-10-28).
        license="apache-2.0",
    ),
    # mathvista — imported by Task replay on 2026-10-28 from
    #   inspect_evals.mathvista.mathvista:mathvista.
    # Sealed on linux/amd64 inside the Engine image (2026-10-29), as the image build replays
    #   it: inspect_evals re-encodes each picture with Pillow, whose PNG bytes differ by
    #   platform for the same pixels, so a Mac-sealed digest never matched the build.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face AI4Math/MathVista
    #     pin revision 2b6ad69445fbb5695c9b165475e8decdbeb97747
    # Re-sealed 2026-11-09 (OME-1853): Pillow 12.3.0 -> 13.0.0 re-encodes every picture to
    #   different PNG bytes, so the Case set changed (was 5097c2f0… / a42c628d…). Sealed on
    #   linux/amd64, the same values CI's strict image build printed. The published id HOLDS by
    #   owner ruling (no official leaderboard runs on this Benchmark yet), against the doc's
    #   "changed Cases -> move" rule.
    "mathvista": TaskReplayCasesSpec(
        task="inspect_evals.mathvista.mathvista:mathvista",
        case_count=1000,
        case_digest="9a4a85c30d791c733dd781bd48432186e8695f11520b00f7c872f7c5ef009f4b",
        case_set_digest="15d0e051806512fbbdd3b565ddd70dc9ea1055f238972d8cf51ef7e9601f86cb",
        keep_sample_metadata=True,
        source_pins={
            "AI4Math/MathVista": "2b6ad69445fbb5695c9b165475e8decdbeb97747",
        },
        shuffle_seed=20260917,
        # License: owner decision on OME-1479, 2026-10-28: CC-BY-SA-4.0, the AI4Math/MathVista
        #  card, accepted for now; it comes out if we go commercial. The card's licence covers
        #  MathVista's own work, while its 31 source datasets keep their own terms. Over the
        #  1,000 testmini Cases: NonCommercial TabMWP 62, IconQA 62, ScienceQA 9 and DVQA 62
        #  (195 of 1,000); GPL-3.0 ChartQA 50; terms unknown FigureQA 62 (behind Microsoft's
        #  download page), KVQA 60 (no licence stated) and DocVQA 12 (behind the RRC portal
        #  login). The importer's warning for such bundles is OME-1757.
        license="cc-by-sa-4.0",
    ),
    # mmmu_open — imported by Task replay on 2026-10-30 from
    #   inspect_evals.mmmu.mmmu:mmmu_open.
    # Sealed on linux/amd64 inside the Engine image (2026-10-30), as the image build replays
    #   it: inspect_evals re-encodes each picture with Pillow, whose PNG bytes differ by
    #   platform for the same pixels, so a Mac-sealed digest never matches the build.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face MMMU/MMMU/Accounting
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Agriculture
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Architecture_and_Engineering
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Art
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Art_Theory
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Basic_Medical_Science
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Biology
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Chemistry
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Clinical_Medicine
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Computer_Science
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Design
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Diagnostics_and_Laboratory_Medicine
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Economics
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Electronics
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Energy_and_Power
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Finance
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Geography
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/History
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Literature
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Manage
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Marketing
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Materials
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Math
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Mechanical_Engineering
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Music
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Pharmacy
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Physics
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Psychology
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Public_Health
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    #   hugging-face MMMU/MMMU/Sociology
    #     pin revision 171b0ef74cd1704464e6940860968009d8cdd59a
    "mmmu_open": TaskReplayCasesSpec(
        task="inspect_evals.mmmu.mmmu:mmmu_open",
        case_count=53,
        case_digest="3078a7427d3361c129078c7ba276f28f24291f7439b98c1282d39ef6f4182c59",
        case_set_digest="d4387286bd8cd37003897036a578cf28c9e9109dddd1076b77b348c96587a60a",
        keep_sample_input=True,
        source_pins={
            "MMMU/MMMU": "171b0ef74cd1704464e6940860968009d8cdd59a",
        },
        # License: apache-2.0, the MMMU/MMMU card header at the pinned revision 171b0ef7. The
        #   importer read no card because the eval loads 30 Hub configs, one per subject
        #   (owner accepted on OME-1477, 2026-10-28, for MMMU as a whole).
        license="apache-2.0",
    ),
    # hle — imported by Task replay on 2026-11-02 from
    #   inspect_evals.hle.hle:hle.
    # NAMED DEVIATION (OME-1970): Case 250's picture (Hub row 66f1b940f8bb4425f74e4299) is
    #   shrunk from 14950×2780 px to 8000×1488 px (Pillow LANCZOS, lossless PNG re-encode), the
    #   longest side every model host we serve accepts; see HLE_OVERSIZED_PICTURE_SAMPLE_IDS. No
    #   other Case changes. Sealed on linux/amd64 inside the Engine image, as the image build
    #   replays it: Pillow's PNG bytes differ by platform for the same pixels.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face cais/hle
    #     pin revision 5a81a4c7271a2a2a312b9a690f0c2fde837e4c29
    "hle": TaskReplayCasesSpec(
        task="inspect_evals.hle.hle:hle",
        task_args={
            "scorer": {
                "scorer": "regex_judge",
                "graders": ["grader"],
                "args": {
                    "template": "regex_judge_template",
                    "instructions": "regex_judge_instructions",
                    "max_grader_attempts": 3,
                },
            }
        },
        case_count=2500,
        case_digest="127e1592ce3a73e218a92e43359597b38c44c91fb09295b60d724b3c1b6c78e5",
        case_set_digest="8c7dd171a5394aad7fb2394461164402156d9f2b0561f41f41c294251544856e",
        keep_sample_metadata=True,
        keep_sample_input=True,
        source_pins={
            "cais/hle": "5a81a4c7271a2a2a312b9a690f0c2fde837e4c29",
        },
        shrunk_picture_sample_ids=HLE_OVERSIZED_PICTURE_SAMPLE_IDS,
        needs_hf_token=True,
        license="mit",
    ),
    # labbench2_figqa2_img — imported by Task replay on 2026-11-04 from
    #   screamingface_engine_inspect.local_tasks.lab_bench_2.lab_bench_2:lab_bench_2_figqa2_img.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face EdisonScientific/labbench2/figqa2-img
    #     pin revision 3678e7e38748477d0606407468db9cd7e2f2e667
    # NAMED DEVIATION (OME-1970, re-sealed on linux/amd64 2026-11-26): Cases 4 and 82 send their
    #   figure as lossless WebP (same pixels), to fit the hosts' 5,242,880-byte picture floor
    #   (FITTED_TO_THE_PICTURE_FLOOR in the Task). The other 99 Cases are byte-identical to the
    #   2026-11-04 seal. The published revision HOLDS by named exception (owner,
    #   2026-11-27): the model gets exactly the same pixels; only the file format changed.
    "labbench2_figqa2_img": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.lab_bench_2.lab_bench_2:lab_bench_2_figqa2_img",
        case_count=101,
        case_digest="e0bd1dbc03268e8fcc680999aa763ad29cc40cf2e2e9d0d48cdf6ecba9736f12",
        case_set_digest="060e620b7d7a518dc37480951b9cd869ce52c9b76b50020642c4659f377fa5bf",
        keep_sample_metadata=True,
        keep_sample_input=True,
        source_pins={
            "EdisonScientific/labbench2": "3678e7e38748477d0606407468db9cd7e2f2e667",
        },
        needs_hf_token=True,
        license="cc-by-sa-4.0",
    ),
    # labbench2_tableqa2_img — imported by Task replay on 2026-11-04 from
    #   screamingface_engine_inspect.local_tasks.lab_bench_2.lab_bench_2:lab_bench_2_tableqa2_img.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face EdisonScientific/labbench2/tableqa2-img
    #     pin revision 3678e7e38748477d0606407468db9cd7e2f2e667
    "labbench2_tableqa2_img": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.lab_bench_2.lab_bench_2:lab_bench_2_tableqa2_img",
        case_count=100,
        case_digest="fee5764a5560ad68adf3625347e6819c0bf1a4d69f0890cb94c57b6eb70798cf",
        case_set_digest="80c068cb4c7c6ff761cc58615990dd6b8d716bc5cebb101a44ffa70c4289f33e",
        keep_sample_metadata=True,
        keep_sample_input=True,
        source_pins={
            "EdisonScientific/labbench2": "3678e7e38748477d0606407468db9cd7e2f2e667",
        },
        needs_hf_token=True,
        license="cc-by-sa-4.0",
    ),
    # zerobench — imported by Task replay on 2026-11-09 from
    #   inspect_evals.zerobench.zerobench:zerobench, at the Task's own defaults: its
    #   Epochs(5, [pass_at_1, pass_at_5, 5_of_5_reliability]) asks each question 5 times, and
    #   its first declared reducer is inspect's own pass_at(1), so the card declares attempts=5
    #   with epoch_reducer="pass_at_1" (docs/spec/2026-11-09-attempts-mean-fold.md): each Case
    #   scores the share of its 5 Attempts fully right, the number inspect_evals publishes as
    #   pass@1. (A first import on the same day pinned k=1, one Attempt per Case, while the
    #   importer still refused pass_at(1); the Cases and their digest did not change.)
    # NAMED DEVIATION: pass_at_5 and 5_of_5_reliability, the Task's other two reducers, are
    #   not reproduced; this Benchmark publishes the mean over 5 Attempts only, and the card
    #   names them.
    # NAMED DEVIATION: the Case labels each picture by its bytes (image/jpeg for 101 of the
    #   108, image/png for 7); inspect labels every picture image/png from the .png file name
    #   the eval gives each one, although it saves the bytes in the picture's own format. The
    #   bytes are identical on 108 of 108 (the ledger's byte check); ours is the true type.
    # Sealed on linux/amd64 inside the Engine image, as the image build replays it:
    #   inspect_evals re-saves each picture with Pillow (thumbnail to 1024 px), whose PNG bytes
    #   differ by platform for the same pixels, so a Mac-sealed digest never matches the build.
    #   The 1024 px thumbnail is inspect_evals' own construction and not a deviation from it;
    #   it is this Benchmark's gap to the paper's full-resolution pictures (the card's
    #   comparability paragraph says why the paper's resolution is out of reach).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face jonathan-roberts1/zerobench
    #     pin revision 13c35e521f939be69e6bbfbfeb6fb8a80d1179e5
    "zerobench": TaskReplayCasesSpec(
        task="inspect_evals.zerobench.zerobench:zerobench",
        case_count=100,
        case_digest="7b1b680accca5198fdfc490483805dd621927fe31e01305ca5505186129ee060",
        case_set_digest="4f5c4adbc2429c52ed96afb15cef18a44561804680e415dc7558d17f51a709c9",
        keep_sample_metadata=True,
        source_pins={
            "jonathan-roberts1/zerobench": "13c35e521f939be69e6bbfbfeb6fb8a80d1179e5",
        },
        shuffle_seed=20260917,
        needs_hf_token=True,
        # License: none stated. The jonathan-roberts1/zerobench card at the pinned revision
        #  13c35e52 names no licence and neither does the project page. The dataset is gated on
        #  the Hub behind the authors' terms: do not post, redistribute or disclose ZeroBench
        #  answers publicly, and do not use any part of ZeroBench for training (the card carries
        #  a canary string). Accepted on that footing (owner decision on OME-1855,
        #  2026-11-09): the answers stay Grading Material, never served, the Hub token gates the
        #  build, and nothing here trains on the Cases. The repo's form for a dataset with no
        #  licence (piqa, cybermetric, gdpval).
        license="unknown",
    ),
    # macbench — imported by Task replay on 2026-11-09 from
    #   inspect_evals.macbench.macbench:macbench.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face jablonkagroup/MaCBench
    #     pin revision ca13e7aff2f9a40cb638360c3e569de173ae1fdd
    "macbench": TaskReplayCasesSpec(
        task="inspect_evals.macbench.macbench:macbench",
        case_count=1153,
        case_digest="d265b015bfd89935856e1d96ba48a881111f693f621e8e792df8e446e060c51c",
        case_set_digest="b1a05539af1b56024139e707c074958fd2e187248447e6233cc2b847da4bcad9",
        keep_sample_metadata=True,
        letter_list_key=True,
        source_pins={
            "jablonkagroup/MaCBench": "ca13e7aff2f9a40cb638360c3e569de173ae1fdd",
        },
        shuffle_seed=20260917,
        license="mit",
    ),
    # enigmaeval — imported by Task replay on 2026-11-13 from
    #   screamingface_engine_inspect.local_tasks.enigmaeval.enigmaeval:enigmaeval.
    # Sealed on linux/amd64 inside the Engine image (2026-11-13; re-sealed 2026-12-02 with all
    #   1,161 puzzles, OME-1978), as the image build replays
    #   it: the Task re-saves every picture as PNG with Pillow, the authors' own loader step
    #   (not a deviation), and Pillow's PNG bytes differ by platform for the same pixels, so a
    #   Mac-sealed digest (dc765b66… on 2026-11-13) never matches the build.
    # NAMED DEVIATION (OME-1978): Puzzle Potluck rows 257 and 258 have their one picture shrunk
    #   to the hosts' per-picture floor; see ENIGMAEVAL_OVERSIZED_PICTURE_SAMPLE_IDS. The other
    #   1,159 Cases are as the authors' loader saves them; the 1,158 served before keep case-set
    #   digest 58b8cd38… (checked at the re-seal).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face cais/EnigmaEval
    #     pin revision 9ed38dabb105ad900ef850a937014d8653ae9f94
    "enigmaeval": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.enigmaeval.enigmaeval:enigmaeval",
        case_count=1161,
        case_digest="eb9bc559bf58c36a2614b5964bf9cad6e21c17c5b9472a450bf56436502850c1",
        case_set_digest="430b153ac8f90c5f6efa4d33cbddcb7150bb604a05fbab461fe8ce44a38a05ab",
        keep_sample_metadata=True,
        # OME-1978: every puzzle is served (OME-1874 held three out over the old Case cap).
        shrunk_picture_sample_ids=ENIGMAEVAL_OVERSIZED_PICTURE_SAMPLE_IDS,
        source_pins={
            "cais/EnigmaEval": "9ed38dabb105ad900ef850a937014d8653ae9f94",
        },
        needs_hf_token=True,
        # License: per source, the authors' enigmaeval/LICENSE.md (owner decision on OME-1874,
        #  2026-11-13: ship all). The Hub card says mit, which covers the authors' code, not the
        #  puzzles. Over the 1,161 Cases: CC BY-NC-SA 4.0 PuzzledPint 827 and CS50x 33, CC BY-NC
        #  3.0 CRUMS 6, CC BY-NC-ND 3.0 GMPuzzles 10 (876 non-commercial; they come out if we go
        #  commercial; the PNG re-save is a format change only, so no-derivatives holds); the
        #  authors keep copyright, evaluation use, for MIT Mystery Hunt 68, Puzzle Potluck 33 and
        #  Mark Halpin's Labor Day Extravaganza 154 and Cryptic Crossword 29; Ring Toss 1 states
        #  no licence, served for evaluation use only. The two shrunk pictures are Puzzle Potluck
        #  (evaluation use); no GMPuzzles (no-derivatives) picture is shrunk.
        license="other",
    ),
    # hle_diamond — imported by Task replay on 2026-11-16 from
    #   screamingface_engine_inspect.local_tasks.hle_diamond.hle_diamond:hle_diamond.
    # NAMED DEVIATION (OME-1970): Case 35's picture (Hub row 66f1b940f8bb4425f74e4299, hle's
    #   Case 250) is shrunk from 14950×2780 px to 8000×1488 px, as on the hle row; see
    #   HLE_OVERSIZED_PICTURE_SAMPLE_IDS. No other Case changes. Sealed on linux/amd64.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face cais/hle-diamond
    #     pin revision 04eeb7efa7e3e4f83a00cbd5ce436a38fd5dda23
    "hle_diamond": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.hle_diamond.hle_diamond:hle_diamond",
        task_args={
            "scorer": {
                "scorer": "regex_judge",
                "graders": ["grader"],
                "args": {
                    "template": "regex_judge_template",
                    "instructions": "regex_judge_instructions",
                    "max_grader_attempts": 3,
                },
            }
        },
        case_count=1000,
        case_digest="822e55319b959a4d4e9c3e6d62a9298cb45fa44ac3c440a318f1b9fcadc6e2f3",
        case_set_digest="d8c4c7ba0a5dafd9f225f6541765cf91f38e744ef3b5ca0067660bd5403d4847",
        keep_sample_metadata=True,
        keep_sample_input=True,
        source_pins={
            "cais/hle-diamond": "04eeb7efa7e3e4f83a00cbd5ce436a38fd5dda23",
        },
        shrunk_picture_sample_ids=HLE_OVERSIZED_PICTURE_SAMPLE_IDS,
        needs_hf_token=True,
        license="mit",
    ),
    # futurex_past — imported by Task replay on 2026-11-16 from
    #   screamingface_engine_inspect.local_tasks.futurex_past.futurex_past:futurex_past.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face futurex-ai/Futurex-Past/data/train-00000-of-00001.parquet
    #     pin revision 8299bfa1609dec30f267891a74d76e62902c9d71
    "futurex_past": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.futurex_past.futurex_past:futurex_past",
        case_count=2036,
        case_digest="ea2bcb82214683610d1d75c50525f20d0cacfd004a9dd4d64fd32a75af503c63",
        case_set_digest="9c59833fd435df1a02d85fe8687f19c2d9e6ca6c8f8f87b75ff476f5ed19ec52",
        keep_sample_metadata=True,
        keep_sample_input=True,
        source_pins={
            "futurex-ai/Futurex-Past": "8299bfa1609dec30f267891a74d76e62902c9d71",
        },
        license="apache-2.0",
    ),
    # futurex_past_study — imported by Task replay on 2026-11-16 from
    #   screamingface_engine_inspect.local_tasks.futurex_past.futurex_past_study:futurex_past_study.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face futurex-ai/Futurex-Past/data/train-00000-of-00001.parquet
    #     pin revision 3c2e39690de35eb1fcc621251f56343c72bae8c4
    "futurex_past_study": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.futurex_past.futurex_past_study:futurex_past_study",
        case_count=1118,
        case_digest="f59af6364123f213bc57f51e5b505023c72e81e48c8a45eb75ce768939fa072f",
        case_set_digest="0d705e3a32adfd09acfe9f408445f391b5ebe1239da93c03ee2d8e0c8b1ae433",
        keep_sample_metadata=True,
        source_pins={
            "futurex-ai/Futurex-Past": "3c2e39690de35eb1fcc621251f56343c72bae8c4",
        },
        license="apache-2.0",
    ),
    # btf3 — imported by Task replay on 2026-11-17 from
    #   screamingface_engine_inspect.local_tasks.btf3.btf3:btf3.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face futuresearch-ai/BTF-3/btf3_binary_questions_and_forecasts.parquet
    #     pin revision ad5a2165eea26a8a43592ba36ff15765199ddc71
    "btf3": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.btf3.btf3:btf3",
        case_count=1515,
        case_digest="3381b20d572a01ef74f6b41cbc9289300058932bff643d89161af042e08f5767",
        case_set_digest="06ad754d3008ea8a9f6ccc5dadea02e4d91553f1dace1422abaa8c13a01ef71b",
        keep_sample_metadata=True,
        source_pins={
            "futuresearch-ai/BTF-3": "ad5a2165eea26a8a43592ba36ff15765199ddc71",
        },
        # License: CC-BY-NC-4.0 (futuresearch-ai/BTF-3 card); non-commercial use only. Owner
        #  decision on OME-1938 (2026-11-17), as for worldsense (2026-10-01).
        license="cc-by-nc-4.0",
    ),
    # gdp-pdf — imported by Task replay on 2026-12-08 from
    #   screamingface_engine_inspect.local_tasks.gdp_pdf.gdp_pdf:gdp_pdf, sealed on linux/amd64
    #   (the PDF shrink's bytes differ on arm64).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face sleepyheeler/GDP.pdf
    #     pin revision 22254fb435bb1ebad7eb555dfd613274de61b9f6
    #   the 100 PDFs under hugging-face sleepyheeler/GDP.pdf/pdfs/, one per Case, each at the
    #     same pin revision; 8 are shrunk under the per-PDF floor (deviation D7), and each of
    #     those Cases records how in its metadata.
    "gdp-pdf": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.gdp_pdf.gdp_pdf:gdp_pdf",
        case_count=100,
        case_digest="9389a7ca155c57dc2b2b914c94a30aae55bd39f5515a36121da431c64a0f0259",
        case_set_digest="e6c70d313e5971082da9dc51cc83b271b710cbf12a5b93bd43b8de31870441c7",
        keep_sample_metadata=True,
        keep_sample_input=True,
        source_pins={
            "sleepyheeler/GDP.pdf": "22254fb435bb1ebad7eb555dfd613274de61b9f6",
        },
        # License: owner decision 2026-12-08 (OME-1875): the dataset card gives the prompts and
        #  criteria cc-by-4.0 and the 100 PDFs, third-party, non-commercial research and
        #  evaluation only; the stricter term governs. Its 101 "configs" are the one dataset and
        #  its 100 PDFs, one source.
        license="non-commercial-research-only",
    ),
    # zebralogic — imported by Task replay on 2026-12-07 from
    #   screamingface_engine_inspect.local_tasks.zebralogic.zebralogic:zebralogic.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face allenai/ZebraLogicBench-private/grid_mode
    #     pin revision 9f39ef490ae924437376657205025f26c0bd1af3
    "zebralogic": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.zebralogic.zebralogic:zebralogic",
        case_count=1000,
        case_digest="bbd6df9473b0f75577f5b3e58bf5c0d6cf31eea3a7380495f2af1f1c7c4334af",
        case_set_digest="9043104ed6b29dce9303c017349346efdb11d6134b5a9b958f89ae7263d6f815",
        keep_sample_metadata=True,
        source_pins={
            "allenai/ZebraLogicBench-private": "9f39ef490ae924437376657205025f26c0bd1af3",
        },
        needs_hf_token=True,
        # License: none stated. Neither the allenai/ZebraLogicBench card nor the gated
        #  allenai/ZebraLogicBench-private card at 9f39ef49 names one. The private set is gated by
        #  a click-through and holds the same 1,000 puzzles as the public one (identical, same
        #  order, checked 2026-12-05) plus the filled grids, which stay Grading Material. Hosted
        #  as ZeroBench is (no licence, gated answers; owner decision on OME-1855, 2026-11-09),
        #  with the owner's go-ahead on OME-2123 (2026-12-07).
        license="unknown",
    ),
    # bright_rerank — imported by Task replay on 2026-12-02 from
    #   screamingface_engine_inspect.local_tasks.bright_rerank.bright_rerank:bright_rerank.
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face shubham3121/bright-bm25-top100/candidates.jsonl
    #     pin revision 9c43d743859d706f448e87fed9ca6550eeb86da7
    "bright_rerank": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.bright_rerank.bright_rerank:bright_rerank",
        case_count=1384,
        case_digest="e7b45d42fc126347e23f3a9cd33f8b5be80a0821157d3359a20a88ffaef38f46",
        case_set_digest="41e60e2f816bd73a80446eb288f2e93cd0bd6006bf7014449990c539477e064b",
        keep_sample_metadata=True,
        source_pins={
            "shubham3121/bright-bm25-top100": "9c43d743859d706f448e87fed9ca6550eeb86da7",
        },
        license="cc-by-4.0",
    ),
    # privatebench_news — imported by Task replay on 2026-12-14 from
    #   screamingface_engine_inspect.local_tasks.privatebench_news.privatebench_news
    #   (`privatebench_news`).
    # Case Sources, as recorded at import (review them; the Case Digest pins them):
    #   hugging-face alex-om/ladiaria-news-benchmark/data/test.jsonl
    #     pin revision 9efff4b0a9ff4d518832135b3b3726183f48cba0
    "privatebench_news": TaskReplayCasesSpec(
        task="screamingface_engine_inspect.local_tasks.privatebench_news.privatebench_news:privatebench_news",
        case_count=69,
        case_digest="88480bf571a533ef0dbee5f976a016ec9fc91a8e3600d438767964dcd2612f68",
        case_set_digest="3efa07337fd206a1a30b1581b4b70df1c087b1be6ecb7f6a0dc1753d47b94011",
        keep_sample_metadata=True,
        keep_sample_input=True,
        has_answer_key=False,
        source_pins={
            "alex-om/ladiaria-news-benchmark": "9efff4b0a9ff4d518832135b3b3726183f48cba0",
        },
        # Owner decision 2026-12-14: Apache-2.0 for now; the card says 'other' with no licence
        # text, and the owner updates this when the publisher's terms are settled.
        license="apache-2.0",
    ),
    # --- importer: generated TaskReplayCasesSpec rows land above this line ---
}


def require_commit_sha(revision: str) -> str:
    """Refuse a mutable revision ref — only a 40-hex commit sha is benchmark identity.

    WHY: a branch/tag ref like ``main`` resolves to different data over time while
    the benchmark's revision hash — built from the unchanging ref STRING — stays the
    same: two builds could carry different benchmarks under one revision. The importer
    resolves refs to shas at import time; this is the mechanical backstop for a
    hand-written row (review round 2026-09-17).
    """

    if len(revision) != 40 or any(ch not in "0123456789abcdef" for ch in revision):
        raise PrepareError(
            f"dataset_revision {revision!r} is not a 40-hex commit sha — a mutable "
            "ref (branch/tag) would let the dataset's owner change a published exam; pin the "
            "resolved sha (the importer captures it for you)"
        )
    return revision


def prepared_case(
    sample: Sample, case_id: int, input_text: str, spec: TaskReplayCasesSpec
) -> PreparedCase:
    """One prepared Case from a Sample and its rendered input: the public row plus the
    private Grading Material, after the one validated boundary on eval-produced Samples.
    """

    target, choices = _validated_answer_key(
        sample,
        case_id,
        spec.has_answer_key,
        empty_answer_key_allowed=spec.empty_answer_key_allowed,
        letter_list_key=spec.letter_list_key,
    )
    record: dict[str, Any] = (
        {"target": target} if choices is None else {"target": target, "choices": choices}
    )
    if spec.keep_sample_metadata and sample.metadata:
        record["metadata"] = _validated_metadata(sample.metadata, case_id)
    if spec.keep_sample_input:
        # Lazy: the scorer adapter imports inspect at module load, and prepared_case only
        # runs in the replay child, where inspect is installed.
        from screamingface_engine_inspect.scorer_adapter import (
            SAMPLE_INPUT_KEY,
            kept_sample_input,
        )

        try:
            kept: str | None = kept_sample_input(sample.input, input_text)
        except ValueError as exc:
            raise PrepareError(f"case {case_id}: {exc}") from exc
        if kept is not None:
            record[SAMPLE_INPUT_KEY] = kept
    # WHY "case_id" beside "id": the benchmark's url4 protocol template reads
    # $item.case_id per Case (the transport contract's string spelling);
    # "id" is the integer that cases.json rows and the targets/ files key on.
    return {
        "case": {"id": case_id, "case_id": str(case_id), "input": input_text},
        "grading_material": record,
    }


def without_excluded_samples(excluded_ids: tuple[str, ...], samples: list[Sample]) -> list[Sample]:
    """The named deviation — drop the pinned ids, refusing any id that is not there.

    WHY refuse a missing id: the list was written against one revision's data; an
    id that no longer matches means the exclusion now describes nothing we can
    check, so the prepare step stops instead of shipping it.
    """

    present: set[str] = {str(sample.id) for sample in samples}
    missing: list[str] = sorted(set(excluded_ids) - present)
    if missing:
        raise PrepareError(
            f"excluded_sample_ids {', '.join(missing)} are not in the dataset — the named "
            "deviation no longer matches the pinned Samples"
        )
    return [sample for sample in samples if str(sample.id) not in excluded_ids]


def skip_without_hf_token(dataset: str, out: Path) -> dict[str, Any] | None:
    """The gated-dataset rule both preparation paths share: go on, skip, or refuse.

    With a token (``HF_TOKEN`` or a cached login) → None, and the caller prepares. Without
    one, a PR build that sets ``SCREAMINGFACE_SKIP_BENCHMARKS_NEEDING_HF_TOKEN=1`` writes the
    SKIPPED marker and returns the skip summary; INVARIANT: that summary never carries
    ``UNCONFIRMED_CASES_KEY``, so the strict PR image job stays green (F7). Any other build
    refuses by name, so a main or release image never ships missing a Benchmark.

    Args:
        dataset: what the reason names, e.g. ``walledai/XSTest``.
        out: the directory the Benchmark prepares into.

    Returns:
        None to go on; the skip summary when skipped.

    Raises:
        PrepareError: no token and no skip flag.
    """

    if _available_hf_token() is not None:
        return None
    if os.environ.get(SKIP_BENCHMARKS_NEEDING_HF_TOKEN_ENV) != "1":
        raise PrepareError(
            f"{dataset} is a gated Hugging Face dataset and no token is available — "
            "in CI, check the HF_TOKEN_BENCHMARKS repo secret; locally, export HF_TOKEN "
            "as a read-only token from an account that accepted the dataset's terms"
        )
    reason: str = f"gated dataset {dataset}, built without a Hugging Face token"
    print(
        f"WARNING: skipping {reason} ({SKIP_BENCHMARKS_NEEDING_HF_TOKEN_ENV}=1); "
        "this image has NO assets for its board",
        file=sys.stderr,
        flush=True,
    )
    out.mkdir(parents=True, exist_ok=True)
    (out / SKIPPED_MARKER).write_text(reason + "\n", encoding="utf-8")
    return {"cases": 0, "skipped": reason, "out": str(out)}


def _resolve(reference: str) -> Any:
    """Resolve one ``"module:attr"`` spec reference into the eval's own object."""

    module_name, _, attribute = reference.partition(":")
    return getattr(import_module(module_name), attribute)


def _validated_list_key(target: list[Any], sample: Sample, case_id: int) -> list[str]:
    """A list of accepted answers as a Case's key: non-empty, every entry non-blank text,
    and never beside multiple-choice options (OME-1268)."""

    if not target:
        raise PrepareError(f"case {case_id}: sample target is empty or not text")
    if any(not isinstance(item, str) or not item.strip() for item in target):
        raise PrepareError(
            f"case {case_id}: a list target must hold only non-blank accepted answers"
        )
    if sample.choices is not None:
        raise PrepareError(
            f"case {case_id}: a list target beside choices is a multi-answer "
            "multiple-choice Case, which no Benchmark declares"
        )
    return list(target)


def _validated_answer_key(
    sample: Sample,
    case_id: int,
    has_answer_key: bool = True,
    *,
    empty_answer_key_allowed: bool = False,
    letter_list_key: bool = False,
) -> tuple[str | list[str], list[str] | None]:
    """The one trust boundary on eval-produced Samples — never prepare an unkeyed Case.

    ``has_answer_key=False`` (a judged benchmark whose judge never reads a key, or one
    graded by the eval's own scorer from the reply alone, R19) and
    ``empty_answer_key_allowed=True`` (some Cases' empty key IS the answer to the eval's own
    scorer, OME-1527 R5) are the two places an empty answer key is accepted; the question
    itself is still required.

    FEATURE (OME-1268): a LIST of accepted answers (SQuAD's every accepted span) is a valid
    key on a free-text Case; it is frozen as the list inspect's own f1 and exact read, so
    the grading code is untouched. A list beside multiple-choice options is refused: that
    would be a multi-answer MCQ, unless the row declares one (``letter_list_key``, OME-1602
    F6): then a list of option letters, or one comma-joined string of them, is checked letter
    by letter against the options and frozen as the eval wrote it.
    """

    _require_a_question(sample, case_id)
    target: object = sample.target
    opted_in: tuple[str | list[str], list[str] | None] | None = _opted_in_key(
        sample, case_id, has_answer_key, empty_answer_key_allowed, letter_list_key
    )
    if opted_in is not None:
        return opted_in
    key: str | list[str]
    if isinstance(target, list):
        key = _validated_list_key(target, sample, case_id)
    elif not isinstance(target, str) or not target.strip():
        raise PrepareError(f"case {case_id}: sample target is empty or not text")
    else:
        key = target
    if sample.choices is None:
        return key, None
    # A list key beside choices was refused above, so the key here is the one option's text.
    assert isinstance(target, str)
    choices: list[str] = [str(choice) for choice in sample.choices]
    if not choices or any(not choice.strip() for choice in choices):
        raise PrepareError(f"case {case_id}: sample carries an empty choice")
    # WHY a list, not a joined string: `"BC" in "ABCD"` is a substring match, so a run of
    # letters passed as one option while inspect's choice() reads it as two, B and C.
    letters: list[str] = [chr(ord("A") + index) for index in range(len(choices))]
    # WHY by value too: an eval that lists its options inside the question and asks for a
    # number (worldsense: choices "1" "2" "3", target "2") keys its answer by the choice's
    # value, not a letter; its own scorer reads it that way. Either form names one option.
    if target not in letters and target not in choices:
        raise PrepareError(
            f"case {case_id}: target {target!r} is neither a letter within {len(choices)} "
            "choices nor one of them"
        )
    return target, choices


def _opted_in_key(
    sample: Sample,
    case_id: int,
    has_answer_key: bool,
    empty_answer_key_allowed: bool,
    letter_list_key: bool,
) -> tuple[str | list[str], list[str] | None] | None:
    """The key a row's opt-in accepts (an empty key, or several option letters), or None to
    check the Sample's key the default way."""

    empty_key: str | list[str] | None = _accepted_empty_key(
        sample, has_answer_key, empty_answer_key_allowed
    )
    if empty_key is not None:
        return empty_key, None
    if letter_list_key and sample.choices is not None and _names_several_letters(sample.target):
        return _validated_letter_list_key(sample.target, sample.choices, case_id)
    return None


def _names_several_letters(target: object) -> bool:
    """Whether a key beside choices takes the several-letter form: a list, or a comma-joined
    string (a single letter stays on the one-option path)."""

    return isinstance(target, list) or (isinstance(target, str) and "," in target)


def _validated_letter_list_key(
    target: str | list[Any], choices: Sequence[Any], case_id: int
) -> tuple[str | list[str], list[str]]:
    """A key naming several options, checked against them and frozen as the eval wrote it.

    Worked example, four options A to D: ``["B", "D"]`` and ``"A,D"`` are kept as given;
    ``["B", "E"]`` names an option past D, ``["B", "B"]`` names one twice, ``[]`` and
    ``"A,"`` name none for a slot, and ``["Paris"]`` is not a letter, so each is refused.
    """

    options: list[str] = [str(choice) for choice in choices]
    if not options or any(not option.strip() for option in options):
        raise PrepareError(f"case {case_id}: sample carries an empty choice")
    letters: list[str] = (
        target.split(",") if isinstance(target, str) else [str(item) for item in target]
    )
    valid: str = "".join(chr(ord("A") + index) for index in range(len(options)))
    if not letters or any(
        not isinstance(letter, str) or len(letter) != 1 or letter not in valid for letter in letters
    ):
        raise PrepareError(
            f"case {case_id}: target {target!r} must name options by letter, each within "
            f"{len(options)} choices"
        )
    if len(set(letters)) != len(letters):
        raise PrepareError(f"case {case_id}: target {target!r} names an option twice")
    key: str | list[str] = target if isinstance(target, str) else list(letters)
    return key, options


def _accepted_empty_key(
    sample: Sample, has_answer_key: bool, empty_answer_key_allowed: bool
) -> str | list[str] | None:
    """The key to freeze for an empty target the row allows, or None when it allows none
    (an empty target beside choices names no option, so it is never allowed)."""

    empty: bool = sample.target in ("", []) and sample.choices is None
    if not empty or (has_answer_key and not empty_answer_key_allowed):
        return None
    # WHY the Sample's own shape under the R5 opt-in, not "": grading rebuilds the scorer's
    # Target from this value, and inspect's Target([]) holds no answers while Target("")
    # holds one blank answer, which an all-of scorer would find inside every reply. A
    # key-less row (has_answer_key=False) freezes "" as it always has: no scorer reads it.
    return [] if empty_answer_key_allowed and isinstance(sample.target, list) else ""


def _require_a_question(sample: Sample, case_id: int) -> None:
    """Refuse a Sample with nothing to ask. WHY a list is accepted: a Sample may carry its
    input as chat messages; capture decides whether that shape is one prompt, this boundary
    only refuses an empty question."""

    if isinstance(sample.input, list):
        if not sample.input:
            raise PrepareError(f"case {case_id}: sample input is an empty message list")
    elif not isinstance(sample.input, str) or not sample.input.strip():
        raise PrepareError(f"case {case_id}: sample input is empty or not text")


def _validated_metadata(metadata: dict[str, Any], case_id: int) -> dict[str, Any]:
    """The Grading Material file is JSON — refuse an unserializable metadata value by case
    number; truncating or coercing a benchmark asset silently is never an option."""

    try:
        json.dumps(metadata)
    except (TypeError, ValueError) as exc:
        raise PrepareError(
            f"case {case_id}: sample metadata is not JSON-serializable ({exc})"
        ) from exc
    return metadata


def _refuse_used_bundle(out: Path) -> None:
    """Refuse a bundle directory that already holds a prepared bundle."""

    grading_material_dir: Path = out / "targets"
    # WHY refuse a dirty out: a re-prepare into a used directory would leave orphan
    # targets/*.json from a previous, larger prepare — the image build always starts
    # fresh, and this makes that assumption loud instead of silent.
    if (out / "cases.json").exists() or (
        grading_material_dir.is_dir() and any(grading_material_dir.iterdir())
    ):
        raise PrepareError(f"refusing to prepare into non-empty directory {out}")


def _write_cases(prepared: Sequence[PreparedCase], out: Path) -> None:
    """Stage 6 — write the public booklet and the private Grading Material records."""

    _refuse_used_bundle(out)
    grading_material_dir: Path = out / "targets"
    grading_material_dir.mkdir(parents=True, exist_ok=True)
    for item in prepared:
        (grading_material_dir / f"{item['case']['id']}.json").write_text(
            json.dumps(item["grading_material"], ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
    board: BoardFiles = encode_board([item["case"] for item in prepared])
    # INVARIANT (OME-1790): the index goes down before cases.json, the completion marker, so a
    # bundle that has cases.json has the index that matches it. cases.json bytes are unchanged.
    (out / BOARD_FILE).write_bytes(board.board)
    (out / OFFSETS_FILE).write_bytes(board.offsets)
    (out / CASES_FILE).write_bytes(board.cases)


def write_case_ids(
    prepared: Sequence[PreparedCase],
    sample_ids: Sequence[str | None],
    id_kind: IdKind,
    out: Path,
    *,
    spec: TaskReplayCasesSpec,
    benchmark_key: str,
) -> CaseIdTable:
    """Write the bundle's dataset-id table, ``case_ids.json`` (OME-1821), and return it.

    FEATURE (OME-1821): each Case's dataset id and its two parity hashes, taken from the Cases
    in memory: the input as sealed in ``cases.json`` (D3) and the choices as kept in the
    Grading Material. Rows only when ``id_kind`` is ``dataset``.
    WHY the caller writes it BEFORE ``cases.json``, as ``provenance.json`` is: ``cases.json`` is
    the completion marker, so a finished bundle always has its table.
    INVARIANT: called only after the Case Digest check passed, so ``spec.case_digest`` is the
    seal of exactly these Cases.
    """

    rows: tuple[CaseIdRow, ...] = ()
    if id_kind == "dataset":
        rows = tuple(
            CaseIdRow(
                case_id=item["case"]["id"],
                # INVARIANT: never None under "dataset" (a missing id makes it positional).
                dataset_id=str(dataset_id),
                prompt_sha256=prompt_sha256(item["case"]["input"]),
                choice_order_sha256=choice_order_sha256(item["grading_material"].get("choices")),
            )
            for item, dataset_id in zip(prepared, sample_ids, strict=True)
        )
    table: CaseIdTable = CaseIdTable(
        benchmark_key=benchmark_key,
        case_digest=spec.case_digest,
        case_count=len(prepared),
        id_kind=id_kind,
        rows=rows,
    )
    out.mkdir(parents=True, exist_ok=True)
    (out / CASE_IDS_FILE).write_bytes(encode_case_ids(table))
    return table


def _available_hf_token() -> str | None:
    """The Hugging Face token ``datasets`` would send: ``HF_TOKEN`` or a cached login."""

    from huggingface_hub import get_token

    return get_token()


__all__ = [
    "PrepareError",
    "ENIGMAEVAL_OVERSIZED_PICTURE_SAMPLE_IDS",
    "INSPECT_SCORER_PREFIX",
    "LICENSE_TODO",
    "PreparedCase",
    "TASK_REPLAY_CASES",
    "TaskReplayCasesSpec",
    "case_digest",
    "prepared_case",
    "without_excluded_samples",
    "write_case_ids",
]
