#!/usr/bin/env python3
"""LAYERING gate for apps/screamingface-engine.

One image ships two modes, and the whole point of that shape is a rule about what may reach what:

    url4.streaming              packages/url4   CONCEPTS ONLY — the wire protocol and the abstract
        ^          ^                            classes over it. No broker, no framework.
        |          |
    control plane   run mode                    Every concrete implementation, in the half that
    (serve)         (run)                       runs it — and the two halves stay disjoint.
        ^
        |
    worker (OME-1089)                           The third mode: claims runs from the queue and
                                                forks the run as a child process. It may import
                                                the serving half and `runner_queue`; it must
                                                import NOTHING from the run half.

  Control plane: app · rest · ws · auth · catalog · connections · config · metrics · ops · reaper
                 unclaimed · lost_runs · schemas · adapters.factory  (FastAPI, uvicorn)
                 · runs  (the Run registry, OME-1785)
  Run mode:      runner.executor (the url4 engine) · runner.main
  Worker:        worker (the claim loop, the supervisor, the exec wrapper)

  World (prd/01): world — importable by BOTH halves, importing NEITHER. One exception, one
                  direction: the run half may not import `world.serving` (the F4 composition
                  helper) — it compiles the App's route table and imports Starlette, which no
                  Job's cold start should pay for. The serving half imports it freely.
  Shared leaves:  job_env · subjects · adapters.jetstream · request_scope · candidate_scope ·
                  model_outcomes · observations · chat (the records, wire models, recipe check
                  and views of POST /v1/chat/completions) — importable by BOTH, importing NEITHER.
  Combine core:   combine — a shared leaf with a hexagonal rule inside it (OME-1289 E4a). Its core
                  defines the ports and runs specs and never imports a plugin or the wiring module
                  (`combine/builtins.py`); a plugin (`combine/operators/*`) imports only the
                  ports and the pure standard library (no I/O, clock, randomness, environment or
                  logging module).
                  Nothing under `combine/` imports url4; the route adapter is `world/combine.py`.
  Run registry:   runs (OME-1785, E5 P1 spec §9). A design
                  constraint: every database write goes through the App, so the runners stay free
                  to run anywhere. The registry is control plane, the worker may not import it
                  either, and only the registry imports the database stack.

WHY this rule outlived the package split it was born in: it used to be proved structurally — the
two halves were separate distributions with separate images, so a cross-import could not even be
installed. They are one distribution now, one venv, one image. Nothing at runtime stops the run
mode from importing FastAPI or the kubernetes client, and an accidental import type-checks, tests
green, and erodes the design silently. This gate is what replaces the structure that used to
prove it.

What it buys concretely: a Kubernetes Job's cold start stays the engine + httpx + nats-py, which
is what the separate slim runner image used to guarantee by construction. The serving half
likewise never runs an ENSEMBLE in-process. That wording is a DELIBERATE, RECORDED narrowing of
the old whole-expression rule, not an exemption: the control plane still never evaluates an
arbitrary expression, but it MAY import the shared `world` package and serve a direct mount from
one node (unit 3). The recorded change is
apps/screamingface-engine/docs/plans/prd/01-foundation-world-module.md — read it before widening
this rule again.

SCOPE NOTE: the wire contract lives inside the url4 engine distribution (`url4.streaming`), so
importing it loads the engine as well. That much is unenforceable by construction; what is
enforced is the split between the two halves of `screamingface_engine`.

Run:  python3 .claude/scripts/check_layering.py
Exit: 0 clean · 1 a rule was violated · 2 structural error (the source tree is missing).
"""

from __future__ import annotations

import ast
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
SRC = ROOT / "apps/screamingface-engine/src/screamingface_engine"

# Submodules of `screamingface_engine` that belong to each mode. Anything not named in any of
# them — `job_env`, `subjects`, `adapters.jetstream`, `testing` — is a shared leaf both halves may
# import.
CONTROL_PLANE = {
    "app",
    "auth",
    "catalog",
    "cli",
    # WHY named (OME-1311): the community-cache proxy is a serving-process adapter over the
    # gateway; left unlisted it would be a shared leaf a Runner Job could import, and could
    # not reuse `connections.port.Caller`.
    "community_cache",
    "connections",
    "config",
    "local",
    "metrics",
    "ops",
    # WHY named here rather than left unlisted (OME-890): an unlisted top-level module is a
    # SHARED LEAF by this gate's own definition, importable by both halves — which would let a
    # Runner Job import the control plane's orphan reaper. It watches WS subscriber counts and
    # calls the job runner from the serving process; it belongs to the control plane.
    "reaper",
    # WHY named for the same reason as `reaper`: the unclaimed-run warner polls WS subscribers
    # and sends notices from the serving process; left unlisted it would be a shared leaf.
    "unclaimed",
    # WHY named for the same reason as `reaper` (OME-2058): the lost-run sweep fails runs from
    # the serving process; left unlisted it would be a shared leaf a Runner Job could import.
    "lost_runs",
    # WHY named for the same reason as `reaper`: the runner-demand sampler reads every bucket's
    # queue consumer from the serving process and serves `/runner-demand` to the KEDA scaler; left
    # unlisted it would be a shared leaf a Runner Job could import.
    "runner_demand",
    "rest",
    "schemas",
    "ws",
    "adapters.factory",
    # WHY named (OME-1785): the Run registry is the App's; see RUN_REGISTRY below.
    "runs",
    # WHY named (E5 P2, OME-1837): what the start route and the Engine's driver share to start
    # and to stop a run. Left unlisted they would be shared leaves a runner could import.
    "scheduling",
    "stopping",
}
# The Run registry (OME-1785, E5 P1 spec §9). INVARIANT: every database write goes through the
# App, so nothing the runners execute holds a database connection. As control plane it is closed
# to the run mode and every shared leaf; the worker, which may import the serving half, is barred
# by its own rule below; and only these modules import the database stack (DATABASE_STACK).
RUN_REGISTRY = {"runs"}
DATABASE_STACK = {"tortoise", "asyncpg", "aiosqlite"}
RUN_MODE = {"runner"}
WORKER_MODE = {"worker"}
# The shared world builder (prd/01 F1): importable by the control plane AND the run mode, importing
# NEITHER. It is not a shared leaf because the dependency arrow is one-way — the world imports
# shared leaves such as `job_env`, so a shared leaf importing the world would close a cycle.
WORLD = {"world"}

# The combine framework (OME-1289 E4a, contracts.md K5): a SHARED LEAF with a hexagonal rule
# inside it. Its core — every module under combine/ except the wiring module and the plugin
# subtree — defines the ports and runs specs. The core never imports a plugin or the module that
# lists them; a plugin imports only the ports (plus the stdlib).
COMBINE_CORE = "combine"
COMBINE_WIRING = "combine/builtins.py"
COMBINE_PLUGINS = "combine/operators"
COMBINE_CORE_FORBIDDEN = {"combine.operators", "combine.builtins"}
COMBINE_PLUGIN_ALLOWED = {"combine", "combine.ports", "combine.operators"}
# The whole combine package (core AND plugins) is pure: it never imports the url4 engine. The
# route adapter lives in `world/combine.py`, the engine-importing half (test_url4_executor.py
# polices the same boundary for every other module).
COMBINE_FORBIDDEN_ROOTS = {"url4"}
# A plugin is a pure function of its arguments (ports.py INVARIANT): no I/O, no clock, no
# randomness, no environment, no concurrency, no logging. Top-level module names; the standard
# library's pure helpers (re, decimal, json, collections, types, ...) stay allowed.
COMBINE_PLUGIN_DENY = {
    "socket", "ssl", "http", "urllib", "httpx", "requests", "subprocess", "os", "sys", "time",
    "datetime", "random", "secrets", "uuid", "asyncio", "threading", "multiprocessing",
    "concurrent", "io", "pathlib", "shutil", "tempfile", "logging",
}  # fmt: skip

# The one third-party module a plugin may import (a plugin otherwise gets only the stdlib and the
# ports). WHY re2: linear-time regex for regex@1, so no author-written pattern can freeze a worker
# (OME-1289 user decision). The core imports it nowhere; only a plugin does.
COMBINE_PLUGIN_THIRD_PARTY = frozenset({"re2"})

# (subtree under screamingface_engine/, forbidden screamingface_engine submodules, why)
RULES: list[tuple[str, set[str], str]] = [
    (
        "runner",
        CONTROL_PLANE,
        "the run mode is the data plane; a Job must not load the serving half (FastAPI, uvicorn, "
        "the kubernetes client) it will never call",
    ),
    (
        "runner",
        {"world.serving"},
        "world.serving composes a SERVING world — Starlette route compilation against the App's "
        "route table (prd/02 F4) — and no Job ever composes one. Everything else in `world` is the "
        "run mode's to import; this one module would drag Starlette back into a Job's cold start, "
        "which is exactly what rule 1 above keeps out",
    ),
    (
        "",  # every control-plane module, listed below
        RUN_MODE,
        "the control plane never runs an ENSEMBLE in-process: it schedules runs and reads their "
        "log over NATS, so it must not reach into the engine-bearing half. This narrower wording "
        "is a deliberate, recorded change of rule (prd/01-foundation-world-module.md), not an "
        "exemption — the control plane may import screamingface_engine.world and serve a direct "
        "mount from one node. `local.py` (declared in `_EXEMPT` below) is the sole control-plane "
        "module that also evaluates an arbitrary expression, serving `/v1?q=` in-process for "
        "`serve --local`; every other control-plane module still does not",
    ),
    (
        "world",
        CONTROL_PLANE | RUN_MODE | WORKER_MODE,
        "the world is the foundation BOTH halves build over; importing a caller would invert the "
        "dependency arrow and re-create the coupling F1 exists to remove",
    ),
    (
        "",  # every control-plane module, listed below
        WORKER_MODE,
        "the control plane never spawns runs itself — only the worker does, so it must not "
        "reach into the worker's subprocess-spawning/RLIMIT_AS-bearing half; the dependency "
        "arrow is one-way (worker → serving half), and this rule checks the direction the "
        "other three forgot",
    ),
    (
        "worker",
        RUN_MODE,
        "the worker spawns the run as a child process; it never imports it — the run half stays "
        "a separate crash domain, and the worker's import graph stays the serving half's plus "
        "the queue",
    ),
    (
        "worker",
        RUN_REGISTRY,
        "every database write goes through the App (OME-1785, E5 P1 spec §9): a worker reports a "
        "Candidate's outcome on the outcome stream and never imports the Run registry",
    ),
]

# Modules that were DELETED (uniform executor PRD 05, DC-D2): the node tier and the App's
# forwarder to it. No module may import them again — not even an exempt one — so this rule
# walks every file. Mount calls run as direct runs on the worker pool now.
REMOVED: dict[str, str] = {
    "world.node_tier": "the node tier was removed (uniform executor PRD 05)",
    "rest.forwarder": "the App's forwarder to the node tier was removed (uniform executor PRD 05)",
}

# INVARIANT (FX-70): an exemption is a PATH relative to the package root (`SRC`), never a bare
# file name. Matching on the name exempted every `local.py`/`cli.py` at any depth — a future
# `world/local.py` would have skipped every rule in silence. See `_is_exempt`.
_EXEMPT = {
    # WHY: `cli` is the composition root for BOTH modes — dispatching to them is its entire job.
    # It imports each lazily, inside the branch that runs it, so neither mode pays for the other.
    "cli.py",
    # WHY: `local` FUSES both modes on purpose — one process that serves the control plane AND
    # executes runs on it (`screamingface-engine serve --local`). It is the single declared exception to the
    # disjointness rule, and it is listed in CONTROL_PLANE above so that being exempt is a visible
    # decision rather than an accident of not being scanned. It too imports the run mode lazily,
    # inside `create_local_app`, so a deployed App never pays for the engine.
    "local.py",
}


def _is_exempt(path: pathlib.Path) -> bool:
    """Whether ``path`` is one of the declared exemptions, compared by its path under ``SRC``."""
    return path.relative_to(SRC).as_posix() in _EXEMPT


def _package_of(path: pathlib.Path) -> list[str]:
    """The dotted package a module lives in, as parts: `rest/routes.py` -> [screamingface_engine, rest]."""
    return ["screamingface_engine", *path.relative_to(SRC).parent.parts]


def imported_screamingface_engine_submodules(path: pathlib.Path) -> set[str]:
    """`screamingface_engine.X` / `screamingface_engine.X.Y` names imported by ``path``, as {"X", "X.Y"}.

    Includes function-local imports, which are exactly how a boundary violation likes to hide,
    TYPE_CHECKING-only ones, which are erased at runtime but still describe the boundary, and
    RELATIVE imports, which resolve to the same modules and were previously skipped outright —
    appending `from ..runner.executor import Url4Executor` to a control-plane module passed this
    check cleanly.

    Out of reach by construction: `importlib.import_module(name)` and `__import__` with a computed
    name. A determined violation can still hide there; every ordinary one is caught.
    """
    found: set[str] = set()

    def record(module: str | None) -> None:
        if not module or not module.startswith("screamingface_engine"):
            return
        parts = module.split(".")[1:]  # drop the "screamingface_engine" root
        if parts:
            found.add(parts[0])
            if len(parts) > 1:
                found.add(f"{parts[0]}.{parts[1]}")

    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                record(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                module = node.module
            else:
                # Relative: level 1 is this module's own package, each extra level walks up one.
                package = _package_of(path)
                base = package[: len(package) - (node.level - 1)]
                if not base or base[0] != "screamingface_engine":
                    continue
                module = ".".join([*base, node.module] if node.module else base)
            record(module)
            # WHY every imported NAME, not only the root package's: `from screamingface_engine.world
            # import serving` imports the submodule `world.serving` by name. Reading the module
            # path alone recorded `world` and let a two-part rule (`world.serving`,
            # `adapters.factory`) be passed by moving one segment into the name (FX-94).
            # AIDEV-NOTE: a name that is NOT a submodule records `pkg.name` too, so a function
            # named like a forbidden submodule (`serving` in `world/__init__`) would be flagged —
            # the safe direction for a boundary gate.
            for alias in node.names:
                record(f"{module}.{alias.name}")
    return found


def imported_top_level_modules(path: pathlib.Path) -> set[str]:
    """The top-level names of every absolute import in ``path`` (``os.path`` -> ``os``,
    ``from urllib.parse import x`` -> ``urllib``). Relative imports stay in the engine, so they
    belong to `imported_screamingface_engine_submodules`, not here."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module.split(".")[0])
    return found


def python_files(root: pathlib.Path) -> list[pathlib.Path]:
    return sorted(p for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def files_for(subtree: str) -> list[pathlib.Path]:
    """The files a rule applies to: one subtree, or every control-plane module when unnamed."""
    if subtree:
        return python_files(SRC / subtree)
    paths: list[pathlib.Path] = []
    for name in sorted(CONTROL_PLANE):
        target = SRC / name.replace(".", "/")
        if target.is_dir():
            paths.extend(python_files(target))
        elif target.with_suffix(".py").is_file():
            paths.append(target.with_suffix(".py"))
    return paths


def _half_of(path: pathlib.Path) -> str | None:
    """Which half a module belongs to: "control-plane", "run-mode", "worker-mode", or None for a
    shared leaf."""
    parts = path.relative_to(SRC).with_suffix("").parts
    if not parts:
        return None
    top, two = parts[0], ".".join(parts[:2])
    if top in RUN_MODE:
        return "run-mode"
    if top in WORKER_MODE:
        return "worker-mode"
    if top in WORLD:
        return "world"
    if top in CONTROL_PLANE or two in CONTROL_PLANE:
        return "control-plane"
    return None


def shared_leaf_files() -> list[pathlib.Path]:
    """Every module belonging to NO mode — `job_env`, `subjects`, `adapters.jetstream`,
    `adapters.memory`, `adapters.inprocess`, `testing` — and NOT the world.

    These were scanned by no rule at all: rule 1 walks `runner/` and rule 2 walks the named
    control-plane modules, so a cross-half import added to `adapters/memory.py` passed cleanly —
    and because `local` and `testing` import that module, it would have dragged the engine into
    the serving half through a file the gate never opened.
    """
    return [p for p in python_files(SRC) if _half_of(p) is None]


def combine_files() -> tuple[list[pathlib.Path], list[pathlib.Path]]:
    """The combine (core files, plugin files); both empty when the tree has no `combine/`."""
    root = SRC / COMBINE_CORE
    if not root.is_dir():
        return [], []
    plugins_root = SRC / COMBINE_PLUGINS
    wiring = SRC / COMBINE_WIRING
    files = python_files(root)
    plugins = [p for p in files if p.is_relative_to(plugins_root)]
    core = [p for p in files if p not in plugins and p != wiring]
    return core, plugins


def _third_party(modules: set[str]) -> set[str]:
    """The imported top-level names that are neither stdlib, the engine itself, nor allowed."""
    known = sys.stdlib_module_names | {"screamingface_engine", "__future__"}
    return modules - known - COMBINE_PLUGIN_THIRD_PARTY - COMBINE_FORBIDDEN_ROOTS


def check_combine() -> list[str]:
    """The hexagonal rule inside `combine/`: the core never imports a plugin or the wiring, a
    plugin imports only the ports (and its sibling plugins) and no I/O or nondeterminism module,
    and nothing under `combine/` imports the url4 engine."""
    core, plugins = combine_files()
    core_why = (
        "the combine core defines the ports and runs specs; it never imports a plugin, nor the "
        "wiring module (combine/builtins.py) that lists them. Wiring is the one place that "
        "names plugins, at composition time"
    )
    plugin_why = (
        "a combine plugin imports only combine.ports (plus the standard library): "
        "the ports are the one meeting point, and importing the core or any other part of the "
        "engine couples a pure operator to the machinery that runs it"
    )
    deny_why = (
        "a combine plugin is a pure function of its arguments: no I/O, clock, randomness, "
        "environment, concurrency or logging. Return a value; the core does the rest"
    )
    url4_why = (
        "the combine package is pure and imports no url4 module; the route adapter lives in "
        "world/combine.py, the engine-importing half"
    )
    third_party_why = (
        "a combine plugin imports the standard library and the ports only, plus re2 (the "
        "linear-time regex engine of regex@1); any other third-party module couples a pure "
        "operator to a dependency the core does not vouch for"
    )
    re2_core_why = (
        "only a combine plugin may import re2; the core stays free of the regex engine"
    )
    offenders: list[str] = []

    def report(path: pathlib.Path, module: str, why: str) -> None:
        offenders.append(f"  {path.relative_to(ROOT)}: imports {module}\n      {why}")

    for path in core:
        found = imported_screamingface_engine_submodules(path)
        for module in sorted(found & COMBINE_CORE_FORBIDDEN):
            report(path, f"screamingface_engine.{module}", core_why)
        for module in sorted(
            imported_top_level_modules(path) & COMBINE_PLUGIN_THIRD_PARTY
        ):
            report(path, module, re2_core_why)
    for path in plugins:
        found = imported_screamingface_engine_submodules(path)
        for module in sorted(found - COMBINE_PLUGIN_ALLOWED):
            report(path, f"screamingface_engine.{module}", plugin_why)
        for module in sorted(imported_top_level_modules(path) & COMBINE_PLUGIN_DENY):
            report(path, module, deny_why)
        for module in sorted(_third_party(imported_top_level_modules(path))):
            report(path, module, third_party_why)
    combine_root = SRC / COMBINE_CORE
    if combine_root.is_dir():
        for path in python_files(combine_root):
            for module in sorted(
                imported_top_level_modules(path) & COMBINE_FORBIDDEN_ROOTS
            ):
                report(path, module, url4_why)
    return offenders


def _owns_the_database(path: pathlib.Path) -> bool:
    """Whether ``path`` is part of the Run registry (`runs/`)."""
    return path.relative_to(SRC).parts[0] in RUN_REGISTRY


def check_database_stack() -> list[str]:
    """Only the Run registry imports the database stack — exempt modules included.

    WHY every file, `local.py` and `cli.py` too: an exemption lifts the half-disjointness rules,
    not this one; `local.py` reaches the registry through its port like the rest of the App.
    """
    why = (
        "the database stack belongs to the Run registry alone (runs/): every database "
        "write goes through the App "
        "(OME-1785, E5 P1 spec §9), and the rest of it uses the RunRegistry port"
    )
    return [
        f"  {path.relative_to(ROOT)}: imports {module}\n      {why}"
        for path in python_files(SRC)
        if not _owns_the_database(path)
        for module in sorted(imported_top_level_modules(path) & DATABASE_STACK)
    ]


def check_layers() -> list[str]:
    if not SRC.is_dir():
        print(f"ERROR: source tree missing: {SRC}", file=sys.stderr)
        sys.exit(2)
    offenders: list[str] = []
    for subtree, forbidden, why in RULES:
        for path in files_for(subtree):
            if _is_exempt(path):
                continue
            for module in sorted(
                imported_screamingface_engine_submodules(path) & forbidden
            ):
                offenders.append(
                    f"  {path.relative_to(ROOT)}: imports screamingface_engine.{module}\n      {why}"
                )
    # A shared leaf is shared precisely BECAUSE it depends on neither half; one that reaches into
    # either stops being a leaf and silently couples every importer to that half.
    shared_why = (
        "a shared leaf is importable by BOTH halves, so importing either a mode or the world "
        "couples every module that depends on it to that dependency — and importing the world "
        "closes a cycle, because the world already imports shared leaves such as job_env. Move "
        "it into the half that needs it, or lift what both need into url4.streaming"
    )
    for path in shared_leaf_files():
        if _is_exempt(path):
            continue
        for module in sorted(
            imported_screamingface_engine_submodules(path)
            & (CONTROL_PLANE | RUN_MODE | WORLD)
        ):
            offenders.append(
                f"  {path.relative_to(ROOT)}: imports screamingface_engine.{module}\n      {shared_why}"
            )
    for path in python_files(SRC):
        for module in sorted(
            imported_screamingface_engine_submodules(path) & REMOVED.keys()
        ):
            offenders.append(
                f"  {path.relative_to(ROOT)}: imports screamingface_engine.{module}\n"
                f"      {REMOVED[module]}; mount calls run as direct runs (rest.mounts)"
            )
    offenders.extend(check_combine())
    offenders.extend(check_database_stack())
    return offenders


def main() -> int:
    offenders = check_layers()
    if offenders:
        print("LAYERING VIOLATIONS:")
        print("\n".join(offenders))
        print(
            "\nMoving the code is the fix — never the gate. If it is a concept (a protocol, an "
            "abstract class, or pure logic over them) it belongs in url4.streaming; if BOTH modes "
            "need it and it names this app's own vocabulary, it is a shared leaf beside job_env "
            "and subjects; otherwise it belongs in the half that runs it."
        )
        return 1
    print(
        "LAYERING OK: screamingface_engine.runner, the worker, the world, and the control plane "
        "stay disjoint."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
