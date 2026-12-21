"""The one binding vocabulary for attributed operations; lock-step with the Engine (OME-1289)."""

import re

# C15: a Router's JOIN `router_N` is an operation; its ADMIT, DECIDE and block names are not.
# INVARIANT (C15): `router_N` is one-based ASCII, as the Router readers read it; the older
# alternatives keep their grammar.
# OME-2183: the similarity call `similarity_N` is an operation too (contracts C1).
_BODY = r"(?:(?:model|synthesis|judge|writer|gate|selector|similarity)_\d+|router_[1-9][0-9]*)"
# E4c: a reference ends at a word boundary, so a Gate helper name such as `$gate_3_after` or
# `$gate_3_decide` never decodes as the operation `gate_3` (branch-core BC-15).
REFERENCE_END = r"(?![A-Za-z0-9_])"
# INVARIANT: byte-identical to apps/screamingface-engine/.../benchmarks/operation_outputs.py
# `_BINDING` and to the "pattern" of the tests' combine_contract/binding_names.json
# (tests/unit/test_binding_pattern_conformance.py binds all three).
OPERATION_BINDING_PATTERN = rf"^{_BODY}$"
OPERATION_BINDING = re.compile(OPERATION_BINDING_PATTERN)
OPERATION_REFERENCE = re.compile(rf"\$({_BODY}){REFERENCE_END}")
# E4c: a Gate block name as a pattern part; no group, so a larger pattern's findall is unchanged.
GATE_BLOCK_NAME = r"gate_\d+_block"
# PD38 (SyftHub route, unit U9): a source call is named source_N. CLIENT-ONLY: it is not an
# operation binding of the Engine's combine contract (OPERATION_BINDING stays byte-identical to
# the Engine and to binding_names.json), so it joins only the topology and reference readers.
# INVARIANT: one-based ASCII, as the compiler counts it (the Router rule of C15).
SOURCE_BINDING_NAME = r"source_[1-9][0-9]*"
SOURCE_BINDING = re.compile(SOURCE_BINDING_NAME, re.ASCII)
# A corrective loop nests its whole gated chain as one inner expression bound under
# loop_candidate (OME-796), a Gate its DECIDE/OPEN/JOIN chain under gate_N_block (E4c), and a
# source call is source_N (PD38); everything else stays an operation binding.
TOPOLOGY_BINDING = re.compile(rf"{_BODY}|loop_candidate|{GATE_BLOCK_NAME}|{SOURCE_BINDING_NAME}")
# The candidate's result: one model call, a combine call, a corrective loop or a Gate block.
FINAL_BINDING = re.compile(rf"\$(model_\d+|synthesis_\d+|loop_candidate|{GATE_BLOCK_NAME})")
# A reducer node is a combine call, and every combine call takes the next synthesis_N.
SYNTHESIS_BINDING = re.compile(r"synthesis_\d+")
# E4c: a Gate binds its DECIDE/OPEN/JOIN chain as gate_N_block; its JOIN call is gate_N.
GATE_BLOCK = re.compile(r"gate_(\d+)_block")


def gate_join(name: str) -> str:
    """A Gate block binding names its JOIN call ``gate_N``; any other name is itself."""

    block = GATE_BLOCK.fullmatch(name)
    return f"gate_{block.group(1)}" if block else name


# C15: a Router binds its ADMIT/DECIDE/OPEN/JOIN block as router_N_block; its JOIN call is router_N.
ROUTER_BLOCK = re.compile(r"router_([1-9][0-9]*)_block", re.ASCII)


def block_join(name: str) -> str:
    """The JOIN call a Gate or Router block names (``gate_N``, ``router_N``); else the name."""

    block = ROUTER_BLOCK.fullmatch(name)
    return f"router_{block.group(1)}" if block else gate_join(name)


# The model/combine call param that names the call for attribution (never forwarded by the Engine).
# Every attributed combine, judge and writer call carries it FIRST; a user param cannot use it.
OPERATION_BINDING_PARAM = "binding"

__all__: list[str] = []
