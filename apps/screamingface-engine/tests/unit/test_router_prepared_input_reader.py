"""The worker's prepared-input read port and its definition resolver (contracts C2, C11, C14).

FEATURE: Router Recipe extension, C14 prepared definitions. A `router-spec-ref.v1` ADMIT intent
names `D` by `definition_ref.sha256`, the SHA-256 of its raw canonical C3 bytes. Before
`url4_run` the executor reads each unique reference once through a framework-free port, verifies
the bytes and freezes `D` by binding.
INVARIANT: missing, denied or expired is `router_input_unavailable`, permanent; corrupt bytes, a
wrong codec or a digest mismatch is `router_input_invalid`, permanent; a store outage keeps
`router_input_unavailable`, is not permanent and propagates as its own type.
INVARIANT: `world/` imports no database stack, and neither input code joins `ENGINE_ERROR_CODES`.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import pathlib
import subprocess
import sys
import types
from dataclasses import FrozenInstanceError, dataclass, field
from typing import cast

import pytest
from router_support import fixed_definition, llm_definition

from screamingface_engine.error_text import ENGINE_ERROR_CODES
from screamingface_engine.router_definition import (
    MAX_DEFINITION_BYTES,
    canonical,
    definition_revision,
)
from screamingface_engine.world import router_prepared_input
from screamingface_engine.world.router_prepared_input import (
    DEFINITION_KIND,
    INPUT_INVALID,
    INPUT_UNAVAILABLE,
    InputKind,
    PreparedDefinition,
    PreparedInputError,
    PreparedInputInvalid,
    PreparedInputOutage,
    PreparedInputRefusal,
    PreparedInputUnavailable,
    resolve_prepared_definitions,
)

_D = fixed_definition()
_BYTES = canonical(_D)
_OTHER = llm_definition()

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[4]
_LAYERING = _REPO_ROOT / ".claude/scripts/check_layering.py"


def _ref(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


@dataclass
class _Store:
    """A fake C14 store: committed bytes by bare hex digest; every read is recorded."""

    rows: dict[str, bytes] = field(default_factory=dict)
    fault: Exception | None = None
    reads: list[tuple[InputKind, str]] = field(default_factory=list)

    def put(self, data: bytes, *, under: bytes | None = None) -> str:
        """Commit ``data`` under the digest of ``under`` (default ``data``); its C2 reference."""
        reference = _ref(data if under is None else under)
        self.rows[reference.removeprefix("sha256:")] = data
        return reference

    async def read(self, kind: InputKind, sha256: str) -> bytes | None:
        self.reads.append((kind, sha256))
        if self.fault is not None:
            raise self.fault
        return self.rows.get(sha256)


# --- framework-free boundary --------------------------------------------------------------------


def _layering() -> types.ModuleType:
    """Load the layering gate as a module (a repo script, not an installed one)."""
    spec = importlib.util.spec_from_file_location("check_layering", _LAYERING)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_module_imports_no_database_stack_and_no_run_registry() -> None:
    layering = _layering()
    path = pathlib.Path(router_prepared_input.__file__)

    assert layering.DATABASE_STACK == {"tortoise", "asyncpg", "aiosqlite"}
    assert not layering.imported_top_level_modules(path) & layering.DATABASE_STACK
    # WHY: a world Router module is not on the url4 import allowlist (test_url4_executor.py).
    assert "url4" not in layering.imported_top_level_modules(path)
    inner = {name.split(".")[0] for name in layering.imported_screamingface_engine_submodules(path)}
    assert not inner & {"runs", "runner", "worker", "rest", "ws", "adapters"}


def test_importing_the_module_loads_no_database_stack() -> None:
    probe = (
        "import json, sys\n"
        "import screamingface_engine.world.router_prepared_input\n"
        "roots = {name.split('.')[0] for name in sys.modules}\n"
        "print(json.dumps({\n"
        "    'database': sorted(roots & {'tortoise', 'asyncpg', 'aiosqlite'}),\n"
        "    'runs': sorted(m for m in sys.modules if m.startswith('screamingface_engine.runs')),\n"
        "}))\n"
    )

    done = subprocess.run(
        [sys.executable, "-I", "-c", probe], capture_output=True, text=True, check=True, timeout=60
    )

    assert json.loads(done.stdout) == {"database": [], "runs": []}


# --- the codes ----------------------------------------------------------------------------------


def test_the_input_codes_are_named_by_the_contract_and_are_not_engine_error_codes() -> None:
    assert (INPUT_UNAVAILABLE, INPUT_INVALID) == (
        "router_input_unavailable",
        "router_input_invalid",
    )
    assert DEFINITION_KIND == "definition"
    assert not {INPUT_UNAVAILABLE, INPUT_INVALID} & ENGINE_ERROR_CODES


def test_each_refusal_type_carries_its_code_and_permanence() -> None:
    unavailable, invalid, outage = (
        PreparedInputUnavailable(),
        PreparedInputInvalid(),
        PreparedInputOutage(),
    )

    assert (unavailable.code, unavailable.permanent) == (INPUT_UNAVAILABLE, True)
    assert (invalid.code, invalid.permanent) == (INPUT_INVALID, True)
    assert (outage.code, outage.permanent) == (INPUT_UNAVAILABLE, False)
    assert all(isinstance(error, PreparedInputError) for error in (unavailable, invalid, outage))
    assert isinstance(unavailable, PreparedInputRefusal)
    assert isinstance(invalid, PreparedInputRefusal)
    # WHY: an outage is retryable, so no handler of permanent refusals may catch it.
    assert not isinstance(outage, PreparedInputRefusal)
    assert str(outage) == str(unavailable)
    assert str(invalid) != str(unavailable)


# --- valid canonical D --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_canonical_definition_freezes_by_binding_with_its_recomputed_revision() -> None:
    store = _Store()
    reference = store.put(_BYTES)

    frozen = await resolve_prepared_definitions(store, {"router_1": reference})

    assert dict(frozen) == {
        "router_1": PreparedDefinition(
            binding="router_1",
            sha256=reference,
            canonical=_BYTES,
            revision=definition_revision(_D),
        )
    }
    assert store.reads == [(DEFINITION_KIND, reference.removeprefix("sha256:"))]


@pytest.mark.asyncio
async def test_one_digest_under_two_bindings_is_read_once_and_frozen_for_each() -> None:
    store = _Store()
    reference = store.put(_BYTES)

    frozen = await resolve_prepared_definitions(
        store, {"router_2": reference, "router_1": reference}
    )

    assert list(frozen) == ["router_1", "router_2"]
    assert [entry.binding for entry in frozen.values()] == ["router_1", "router_2"]
    assert {(entry.sha256, entry.canonical) for entry in frozen.values()} == {(reference, _BYTES)}
    assert len(store.reads) == 1


@pytest.mark.asyncio
async def test_each_binding_freezes_its_own_definition() -> None:
    store = _Store()
    first, second = store.put(_BYTES), store.put(canonical(_OTHER))

    frozen = await resolve_prepared_definitions(store, {"router_1": first, "router_2": second})

    assert frozen["router_1"].revision == definition_revision(_D)
    assert frozen["router_2"].revision == definition_revision(_OTHER)
    assert frozen["router_2"].canonical == canonical(_OTHER)
    assert sorted(read for _, read in store.reads) == sorted(
        reference.removeprefix("sha256:") for reference in (first, second)
    )


@pytest.mark.asyncio
async def test_the_frozen_set_and_its_entries_cannot_change() -> None:
    store = _Store()
    references = {"router_1": store.put(_BYTES)}

    frozen = await resolve_prepared_definitions(store, references)
    references["router_2"] = references["router_1"]

    assert list(frozen) == ["router_1"]
    with pytest.raises(TypeError):
        cast("dict[str, PreparedDefinition]", frozen)["router_2"] = frozen["router_1"]
    with pytest.raises(FrozenInstanceError):
        setattr(frozen["router_1"], "canonical", b"{}")  # noqa: B010 - the frozen check itself


@pytest.mark.asyncio
async def test_a_mutable_buffer_from_the_reader_is_copied_before_it_is_frozen() -> None:
    store = _Store()
    reference = store.put(_BYTES)
    buffer = bytearray(_BYTES)
    store.rows[reference.removeprefix("sha256:")] = cast(bytes, buffer)

    frozen = await resolve_prepared_definitions(store, {"router_1": reference})
    buffer[:] = b"{}"

    assert frozen["router_1"].canonical == _BYTES
    assert type(frozen["router_1"].canonical) is bytes


@pytest.mark.asyncio
async def test_a_definition_of_exactly_64_kib_is_accepted() -> None:
    pad = MAX_DEFINITION_BYTES - len(canonical({"x": ""}))
    at_limit = canonical({"x": "a" * pad})
    store = _Store()

    frozen = await resolve_prepared_definitions(store, {"router_1": store.put(at_limit)})

    assert len(at_limit) == MAX_DEFINITION_BYTES
    assert frozen["router_1"].canonical == at_limit


@pytest.mark.asyncio
async def test_no_reference_reads_nothing() -> None:
    store = _Store()

    assert dict(await resolve_prepared_definitions(store, {})) == {}
    assert store.reads == []


# --- refusals -----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_missing_denied_or_expired_definition_is_permanently_unavailable() -> None:
    store = _Store()
    reference = _ref(_BYTES)

    with pytest.raises(PreparedInputUnavailable) as caught:
        await resolve_prepared_definitions(store, {"router_1": reference})

    assert (caught.value.code, caught.value.permanent) == (INPUT_UNAVAILABLE, True)
    assert reference.removeprefix("sha256:") not in str(caught.value)
    assert "router_1" not in str(caught.value)


def _unsorted(value: dict[str, object]) -> bytes:
    return json.dumps(dict(reversed(list(value.items()))), separators=(",", ":")).encode()


_RAW_NON_ASCII = json.dumps(
    {"description": "caf\u00e9"}, ensure_ascii=False, separators=(",", ":")
).encode()

# (stored bytes, the bytes whose digest the reference names; None: the stored bytes themselves)
_INVALID: dict[str, tuple[bytes, bytes | None]] = {
    "digest_mismatch": (canonical(_OTHER), _BYTES),
    "not_utf8": (b"\xff" + _BYTES, None),
    "utf8_bom": (b"\xef\xbb\xbf" + _BYTES, None),
    "not_json": (_BYTES[:-1], None),
    "repeated_key": (b'{"a":1,"a":1}', None),
    "non_finite_number": (b'{"a":NaN}', None),
    "spaced_separators": (json.dumps(_D, sort_keys=True).encode(), None),
    "unsorted_keys": (_unsorted(_D), None),
    "raw_non_ascii": (_RAW_NON_ASCII, None),
    "trailing_newline": (_BYTES + b"\n", None),
    "over_64_kib": (canonical({"x": "a" * MAX_DEFINITION_BYTES}), None),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", sorted(_INVALID))
async def test_corrupt_bytes_a_wrong_codec_or_a_digest_mismatch_is_permanently_invalid(
    case: str,
) -> None:
    stored, under = _INVALID[case]
    store = _Store()
    reference = store.put(stored, under=under)

    with pytest.raises(PreparedInputInvalid) as caught:
        await resolve_prepared_definitions(store, {"router_1": reference})

    assert (caught.value.code, caught.value.permanent) == (INPUT_INVALID, True)
    assert reference.removeprefix("sha256:") not in str(caught.value)
    assert "router_1" not in str(caught.value)


@pytest.mark.asyncio
async def test_a_definition_the_codec_cannot_re_encode_is_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # WHY: a list nested 9,997 deep (3.12) or 9,998 deep (3.13), under 20 KB, strictly decodes,
    # but re-encoding it raises RecursionError; that is corrupt content, never a crash of the read.
    def too_deep(value: object) -> bytes:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(router_prepared_input, "canonical", too_deep)
    store = _Store()

    with pytest.raises(PreparedInputInvalid):
        await resolve_prepared_definitions(store, {"router_1": store.put(_BYTES)})


@pytest.mark.asyncio
async def test_a_refusal_of_one_binding_freezes_nothing() -> None:
    store = _Store()
    good, bad = store.put(_BYTES), store.put(_BYTES + b"\n")

    with pytest.raises(PreparedInputInvalid):
        await resolve_prepared_definitions(store, {"router_1": good, "router_2": bad})


_HEX = hashlib.sha256(_BYTES).hexdigest()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reference",
    [
        "",
        "sha256:",
        _HEX,
        f"sha256:{_HEX.upper()}",
        f"SHA256:{_HEX}",
        f"sha256:{_HEX[:-1]}",
        f"sha256:{_HEX}0",
        f"sha256:{_HEX}\n",
        f"sha512:{_HEX}",
    ],
    ids=[
        "empty",
        "bare_prefix",
        "no_prefix",
        "upper",
        "upper_prefix",
        "short",
        "long",
        "nl",
        "algo",
    ],
)
async def test_a_malformed_reference_is_refused_before_any_read(reference: str) -> None:
    store = _Store()

    # WHY a good reference beside it: the whole set is checked before the first read.
    with pytest.raises(ValueError, match="sha256"):
        await resolve_prepared_definitions(
            store, {"router_1": store.put(_BYTES), "router_2": reference}
        )

    assert store.reads == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "root",
    [None, [], 123, True, "What is 2+2?", [_D]],
    ids=["null", "array", "number", "boolean", "string", "array_of_d"],
)
async def test_a_root_that_is_not_a_json_object_is_permanently_invalid(root: object) -> None:
    # WHY: `D` is the C2 definition, a JSON object; canonical bytes of any other root are corrupt.
    store = _Store()

    with pytest.raises(PreparedInputInvalid) as caught:
        await resolve_prepared_definitions(store, {"router_1": store.put(canonical(root))})

    assert (caught.value.code, caught.value.permanent) == (INPUT_INVALID, True)


class _ChangingStore(_Store):
    """A store that replaces or removes the caller's reference while its read waits."""

    def __init__(self, references: dict[str, str]) -> None:
        super().__init__()
        self.references, self.new = references, ""

    async def read(self, kind: InputKind, sha256: str) -> bytes | None:
        if self.new:
            self.references["router_1"] = self.new
        else:
            del self.references["router_1"]
        return await super().read(kind, sha256)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["replaced", "removed"])
async def test_a_reference_changed_mid_read_never_reaches_the_entry(change: str) -> None:
    references: dict[str, str] = {}
    store = _ChangingStore(references)
    references["router_1"] = store.put(_BYTES)
    store.new = store.put(canonical(_OTHER)) if change == "replaced" else ""

    frozen = await resolve_prepared_definitions(store, references)

    assert frozen["router_1"] == PreparedDefinition(
        binding="router_1", sha256=_ref(_BYTES), canonical=_BYTES, revision=definition_revision(_D)
    )


# --- outage -------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_store_outage_propagates_as_itself_and_is_not_permanent() -> None:
    outage = PreparedInputOutage()
    store = _Store(fault=outage)

    with pytest.raises(PreparedInputOutage) as caught:
        await resolve_prepared_definitions(store, {"router_1": _ref(_BYTES)})

    assert caught.value is outage
    assert (caught.value.code, caught.value.permanent) == (INPUT_UNAVAILABLE, False)


@pytest.mark.asyncio
async def test_a_foreign_reader_failure_is_not_reclassified() -> None:
    # WHY: only the adapter knows an outage from a defect; the resolver never guesses a code.
    store = _Store(fault=KeyError("adapter defect"))

    with pytest.raises(KeyError):
        await resolve_prepared_definitions(store, {"router_1": _ref(_BYTES)})


def test_the_fake_store_is_a_reader() -> None:
    reader: router_prepared_input.PreparedInputReader = _Store()
    assert isinstance(reader, _Store)
