"""Escaped notebook HTML for Client authoring values and catalogues."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from html import escape
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from screamingface._catalogue_vocabulary import (
    DECLARED_DIFFICULTY_TIERS,
    DECLARED_INTERACTION_TYPES,
)
from screamingface._ui.card_style import CARD_STYLE
from screamingface._ui.engine_origin import _is_hosted_engine
from screamingface._ui.style import NO_MATH
from screamingface.recipe import _recipe_kind

if TYPE_CHECKING:
    from typing import Protocol

    from screamingface._surface.chain import Pipeline, Step, _Block
    from screamingface.discovery import (
        Benchmark,
        BenchmarkProvenance,
        ModelDetails,
        ModelInfo,
        PublishedScore,
    )
    from screamingface.model import Model
    from screamingface.recipe import Recipe

    class _ClientLike(Protocol):
        """The read-only surface the connection card renders (sync or async Client)."""

        @property
        def engine_url(self) -> str: ...
        @property
        def scoreboard_url(self) -> str: ...
        @property
        def closed(self) -> bool: ...
        @property
        def authenticated(self) -> bool: ...


def model_card_html(model: Model) -> str:
    """Render only authoring fields actually held by one Model."""

    fields = _field("route", _mono(model.model)) + _field(
        "provider", escape(_provider_of(model.model))
    )
    if model.prompt is not None:
        fields += _field("prompt", escape(model.prompt), wide=True)
    if model.params:
        fields += _field("params", _params(model.params), wide=True)
    return (
        f"{CARD_STYLE}<div class='sf-ui sf-card {NO_MATH}' aria-label='ScreamingFace model'>"
        "<div class='sf-card__accent sf-card__accent--solid'></div>"
        f"<div class='sf-card__head'><span class='sf-card__title'>{escape(model.name)}</span>"
        "<span class='sf-card__kicker'>model</span></div>"
        f"<div class='sf-card__grid'>{fields}</div></div>"
    )


# The section label of each step category of a block (rebuild-display §3): a Judge is "judge".
_STEP_LABELS: Mapping[str, str] = {
    "score": "judge",
    "narrow": "narrow",
    "reduce": "reduce",
    "write": "write",
}


def block_card_html(block: _Block) -> str:
    """Render one closed block of the new surface: its members, signals and steps (DS-1).

    WHY no ``synthesis`` section: the terminal is a step like the others, labelled ``reduce`` or
    ``write`` (rebuild-display §3).
    """

    fanout = block.fanout
    members = "".join(_member_detail(member) for member in fanout.members)
    signals = ""
    if fanout.signals is not None:
        fields = "".join(
            _field(name, _mono(repr(source))) for name, source in fanout.signals.items()
        )
        signals = _section("signals", f"<div class='sf-card__grid'>{fields}</div>")
    steps = (
        *(() if block.judge is None else (block.judge,)),
        *block.narrow,
        block.terminal,
    )
    return (
        f"{CARD_STYLE}<div class='sf-ui sf-card {NO_MATH}' aria-label='ScreamingFace fanout block'>"
        "<div class='sf-card__accent'></div>"
        f"<div class='sf-card__head'><span class='sf-card__title'>{escape(block.name)}</span>"
        "<span class='sf-card__kicker'>fanout</span></div>"
        f"{_section('members', members)}{signals}"
        f"{_section('steps', ''.join(_step_detail(step) for step in steps))}</div>"
    )


def chain_card_html(chain: Pipeline) -> str:
    """Render one chain of the new surface: its stages in order; a block shows as one stage.

    A chain that ends inside a block (CH-8) shows that open block last, with the steps it has.
    """

    # WHY lazy: the surface package imports the recipe tree, which imports this module's users
    from screamingface._surface.chain import _Block

    stages = "".join(
        _block_stage(stage, index)
        if isinstance(stage, _Block)
        else _recipe_detail(stage, index=index)
        for index, stage in enumerate(chain._stages, start=1)
    )
    if chain._open:
        stages += _open_stage(chain._open, len(chain._stages) + 1)
    return (
        f"{CARD_STYLE}<div class='sf-ui sf-card {NO_MATH}' aria-label='ScreamingFace chain'>"
        "<div class='sf-card__accent sf-card__accent--pipeline'></div>"
        f"<div class='sf-card__head'><span class='sf-card__title'>{escape(chain.name)}</span>"
        "<span class='sf-card__kicker sf-card__kicker--pipeline'>chain</span></div>"
        f"{_section('stages', stages)}</div>"
    )


def _block_stage(block: _Block, index: int) -> str:
    return (
        f"<div class='sf-detail__item'><div class='sf-detail__index'>stage {index}</div>"
        f"<div class='sf-detail__name'>{escape(block.name)}</div>"
        "<div class='sf-card__hint'>fanout block</div></div>"
    )


def _open_stage(steps: tuple[Step, ...], index: int) -> str:
    """The open block of a chain: its Fanout name, then the steps after the Fanout."""

    fanout, *rest = steps
    return (
        f"<div class='sf-detail__item'><div class='sf-detail__index'>stage {index}</div>"
        f"<div class='sf-detail__name'>{escape(getattr(fanout, 'name', ''))}</div>"
        "<div class='sf-card__hint'>open fanout block</div></div>"
        + "".join(_step_detail(step) for step in rest)
    )


def _step_detail(step: Step) -> str:
    """One step of a block: its category, then its repr (only the options that differ)."""

    return (
        "<div class='sf-detail__item'>"
        f"<div class='sf-detail__index'>{_STEP_LABELS[step._category]}</div>"
        f"<div class='sf-detail__route'>{escape(repr(step))}</div></div>"
    )


def models_rows_html(records: Sequence[ModelInfo]) -> str:
    if not records:
        return "<div class='sf-catalog__empty'>No models match.</div>"
    return "".join(
        "<div class='sf-catalog__row'>"
        f"<div class='sf-catalog__id'>{escape(record.id)}</div>"
        f"{_tags(_chip(record.provider))}</div>"
        for record in records
    )


# FEATURE: benchmark provenance (OME-1114) — the display name of an origin, shown as a
# per-row chip since the two-axis map landed (OME-1257).
# WHY names only, no links (OME-1494): every Benchmark now carries its own paper, harness
# and website in its provenance block, and a second source of links drifts from the first.
# An origin absent from this map still renders — a plain chip named by the origin string —
# so a newer Engine's new origin degrades gracefully.
_ORIGIN_LABELS: Mapping[str, str] = {
    "screamingface": "ScreamingFace",
    "inspect_evals": "inspect_evals",
}


def origin_label(origin: str) -> str:
    """Human name for one origin; an unmapped origin names itself."""

    return _ORIGIN_LABELS.get(origin, origin)


def origin_chip_html(origin: str) -> str:
    """One provenance chip per row; the ours/imported distinction stays visible (OME-1114)."""

    return f"<span class='sf-chip'>{escape(origin_label(origin))}</span>"


# FEATURE: the two-axis catalogue map (OME-1257) — tier → (shelf title, one-line
# tagline teaching what the shelf means). WHY SDK-side: pure presentation of one
# server field, ordered by the shared vocabulary; the Engine ships no display text.
# A tier absent from this map still renders — its own trailing shelf, named by the
# Engine's word verbatim — so a newer Engine's new tier degrades gracefully.
_TIER_PRESENTATION: Mapping[str, tuple[str, str]] = {
    "easy": (
        "Easy",
        "Warm-up boards — material frontier models largely saturate; quick, cheap signal.",
    ),
    "medium": (
        "Medium",
        "Real headroom without expert stakes — knowledge exams, instruction following.",
    ),
    "hard": (
        "Hard",
        "Expert-written work today's best models visibly fail — where fusion gains matter most.",
    ),
}
# The tier value the listing shows for a board whose Engine predates difficulty tiers.
UNSPECIFIED_TIER_LABEL = "Unspecified"
_INTERACTION_LABELS: Mapping[str, str] = {
    "single_shot": "Single-shot",
    "multi_turn": "Multi-turn",
    "agentic": "Agentic",
}
# AIDEV-NOTE: "agentic" is a PRESENTATION-ONLY chip today — the Engine declares no such
# interaction value yet (its InteractionType comment says agentic shapes arrive later).
# The chip advertises the axis's future; reconcile this spelling with the Engine's when
# the real declared value lands, and the conformance pin stays on the DECLARED tuples.
_UPCOMING_INTERACTIONS: tuple[str, ...] = ("agentic",)
_UNDECLARED_INTERACTION_LABEL = "Undeclared interaction"


def tier_label(tier: str | None) -> str:
    """Shelf title for one tier; None means an Engine that never declared one."""

    if tier is None:
        return UNSPECIFIED_TIER_LABEL
    label, _ = _TIER_PRESENTATION.get(tier, (tier, ""))
    return label


def _tier_tagline_html(tier: str | None) -> str:
    if tier is None:
        return (
            "<div class='sf-card__hint'>Boards from an Engine that predates difficulty tiers.</div>"
        )
    _, tagline = _TIER_PRESENTATION.get(tier, (tier, ""))
    if not tagline:
        return ""
    return f"<div class='sf-card__hint'>{escape(tagline)}</div>"


def interaction_label(interaction: str | None) -> str:
    """Lane title for one interaction shape; an unmapped shape names itself."""

    if interaction is None:
        return _UNDECLARED_INTERACTION_LABEL
    return _INTERACTION_LABELS.get(interaction, interaction)


# The All chip's value on every axis row — meaning "no filter on this axis".
# INVARIANT: a REAL value, never Python None — ipywidgets treats a None value as
# "no selection" and clears every button highlight, so an All chip valued None
# filters correctly on click but only LOOKS selected on a second click. No wire
# vocabulary can collide: difficulty/interaction are closed sets without "all",
# and an origin literally named "all" would shadow only its own chip label.
ALL_CHIP_VALUE = "all"


def difficulty_chip_options() -> tuple[tuple[str, str], ...]:
    """(label, wire value) pairs for the widget's Difficulty chips — All first.

    FEATURE: clickable facet chips over the catalogue (OME-1257).
    """

    return (
        ("All", ALL_CHIP_VALUE),
        *((tier_label(tier), tier) for tier in DECLARED_DIFFICULTY_TIERS),
    )


def interaction_chip_options() -> tuple[tuple[str, str], ...]:
    """(label, wire value) pairs for the widget's Interaction chips — All first.

    WHY the upcoming values appear: an "Agentic" chip over an empty lane teaches the
    reader where agentic boards will land, exactly like the always-shown lane headers.
    """

    values: tuple[str, ...] = (*DECLARED_INTERACTION_TYPES, *_UPCOMING_INTERACTIONS)
    return (("All", ALL_CHIP_VALUE), *((interaction_label(value), value) for value in values))


def catalog_empty_html(message: str) -> str:
    """One escaped empty-state line for a catalogue body with nothing to show."""

    return f"<div class='sf-catalog__empty'>{escape(message)}</div>"


def benchmark_tier_panel_html(
    tier: str | None,
    lanes: Sequence[tuple[str | None, Sequence[Benchmark]]],
) -> str:
    """One shelf: the tier's tagline, then one interaction lane per group.

    WHY lanes render even as a single group: the interaction axis is half the map —
    showing "Single-shot" over today's boards teaches the reader where multi-turn
    and agentic lanes will appear as they land (OME-1257).
    """

    if not lanes:
        return _tier_tagline_html(tier) + benchmarks_rows_html(())
    # WHY the sub color: the lane header must read as SUBORDINATE to the tier title
    # above it — same mono small-caps register, one step softer ink (existing tokens
    # only; no new styles).
    body = "".join(
        "<div class='sf-section__title sf-catalog__sub'>"
        f"{escape(interaction_label(interaction))}</div>" + benchmarks_rows_html(records)
        for interaction, records in lanes
    )
    return _tier_tagline_html(tier) + body


def benchmark_tier_sections_html(
    sections: Sequence[tuple[str | None, Sequence[tuple[str | None, Sequence[Benchmark]]]]],
) -> str:
    """Static fallback for the tabbed map: one titled shelf per tier, easy→hard."""

    return "".join(
        _section(tier_label(tier), benchmark_tier_panel_html(tier, lanes))
        for tier, lanes in sections
    )


#: The one sentence every view uses for the refusal-rate mark (OME-1400), so a researcher
#: meets the same words on the listing, the card and the report.
INVERTED_GRADE_MEANING = "each Case scores 1 − the eval's grade, so higher is still better"


def inverted_grade_chip_html(benchmark: Benchmark) -> str:
    """The listing's mark for a Benchmark scored by 1 − its eval's grade; nothing otherwise."""

    if not benchmark.inverted_grade:
        return ""
    return (
        f"<span class='sf-chip' title='Inverted grade: {escape(INVERTED_GRADE_MEANING)}'>"
        "inverted grade</span>"
    )


def attempts_meaning(attempts: int) -> str:
    """The one phrase every view uses for a Benchmark's Attempts rule (OME-1458).

    WHY "any of N", never "pass@N": inspect's `pass_at` names an estimator, a different
    number. The cost half is there because N Attempts is N Candidate Invocations per Case.
    """

    return f"any of {attempts} Attempts · {attempts} Candidate Invocations per Case"


def attempts_chip_html(benchmark: Benchmark) -> str:
    """The listing's mark for a Benchmark that asks each Case several times; nothing otherwise."""

    if benchmark.attempts == 1:
        return ""
    return (
        f"<span class='sf-chip' title='{escape(attempts_meaning(benchmark.attempts))}'>"
        f"any of {benchmark.attempts} Attempts</span>"
    )


def saturation_chip_html(benchmark: Benchmark) -> str:
    """The listing's mark for a Benchmark's saturation verdict (OME-1494); nothing for "unknown".

    WHY "unknown" shows nothing: it says no frontier score is recorded, and a Benchmark from an
    Engine that predates the verdict must render exactly as before. The word is an open set, so
    one this build has never seen renders verbatim, unstyled.
    """

    if benchmark.saturation == "unknown":
        return ""
    return _chip(f"saturation: {benchmark.saturation}")


def provenance_items(
    provenance: BenchmarkProvenance | None,
    saturation: str | None,
    order: tuple[str, ...],
) -> tuple[tuple[str, str], ...]:
    """(label, escaped HTML) pairs for the block a Benchmark declared; absent facts are omitted.

    INVARIANT (OME-1494): a missing field leaves no item, never a dash, and every link comes from
    the block itself. Shared by the Benchmark card and the leaderboard strip so the two views
    cannot disagree.
    """

    declared = _declared_html(provenance) if provenance is not None else {}
    verdict = saturation if saturation and saturation != "unknown" else ""
    values = {**declared, "saturation": escape(verdict)}
    return tuple((label, values[label]) for label in order if values.get(label, ""))


# The order a reader meets the block in: who wrote it, where to read it, how it scored, then
# the cautions and the notebook that runs it.
_PROVENANCE_ORDER: tuple[str, ...] = (
    "authors",
    "paper",
    "harness",
    "website",
    "license",
    "humans",
    "frontier",
    "saturation",
    "warning",
    "notebook",
)

LEADERBOARD_PROVENANCE_ORDER: tuple[str, ...] = (
    "authors",
    "paper",
    "harness",
    "website",
    "license",
    "humans",
    "frontier",
    "saturation",
    "warning",
)


def _declared_html(block: BenchmarkProvenance) -> dict[str, str]:
    """Each declared fact as escaped HTML; a fact the block lacks (or a non-http link) is ""."""

    licence = block.license
    if licence and block.license_note:
        licence = f"{licence} · {block.license_note}"
    return {
        "authors": escape(block.authors or ""),
        "paper": _link(block.paper_url, block.paper_url),
        "harness": _link(block.harness_url, block.harness_url),
        "website": _link(block.homepage_url, block.homepage_url),
        "license": escape(licence or ""),
        "humans": _published_score_html(block.human_baseline),
        "frontier": _published_score_html(block.frontier_score),
        "warning": escape(block.content_warning or ""),
        "notebook": _mono(block.notebook) if block.notebook else "",
    }


def _published_score_html(published: PublishedScore | None) -> str:
    """One score as a percentage linked to its source: "96.8% Llama 3.1 405B (2024-07)"."""

    if published is None:
        return ""
    text = f"{published.score:.1%}"
    if published.model:
        text += f" {published.model}"
    if published.as_of:
        text += f" ({published.as_of})"
    return _link(published.source_url, text) or escape(text)


def _link(url: str | None, text: str | None) -> str:
    """An anchor for an http(s) URL; empty for any other scheme, so nothing unsafe is linked."""

    if not url or text is None or urlsplit(url).scheme not in ("http", "https"):
        return ""
    return f"<a href='{escape(url)}' target='_blank' rel='noopener'>{escape(text)}</a>"


def benchmarks_rows_html(records: Sequence[Benchmark]) -> str:
    if not records:
        return "<div class='sf-catalog__empty'>No benchmarks match.</div>"
    return "".join(
        "<div class='sf-catalog__row'>"
        f"<div class='sf-catalog__id'>{escape(record.title)}</div>"
        + _tags(
            _chip(record.id)
            + _chip(f"{record.case_count} cases")
            + origin_chip_html(record.origin)
            + inverted_grade_chip_html(record)
            + attempts_chip_html(record)
            + saturation_chip_html(record)
        )
        + f"<div class='sf-card__hint'>{escape(record.description)}</div></div>"
        for record in records
    )


def benchmark_card_html(benchmark: Benchmark) -> str:
    """Render the identity card a researcher reads before evaluating."""

    fields = (
        _field("id", _mono(benchmark.id))
        + _field("cases", escape(str(benchmark.case_count)))
        + _field("revision", _mono(benchmark.revision))
        + _field("origin", escape(origin_label(benchmark.origin)))
        + (
            _field("grading", escape(f"Inverted: {INVERTED_GRADE_MEANING}"), wide=True)
            if benchmark.inverted_grade
            else ""
        )
        + (
            _field("attempts", escape(attempts_meaning(benchmark.attempts)), wide=True)
            if benchmark.attempts > 1
            else ""
        )
        + _field("description", escape(benchmark.description), wide=True)
        + "".join(
            _field(label, value, wide=True)
            for label, value in provenance_items(
                benchmark.provenance, benchmark.saturation, _PROVENANCE_ORDER
            )
        )
    )
    return (
        f"{CARD_STYLE}<div class='sf-ui sf-card {NO_MATH}' aria-label='ScreamingFace benchmark'>"
        "<div class='sf-card__accent sf-card__accent--solid'></div>"
        f"<div class='sf-card__head'><span class='sf-card__title'>{escape(benchmark.title)}</span>"
        "<span class='sf-card__kicker'>benchmark</span></div>"
        f"<div class='sf-card__grid'>{fields}</div></div>"
    )


def model_details_card_html(details: ModelDetails) -> str:
    """Render only the fields actually held by one Connection-specific ModelDetails."""

    # WHY: freshness collapses to a single derived word — never a fabricated freshness metric.
    freshness = "degraded" if details.degraded else ("stale" if details.stale else "fresh")
    fields = (
        _field("id", _mono(details.id))
        + _field("provider", escape(details.provider))
        + _field("scope", escape(details.scope))
        + _field("auth", escape(details.auth_mode))
        + _field("parameters", escape(str(len(details.parameters))))
        + _field("tools", escape(str(len(details.tools))))
        + _field("transport", escape(str(len(details.transport))))
        + _field("freshness", escape(freshness))
    )
    return (
        f"{CARD_STYLE}<div class='sf-ui sf-card {NO_MATH}' "
        "aria-label='ScreamingFace model details'>"
        "<div class='sf-card__accent sf-card__accent--solid'></div>"
        f"<div class='sf-card__head'><span class='sf-card__title'>{escape(details.id)}</span>"
        "<span class='sf-card__kicker'>model</span></div>"
        f"<div class='sf-card__grid'>{fields}</div></div>"
    )


def client_card_html(client: _ClientLike) -> str:
    """Render which Engine + Scoreboard a configured Client targets, plus local status chips.

    FEATURE: connection card — `sf.configure(...)`/`sf.Client(...)` render the origin they are
    wired to instead of the opaque default repr.
    """

    fields = _field("engine", _mono(client.engine_url)) + _field(
        "scoreboard", _mono(client.scoreboard_url)
    )
    status = _section("status", f"<div class='sf-chips'>{_status_chips(client)}</div>")
    return (
        f"{CARD_STYLE}<div class='sf-ui sf-card {NO_MATH}' aria-label='ScreamingFace client'>"
        "<div class='sf-card__accent sf-card__accent--solid'></div>"
        "<div class='sf-card__head'><span class='sf-card__title'>ScreamingFace</span>"
        "<span class='sf-card__kicker'>client</span></div>"
        f"<div class='sf-card__grid'>{fields}</div>{status}</div>"
    )


def catalog_html(title: str, aria: str, count: int, rows: str) -> str:
    """Wrap escaped rows in the static fallback used outside interactive notebooks."""

    return (
        f"{CARD_STYLE}<div class='sf-ui sf-catalog {NO_MATH}' aria-label='{escape(aria)}'>"
        "<div class='sf-card__accent sf-card__accent--solid'></div>"
        f"<div class='sf-catalog__head'><div class='sf-catalog__title'>{escape(title)}</div>"
        f"<div class='sf-catalog__count'>{count}</div></div>{rows}</div>"
    )


def _field(label: str, value_html: str, *, wide: bool = False) -> str:
    css = "sf-card__field wide" if wide else "sf-card__field"
    return (
        f"<div class='{css}'><div class='sf-card__k'>{escape(label)}</div>"
        f"<div class='sf-card__v'>{value_html}</div></div>"
    )


def _section(title: str, body: str) -> str:
    return (
        f"<div class='sf-section'><div class='sf-section__title'>{escape(title)}</div>{body}</div>"
    )


def _member_detail(member: Recipe) -> str:
    return _recipe_detail(member)


def _recipe_detail(recipe: Recipe, *, index: int | None = None) -> str:
    # WHY lazy: the source module imports the recipe tree, as the surface package does
    from screamingface.source import DataSource

    route = getattr(recipe, "model", None)
    kind = _kind_word(recipe)
    if isinstance(recipe, DataSource):
        # PD39: a source shows its source id and the label source, not a nested recipe
        detail = (
            f"<div class='sf-detail__route'>{escape(recipe.source)}</div>"
            "<div class='sf-card__hint'>source</div>"
        )
        # WHY lazy: the model module imports the recipe tree, as the source module does
        from screamingface.model import Model

        if isinstance(recipe.query, Model):
            # U13: a query model is one more model call, so the card names its route
            detail += f"<div class='sf-card__hint'>query: {escape(recipe.query.model)}</div>"
    elif route is None:
        detail = f"<div class='sf-card__hint'>nested {escape(kind)}</div>"
    else:
        detail = f"<div class='sf-detail__route'>{escape(str(route))}</div>"
    order = "" if index is None else f"<div class='sf-detail__index'>stage {index}</div>"
    return (
        "<div class='sf-detail__item'>"
        f"{order}<div class='sf-detail__name'>{escape(recipe.name)}</div>{detail}</div>"
    )


def _kind_word(recipe: Recipe) -> str:
    """The kind a card names: a ``Pipeline`` is a ``chain`` (erratum E5), every other value its
    recipe kind."""

    # WHY lazy: the surface package imports the recipe tree, which imports this module's users
    from screamingface._surface.chain import Pipeline

    return "chain" if isinstance(recipe, Pipeline) else _recipe_kind(recipe)


def _provider_of(route: str) -> str:
    head = route.split("/", 1)[0]
    return head if head and head != route else "—"


def _mono(value: str) -> str:
    return f"<span class='sf-mono'>{escape(value)}</span>"


def _params(values: Mapping[str, object]) -> str:
    return _mono(", ".join(f"{name}={value}" for name, value in values.items()))


def _chip(value: str) -> str:
    return f"<span class='sf-chip'>{escape(value)}</span>"


def _tags(chips: str) -> str:
    return f"<div class='sf-catalog__tags'>{chips}</div>"


def _status_chips(client: _ClientLike) -> str:
    # WHY: every chip is derived from local Client state — the card must never touch the
    # network to render (a repr runs on every notebook display).
    environment = "hosted" if _is_hosted_engine(client.engine_url) else "local"
    lifecycle = "closed" if client.closed else "open"
    authentication = "signed in" if client.authenticated else "not signed in"
    return "".join(_status_chip(text) for text in (environment, lifecycle, authentication))


def _status_chip(text: str) -> str:
    # WHY plain sf-chip: every card chip is neutral now — SFDS v2 rations gold to the
    # win, and no data chip is a win. The former --muted modifier became the base look.
    return f"<span class='sf-chip'>{escape(text)}</span>"


__all__: list[str] = []
