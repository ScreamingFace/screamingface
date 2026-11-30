from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from types import FrameType
from typing import Any, Protocol

from screamingface._runtime import engine_env
from screamingface._runtime.bootstrap import (
    enable_local_providers,
    neutralise_litellm_debug,
    pin_litellm_redaction,
    scoreboard_seed_json,
)
from screamingface._runtime.config import RuntimeConfig, scoreboard_assets
from screamingface._runtime.runtime_logging import log_service
from screamingface._runtime.source import (
    RuntimeSource,
    activate,
    resolve_source,
    verify_live_modules,
)

STARTUP_TIMEOUT_SECONDS = 90.0


@dataclass(frozen=True, slots=True)
class _Child:
    """One service this supervisor runs as a child process and relays into the runtime log."""

    name: str
    process: subprocess.Popen[bytes]
    port: int


class Server(Protocol):
    started: bool
    should_exit: bool

    async def serve(self) -> None: ...


class _SecretView(Protocol):
    def get_secret_value(self) -> str: ...


class _GatewayConfigView(Protocol):
    """The two gateway settings an operator must see at boot (OME-1169)."""

    # WHY properties, not attributes: a mutable protocol attribute is invariant, which
    # would reject the concrete pydantic Settings class; the summary only reads.
    @property
    def database_url(self) -> _SecretView: ...
    @property
    def request_cache_enabled(self) -> bool: ...


def _redact_database_url(url: str) -> str:
    """Strip userinfo from a database URL so the banner can never print credentials."""
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(url)
    if "@" not in parts.netloc:
        return url
    host: str = parts.netloc.rsplit("@", 1)[1]
    return urlunsplit((parts.scheme, f"***@{host}", parts.path, parts.query, parts.fragment))


def _gateway_config_summary(settings: _GatewayConfigView) -> dict[str, str]:
    """Project the constructed gateway settings into the operator-facing banner fields.

    WHY sourced from the settings object and not the shell (OME-1169): during the OME-1098
    recordings a spawned child verifiably lacked the exported AIGW_REQUEST_CACHE_* flags —
    only the object the gateway was actually constructed with tells the truth.
    """
    return {
        "database_url": _redact_database_url(settings.database_url.get_secret_value()),
        "request_cache": "on" if settings.request_cache_enabled else "off",
    }


# The modules ONLY the "runtime" extra provides AND the local boot path reaches before it
# can serve: the gateway app (fastapi, litellm, pydantic_settings, tortoise, bcrypt,
# cryptography), its sqlite database (aiosqlite), the Engine app (prometheus_client for
# metrics), and the servers (uvicorn).
#
# WHY probed with find_spec and not imported: the check must stay fast (importing litellm
# alone costs seconds) and must run in CI, which installs no runtime extra.
#
# WHY a fixed list and not "import the vendored apps": the vendored aigateway, scoreboard,
# and screamingface_engine packages import nothing heavy, so importing them proves nothing
# about the extra — the Colab gap (OME-1036). Fresh Colab preinstalls uvicorn and fastapi
# (gradio needs them) but not tortoise, so the old five-import guard passed on a plain
# install and the stack died inside the child with a raw ModuleNotFoundError. Keep this
# tuple in step with the "runtime" extra in pyproject.toml.
_RUNTIME_ONLY_MODULES: tuple[str, ...] = (
    "aiosqlite",
    "bcrypt",
    "cryptography",
    "fastapi",
    "litellm",
    "prometheus_client",
    "pydantic_settings",
    "tortoise",
    "uvicorn",
)


def _missing_runtime_modules(
    names: Sequence[str], find_spec: Callable[[str], Any] = importlib.util.find_spec
) -> tuple[str, ...]:
    """The probed names that are not importable, in probe order.

    ``find_spec`` is a parameter so tests can simulate a host without the extra; the
    default locates a module WITHOUT executing it.
    """
    missing: list[str] = []
    for name in names:
        try:
            located = find_spec(name)
        except (ImportError, ValueError):
            # find_spec raises for a broken parent package or an invalid name; either way
            # this module is not usable, which is the answer the caller needs.
            located = None
        if located is None:
            missing.append(name)
    return tuple(missing)


def require_runtime_extra() -> RuntimeSource:
    # INVARIANT (OME-1001): the runtime source activates before ANY runtime app
    # import — in a checkout, the live apps/ code must shadow the stale build-time
    # copies a dev venv carries in site-packages.
    source = resolve_source(os.environ)
    activate(source)
    # WHY before `enable_local_providers` (which mutates os.environ): a refused boot must
    # leave no trace beyond the error, and find_spec imports nothing, so nothing about the
    # provider defaults matters to the probe (OME-1036).
    missing = _missing_runtime_modules(_RUNTIME_ONLY_MODULES)
    if missing:
        raise RuntimeError(
            f"Local runtime dependencies are missing: {', '.join(missing)}. "
            'Install "screamingface[runtime]".'
        )
    # Configure provider discovery before importing URL4 Cloud: its compiled model world may load
    # AI Gateway plugins, whose module-level instances capture provider settings at import time.
    enable_local_providers(os.environ)
    # INVARIANT (OME-1050): before ANY app import. litellm binds its handler level when it is
    # imported, and the gateway import pulls it in.
    neutralise_litellm_debug(os.environ)
    try:
        import aigateway
        import scoreboard
        import screamingface_engine
        import url4
        import uvicorn  # pyright: ignore[reportMissingImports]  # noqa: F401
    except ImportError as exc:
        raise RuntimeError(
            'Local runtime dependencies are missing. Install "screamingface[runtime]".'
        ) from exc
    verify_live_modules(
        source,
        {
            "aigateway": aigateway,
            "scoreboard": scoreboard,
            "screamingface_engine": screamingface_engine,
            "url4": url4,
        },
    )
    return source


async def run(
    config: RuntimeConfig,
    shutdown_event: threading.Event | None = None,
    publish_config: Callable[[dict[str, str]], None] | None = None,
) -> None:
    source = require_runtime_extra()
    # WHY in `run` and not in `require_runtime_extra`: importing litellm costs seconds, and
    # `up`, `status` and `doctor` also call the guard. Only this process serves model calls.
    pin_litellm_redaction()
    # WHY logged at boot: whether a stack serves the live checkout or the installed
    # package decides what a benchmark actually tests — it must be auditable in the
    # runtime log (OME-1001).
    print(f"runtime source: {source.describe()}", flush=True)
    config.data_dir.mkdir(parents=True, exist_ok=True)
    await _migrate(config)
    gateway, engine, gateway_config = _build_apps(config)
    # WHY printed AND published (OME-1169): the log line makes the effective config
    # auditable next to the run it governed; publishing into the state record is what
    # lets the parent `up` (and a later adopting `up`) print it in the ready banner.
    print(
        f"gateway config: db={gateway_config['database_url']} · "
        f"request_cache={gateway_config['request_cache']}",
        flush=True,
    )
    if publish_config is not None:
        publish_config(gateway_config)
    servers: list[Server] = [_server(gateway, config.gateway_port, "AI Gateway")]
    children: list[_Child] = []
    if engine is not None:
        servers.append(_server(engine, config.engine_port, "Engine"))
    else:
        # FEATURE (OME-1620): the Engine runs from its own environment, as a child of this
        # process, relayed into the same runtime log under its own service tag.
        print(f"engine env: {engine_env.describe(config.engine_python)}", flush=True)
        children.append(_Child("engine", _start_engine_child(config), config.engine_port))
    if getattr(sys, "frozen", False):
        scoreboard_command = [
            sys.executable,
            "--data-dir",
            str(config.data_dir),
            "--scoreboard-child",
            "--scoreboard-port",
            str(config.scoreboard_port),
        ]
    else:
        scoreboard_command = [
            sys.executable,
            "-m",
            "screamingface._runtime.cli",
            "--data-dir",
            str(config.data_dir),
            "_scoreboard",
            "--scoreboard-port",
            str(config.scoreboard_port),
        ]
    if engine is None:
        # WHY: with the Engine in another process the board cannot import its registry; it
        # reads the catalogue over HTTP, as the hosted board does — so it starts only once the
        # Engine answers (see `_supervise`).
        scoreboard_command += [
            "--engine-port",
            str(config.engine_port),
            "--seed-from-engine",
        ]

    def start_scoreboard() -> _Child:
        process = subprocess.Popen(
            scoreboard_command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        return _Child("scoreboard", process, config.scoreboard_port)

    await _supervise(
        tuple(servers),
        children=tuple(children),
        start_scoreboard=start_scoreboard,
        services=config.services,
        shutdown_event=shutdown_event,
    )


async def _migrate(config: RuntimeConfig) -> None:
    from aigateway.db import build_tortoise_config as gateway_tortoise_config
    from scoreboard.db import build_tortoise_config as scoreboard_tortoise_config
    from tortoise import Tortoise  # pyright: ignore[reportMissingImports]
    from tortoise.migrations.api import migrate  # pyright: ignore[reportMissingImports]

    for database_url, tortoise_config in (
        (config.gateway_database_url, gateway_tortoise_config),
        (config.scoreboard_database_url, scoreboard_tortoise_config),
    ):
        try:
            await migrate(config=tortoise_config(database_url))
        finally:
            await Tortoise.close_connections()


def _build_apps(config: RuntimeConfig) -> tuple[object, object | None, dict[str, str]]:
    """The Gateway app, the in-process Engine app (None with an Engine environment), and the
    gateway config summary for the banner."""
    from aigateway.config import Settings as GatewaySettings
    from aigateway.main import create_app as create_gateway_app
    from pydantic import SecretStr  # pyright: ignore[reportMissingImports]

    gateway_settings = GatewaySettings(
        host="127.0.0.1",
        port=config.gateway_port,
        database_url=SecretStr(config.gateway_database_url),
        auth_mode="disabled",
    )
    gateway = create_gateway_app(gateway_settings)
    # FEATURE (OME-1448): spilled results live in the data dir, not the system temp folder,
    # which Ubuntu wipes on reboot — a recovery record must still find its result bytes.
    # INVARIANT (OME-929): the runner that writes (`run_env`) and the App that reads
    # (`EngineSettings`) get this ONE value; a one-sided edit would 404 a paid result.
    override = config.artifacts_override(os.environ)
    if override is None:
        # WHY 0o700, re-applied to an existing folder: it holds every spilled run's prompts
        # and answers. A folder the user chose is left to the Engine's store.
        config.artifacts_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        config.artifacts_dir.chmod(0o700)
    if config.engine_python is not None:
        # FEATURE (OME-1620): the Engine starts from its own environment (`_start_engine_child`),
        # so nothing of it is imported here.
        return gateway, None, _gateway_config_summary(gateway_settings)
    from screamingface_engine.config import Settings as EngineSettings
    from screamingface_engine.local import create_local_app

    artifacts_dir = str(config.effective_artifacts_dir(os.environ))
    # FEATURE (OME-1785): the Engine's Run registry in the data dir, beside the gateway's
    # database, wherever the spills go. WHY guarded: this Client ships before or after the
    # bundled Engine gains the setting (E5 P1 plan), and an older Engine refuses an unknown one.
    database: dict[str, str] = (
        {"database_url": config.engine_database_url}
        if "database_url" in getattr(EngineSettings, "model_fields", {})
        else {}
    )
    engine = create_local_app(
        settings=EngineSettings(
            aigateway_base_url=config.services["gateway"], artifacts_dir=artifacts_dir, **database
        ),
        env=_run_environment(config, os.environ),
    )
    return gateway, engine, _gateway_config_summary(gateway_settings)


def _run_environment(config: RuntimeConfig, environ: Mapping[str, str]) -> dict[str, str]:
    """The environment each run's executor is built from: the runner config, the Gateway
    address, the datasets root and the artifacts folder — the same four whether the Engine
    runs in this process or as a child."""
    from screamingface_engine import job_env

    return {
        **environ,
        job_env.RUNNER_CONFIG: str(config.runner_config),
        job_env.AIGATEWAY_BASE_URL: config.services["gateway"],
        "URL4_BENCHMARK_ASSETS": str(config.assets_dir),
        job_env.ARTIFACTS_DIR: str(config.effective_artifacts_dir(environ)),
    }


def _engine_child_environment(config: RuntimeConfig, environ: Mapping[str, str]) -> dict[str, str]:
    """What the child-process Engine sees: the run environment plus the Gateway address as the
    Engine's own Settings reads it.

    INVARIANT: the in-process Engine was handed `aigateway_base_url` and `artifacts_dir` as
    Settings arguments; the child reads them from the environment, so both are set here under
    the Engine's `URL4_CLOUD_` prefix (`artifacts_dir` already is — `job_env.ARTIFACTS_DIR` is
    that very name). FEATURE (OME-1785): so is the Run registry's database, in the data dir as
    for the in-process Engine; an Engine without the setting ignores the variable.
    """
    return {
        **_run_environment(config, environ),
        "URL4_CLOUD_AIGATEWAY_BASE_URL": config.services["gateway"],
        "URL4_CLOUD_DATABASE_URL": config.engine_database_url,
    }


def _start_engine_child(config: RuntimeConfig) -> subprocess.Popen[bytes]:
    """Start the Engine's local mode from the Engine environment on the stack's Engine port."""
    if config.engine_python is None:
        raise RuntimeError("an Engine child needs an Engine environment")
    return subprocess.Popen(
        engine_env.serve_command(config.engine_python, config.engine_port),
        env=_engine_child_environment(config, os.environ),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        # WHY its own session: in `up --foreground`, Ctrl-C signals the terminal's whole
        # process group; inside it the child got SIGINT directly AND a terminate() from the
        # supervisor. Outside it, the supervisor is the one that stops it.
        start_new_session=True,
    )


def run_scoreboard(config: RuntimeConfig, *, seed_from_engine: bool = False) -> None:
    portal_dir, artifacts_dir = scoreboard_assets()
    os.environ.setdefault("SCOREBOARD_PORTAL_DIR", str(portal_dir))
    os.environ.setdefault("SCOREBOARD_PORTAL_ARTIFACTS_DIR", str(artifacts_dir))
    os.environ["SCOREBOARD_DATABASE_URL"] = config.scoreboard_database_url

    import uvicorn  # pyright: ignore[reportMissingImports]
    from scoreboard.config import Settings
    from scoreboard.main import create_app
    from scoreboard.seed import _run, load_benchmarks_json
    from screamingface_engine.benchmarks.builtins import BUILTIN_BENCHMARKS

    # The Engine owns benchmark identity and revision. Deriving the local Scoreboard catalogue
    # from that same registry prevents retired aliases or stale revisions from making a completed
    # local evaluation impossible to publish.
    #
    # WHY `engine_rows` and not `configured`: these ARE the Engine's benchmarks, read by import
    # because a local stack runs both in one virtualenv. Handing them in as configuration would
    # trip the seeder's rule that configuration may not assert a revision the Engine did not
    # publish — every row would be refused and the local leaderboard would come up empty
    # (OME-904).
    if seed_from_engine:
        # FEATURE (OME-1620): the Engine runs in its own process, so its registry cannot be
        # imported here; read its catalogue over HTTP like the hosted board. The supervisor
        # starts this child only once the Engine answers, and the fetch retries on its own.
        seeded: int = asyncio.run(_run(configured=[], engine_url=config.services["engine"]))
        if seeded != 0:
            # WHY raise: serving an unseeded board puts an empty leaderboard behind a READY
            # banner. Exiting makes the supervisor report "Scoreboard stopped during startup",
            # with the seeder's own lines already drained into runtime.log.
            raise RuntimeError(
                f"the Scoreboard could not read the Engine's benchmarks at "
                f"{config.services['engine']} and has never been seeded"
            )
    else:
        asyncio.run(
            _run(
                configured=[],
                engine_url=None,
                engine_rows=load_benchmarks_json(scoreboard_seed_json(BUILTIN_BENCHMARKS)),
            )
        )
    settings = Settings(
        host="127.0.0.1",
        port=config.scoreboard_port,
        database_url=config.scoreboard_database_url,
        auth_mode="disabled",
        portal_dir=portal_dir,
        portal_artifacts_dir=artifacts_dir,
    )
    # WHY access_log=False here too (OME-1049): this server runs in its own interpreter and
    # its query strings are leaderboard filters, never prompts — but its stdout is relayed
    # into the same runtime.log by `_relay_scoreboard_output`, so it is the same file and
    # takes the same posture as `_server`.
    uvicorn.run(
        create_app(settings),
        host="127.0.0.1",
        port=config.scoreboard_port,
        log_level="info",
        access_log=False,
    )


class _QueryStringRedactor(logging.Filter):
    """Strip the query string from every path argument of a ``uvicorn.error`` record.

    WHY (OME-1049): ``access_log=False`` closes ``uvicorn.access`` only. uvicorn's WebSocket
    protocols log ``'%s - "WebSocket %s" [accepted]'`` (and the 403 / status twins) on
    ``uvicorn.error`` with ``get_path_with_query_string(scope)`` — and the Engine's WS URL is
    ``/ws?ticket=<token>``. That ticket is a capability credential, and the logger's handler
    is the RuntimeLog, so every attach wrote a live credential to runtime.log.
    WHY rewrite and not drop: the handshake line (client, path, outcome) is what debugging a
    failed attach needs; only the query string is secret-bearing.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and record.args:
            record.args = tuple(_without_query(argument) for argument in record.args)
        return True


def _without_query(argument: object) -> object:
    # WHY "starts with /": uvicorn renders the path as `quote(scope["path"])`, which is
    # always absolute — so a "?" in any other string argument is left alone.
    if isinstance(argument, str) and argument.startswith("/"):
        return argument.split("?", 1)[0]
    return argument


_QUERY_STRING_REDACTOR = _QueryStringRedactor()


def _redact_uvicorn_error_paths() -> None:
    # INVARIANT (OME-1049): installed on the LOGGER, not a handler. Each uvicorn Config
    # re-runs dictConfig, which re-creates handlers but leaves a logger's filters in place;
    # and a logger filter sees the record before it propagates to any handler.
    logger = logging.getLogger("uvicorn.error")
    if _QUERY_STRING_REDACTOR not in logger.filters:
        logger.addFilter(_QUERY_STRING_REDACTOR)


def _server(app: Any, port: int, name: str) -> Server:
    # WHY: the ASGI app comes from _build_apps via the optional "runtime" extra, so its
    # static type is unavailable whenever that extra is not installed (as in CI). `object`
    # typechecked only while uvicorn was absent — with the extra installed, pyright
    # rejected it against uvicorn.Config's ASGIApplication parameter.
    import uvicorn  # pyright: ignore[reportMissingImports]

    # WHY access_log=False (OME-990): a run starts as `GET /?q=<url4 expression>`, and a url4
    # expression carries the user's prompt verbatim as its intent text. uvicorn's access line
    # records the full request line including the query string, and this process's stdout is
    # the RuntimeLog — so every prompt would be written to `<data_dir>/runtime.log`, which is
    # world-readable and is tailed back into the notebook by `_runtime_log_tail` when the
    # stack fails to start. The stdlib control server at `cli._control_server` already takes
    # this posture by overriding `log_message`.
    # INVARIANT: EVERY uvicorn Config built in this process must pass it. uvicorn clears the
    # `uvicorn.access` handlers only for the Config being constructed at that moment, while
    # each new Config re-runs dictConfig and re-creates them.
    uvicorn_config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        http="httptools",
        log_level="info",
        lifespan="on",
        access_log=False,
    )
    # WHY after the Config: its constructor is what runs uvicorn's dictConfig (OME-1049).
    _redact_uvicorn_error_paths()
    return _embedded_server_type()(uvicorn_config, name=name)


@cache
def _embedded_server_type():
    import uvicorn  # pyright: ignore[reportMissingImports]

    class EmbeddedServer(uvicorn.Server):
        def __init__(self, config, *, name: str) -> None:
            super().__init__(config)
            self.name = name

        async def startup(self, sockets=None) -> None:
            try:
                await super().startup(sockets=sockets)
            except SystemExit as exc:
                raise RuntimeError(
                    f"{self.name} could not listen on {self.config.host}:{self.config.port}"
                ) from exc

        @contextlib.contextmanager
        def capture_signals(self) -> Iterator[None]:
            yield

    return EmbeddedServer


async def _supervise(  # noqa: C901, PLR0912, PLR0915
    servers: tuple[Server, ...],
    *,
    children: tuple[_Child, ...],
    start_scoreboard: Callable[[], _Child],
    services: Mapping[str, str],
    shutdown_event: threading.Event | None,
) -> None:
    """Run the in-process servers and the child processes until one stops or a stop is asked.

    Two startup phases: first every in-process server and every child in `children` (the
    Engine, when it runs from its own environment) must answer on its port; only then is the
    Scoreboard started — it seeds from the Engine's catalogue over HTTP in that mode, and a
    board that boots first would find nothing to read. The whole startup shares one deadline.
    """
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    processes: list[_Child] = list(children)
    with _signal_handlers(loop, stop):
        tasks = tuple(asyncio.create_task(_serve_service(server)) for server in servers)
        relays: dict[_Child, asyncio.Task[None]] = {
            child: asyncio.create_task(_relay_child_output(child)) for child in children
        }
        stop_task = asyncio.create_task(stop.wait())
        external_stop_task = (
            asyncio.create_task(_wait_for_thread_event(shutdown_event))
            if shutdown_event is not None
            else None
        )
        try:
            async with asyncio.timeout(STARTUP_TIMEOUT_SECONDS):
                while not all(server.started for server in servers) or not all(
                    _port_open(child.port) for child in children
                ):
                    await _raise_if_a_child_stopped(relays, "during startup")
                    _raise_if_a_server_stopped(tasks, "during startup")
                    await asyncio.sleep(0.01)
                scoreboard = start_scoreboard()
                processes.append(scoreboard)
                relays[scoreboard] = asyncio.create_task(_relay_child_output(scoreboard))
                while not _port_open(scoreboard.port):
                    await _raise_if_a_child_stopped(relays, "during startup")
                    _raise_if_a_server_stopped(tasks, "during startup")
                    await asyncio.sleep(0.01)
            print(
                "SCREAMINGFACE_RUNTIME_READY "
                + json.dumps({"services": services}, separators=(",", ":"), sort_keys=True),
                flush=True,
            )
            child_waits: dict[asyncio.Task[int], _Child] = {
                asyncio.create_task(asyncio.to_thread(child.process.wait)): child
                for child in processes
            }
            waiters: tuple[asyncio.Task[Any], ...] = (*tasks, stop_task, *child_waits)
            if external_stop_task is not None:
                waiters = (*waiters, external_stop_task)
            done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
            if stop_task not in done and external_stop_task not in done:
                for wait_task, child in child_waits.items():
                    if wait_task in done:
                        raise RuntimeError(f"{child.name.title()} stopped unexpectedly")
                failed = next(task for task in tasks if task in done)
                exception = failed.exception()
                raise RuntimeError("a runtime service stopped unexpectedly") from exception
        finally:
            for server in servers:
                server.should_exit = True
            await asyncio.gather(*tasks, return_exceptions=True)
            # WHY terminate the children here: they are this supervisor's, started in both
            # phases above, and must go with it — the Engine child first, since the board
            # may be mid-request against it.
            for child in processes:
                await asyncio.to_thread(_stop_child_process, child.process)
            stop_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await stop_task
            if external_stop_task is not None:
                external_stop_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await external_stop_task
            for relay in relays.values():
                relay.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await relay


# WHY 5 s: a dead child's pipe is finite; draining it is what puts its traceback in the log.
_DEAD_CHILD_DRAIN_SECONDS = 5.0


async def _raise_if_a_child_stopped(relays: Mapping[_Child, asyncio.Task[None]], when: str) -> None:
    """Raise for the first child that has exited — after its relay drained what it printed.

    WHY drain first: the relay copies the child's output line by line in a thread; raising
    at once cancels it, and the child's last lines — its traceback, the whole reason it died —
    never reach runtime.log. The first real boot (2026-11-04) failed with a bare "Engine
    stopped during startup" for exactly that reason.
    """
    for child, relay in relays.items():
        if child.process.poll() is None:
            continue
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(asyncio.shield(relay), _DEAD_CHILD_DRAIN_SECONDS)
        raise RuntimeError(f"{child.name.title()} stopped {when}")


def _raise_if_a_server_stopped(tasks: Sequence[asyncio.Task[None]], when: str) -> None:
    failed = next((task for task in tasks if task.done()), None)
    if failed is not None:
        exception = failed.exception()
        raise RuntimeError(f"runtime service stopped {when}") from exception


async def _wait_for_thread_event(event: threading.Event) -> None:
    while not event.is_set():
        await asyncio.sleep(0.05)


async def _serve_service(server: Server) -> None:
    name = getattr(server, "name", "supervisor").lower().replace("ai ", "")
    with log_service(name):
        await server.serve()


# WHY 10 s: uvicorn's graceful shutdown of a local server takes well under a second; a child
# still alive after this is stuck and would hold its port for the next `up`.
_CHILD_STOP_GRACE_SECONDS = 10.0


def _stop_child_process(
    process: subprocess.Popen[bytes], *, grace: float = _CHILD_STOP_GRACE_SECONDS
) -> None:
    """Stop one child: terminate, wait `grace` seconds, then kill, so no port stays held."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


async def _relay_child_output(child: _Child) -> None:
    """Copy a child's merged stdout/stderr into the runtime log under its service tag."""
    if child.process.stdout is None:
        return
    with log_service(child.name):
        while line := await asyncio.to_thread(child.process.stdout.readline):
            print(line.decode(errors="replace").rstrip(), flush=True)


def _port_open(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


@contextlib.contextmanager
def _signal_handlers(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> Iterator[None]:
    previous: dict[signal.Signals, Any] = {}

    def handle(_signum: int, _frame: FrameType | None) -> None:
        loop.call_soon_threadsafe(stop.set)

    for selected in (signal.SIGINT, signal.SIGTERM):
        previous[selected] = signal.signal(selected, handle)
    try:
        yield
    finally:
        for selected, handler in previous.items():
            signal.signal(selected, handler)
