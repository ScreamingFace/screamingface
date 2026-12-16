from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import types
from pathlib import Path
from typing import cast

import pytest

from screamingface._runtime import cli, runtime_logging, server
from screamingface._runtime.bootstrap import enable_local_providers, scoreboard_seed_json
from screamingface._runtime.config import RuntimeConfig


def test_external_shutdown_waiter_can_be_cancelled_before_event_is_set() -> None:
    script = """
import asyncio
import contextlib
import threading

from screamingface._runtime import server


class ObservedEvent(threading.Event):
    def __init__(self) -> None:
        super().__init__()
        self.waiter_started = threading.Event()

    def is_set(self) -> bool:
        self.waiter_started.set()
        return super().is_set()

    def wait(self, timeout=None) -> bool:
        self.waiter_started.set()
        return super().wait(timeout)


async def cancel_waiter() -> None:
    event = ObservedEvent()
    task = asyncio.create_task(server._wait_for_thread_event(event))
    while not event.waiter_started.is_set():
        await asyncio.sleep(0)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


asyncio.run(cancel_waiter())
"""

    completed = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr


def test_parser_exposes_public_commands() -> None:
    parser = cli._parser()

    for command in ("up", "down", "restart", "status", "logs", "prepare", "doctor"):
        assert parser.parse_args([command]).command == command


def test_data_dir_is_accepted_before_or_after_the_command(tmp_path: Path) -> None:
    parser = cli._parser()

    assert parser.parse_args(["--data-dir", str(tmp_path), "up"]).data_dir == tmp_path
    assert parser.parse_args(["up", "--data-dir", str(tmp_path)]).data_dir == tmp_path


def test_runtime_data_is_user_scoped(tmp_path: Path) -> None:
    config = RuntimeConfig(data_dir=tmp_path)

    assert config.state_path == tmp_path / "runtime.json"
    assert config.log_path == tmp_path / "runtime.log"
    assert config.assets_dir == tmp_path / "benchmark-assets"


@pytest.mark.parametrize(
    ("explicit", "environment", "expected"),
    [
        (None, None, "bundled.toml"),
        (None, "", "bundled.toml"),
        (None, "custom.toml", "custom.toml"),
        (None, "~/custom.toml", "custom.toml"),
        ("explicit.toml", "custom.toml", "explicit.toml"),
    ],
)
def test_runner_config_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    explicit: str | None,
    environment: str | None,
    expected: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(
        "screamingface._runtime.config.bundled_runner_config", lambda: tmp_path / "bundled.toml"
    )
    if environment is None:
        monkeypatch.delenv("URL4_RUNNER_CONFIG", raising=False)
    else:
        monkeypatch.setenv("URL4_RUNNER_CONFIG", environment)

    config = RuntimeConfig(data_dir=tmp_path, runner_config=Path(explicit) if explicit else None)

    assert config.runner_config == tmp_path / expected


def test_runtime_ports_are_configurable_and_unique(tmp_path: Path) -> None:
    config = RuntimeConfig(
        data_dir=tmp_path, gateway_port=19105, scoreboard_port=19106, engine_port=19108
    )

    assert config.services == {
        "gateway": "http://127.0.0.1:19105",
        "scoreboard": "http://127.0.0.1:19106",
        "engine": "http://127.0.0.1:19108",
    }
    with pytest.raises(ValueError, match="unique"):
        RuntimeConfig(data_dir=tmp_path, gateway_port=19105, scoreboard_port=19105)


def test_port_configuration_prefers_flags_then_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCREAMINGFACE_GATEWAY_PORT", "18105")
    args = cli._parser().parse_args(["--data-dir", str(tmp_path), "up", "--gateway-port", "19105"])

    config = cli._config(args)

    assert config.gateway_port == 19105
    assert config.scoreboard_port == 9106


def test_recovery_commands_ignore_invalid_port_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCREAMINGFACE_GATEWAY_PORT", "invalid")
    args = cli._parser().parse_args(["--data-dir", str(tmp_path), "down"])

    config = cli._config(args)

    assert config.gateway_port == 9105


def test_owned_state_is_removed_but_foreign_state_is_preserved(tmp_path: Path) -> None:
    config = RuntimeConfig(data_dir=tmp_path)
    config.state_path.write_text(json.dumps({"pid": 42, "owner_token": "ours"}))

    cli._remove_owned_state(config, "theirs")
    assert config.state_path.exists()
    cli._remove_owned_state(config, "ours")
    assert not config.state_path.exists()


def test_state_is_written_atomically_with_private_permissions(tmp_path: Path) -> None:
    config = RuntimeConfig(data_dir=tmp_path)

    cli._write_state(config, {"pid": 42, "owner_token": "secret"})

    assert json.loads(config.state_path.read_text()) == {"pid": 42, "owner_token": "secret"}
    if os.name != "nt":
        assert config.state_path.stat().st_mode & 0o777 == 0o600
    assert not list(tmp_path.glob("*.tmp"))


def test_control_endpoint_proves_identity_and_accepts_authenticated_shutdown() -> None:
    stopped = threading.Event()
    server = cli._control_server("ours", stopped)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    state: dict[str, object] = {
        "pid": os.getpid(),
        "owner_token": "ours",
        "control_url": f"http://127.0.0.1:{server.server_port}",
    }
    try:
        assert cli._verify_owner(state)
        foreign = dict(state)
        foreign["owner_token"] = "theirs"
        assert not cli._verify_owner(foreign)
        cli._request_shutdown(state)
        assert stopped.wait(1)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_json_status_is_stable_and_redacts_the_owner_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = RuntimeConfig(data_dir=tmp_path)
    state = {
        "schema_version": 1,
        "pid": 42,
        "started_at": "now",
        "owner_token": "secret",
        "services": config.services,
    }
    cli._write_state(config, state)
    monkeypatch.setattr(cli, "_verify_owner", lambda _state: True)
    monkeypatch.setattr(cli, "_health", lambda services: dict.fromkeys(services, True))

    assert cli._print_status(config, json_output=True) == 0

    output = capsys.readouterr().out
    assert "secret" not in output
    assert json.loads(output)["schema"] == "screamingface.runtime-status.v1"


def test_status_rejects_owned_state_without_services(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = RuntimeConfig(data_dir=tmp_path)
    cli._write_state(config, {"schema_version": 1, "pid": 42, "owner_token": "secret"})
    monkeypatch.setattr(cli, "_verify_owner", lambda _state: True)
    monkeypatch.setattr(cli, "_health", lambda services: dict.fromkeys(services, True))

    assert cli._print_status(config, json_output=True) == 1

    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "invalid_runtime_state"
    assert output["ownership_verified"] is False
    assert output["state_valid"] is False


def test_down_never_signals_an_unverified_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = RuntimeConfig(data_dir=tmp_path)
    cli._write_state(config, {"pid": os.getpid(), "owner_token": "stale"})
    monkeypatch.setattr(cli, "_verify_owner", lambda _state: False)

    cli._down(config)

    assert "no owned ScreamingFace runtime was stopped" in capsys.readouterr().out
    assert not config.state_path.exists()


def test_connection_diagnostic_requires_an_active_connection() -> None:
    assert not cli._has_connections({"data": [{"provider": "codex", "status": "not_connected"}]})
    assert cli._has_connections({"data": [{"provider": "codex", "status": "connected"}]})


def test_logs_rejects_negative_tail(tmp_path: Path) -> None:
    config = RuntimeConfig(data_dir=tmp_path)

    with pytest.raises(RuntimeError, match="zero or greater"):
        cli._logs(config, tail=-1, follow=False)


def test_runtime_log_prefixes_services_and_rotates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "runtime.log"
    monkeypatch.setattr(runtime_logging, "MAX_LOG_BYTES", 100)
    monkeypatch.setattr(runtime_logging, "LOG_BACKUPS", 2)
    log = runtime_logging.RuntimeLog(path)

    with runtime_logging.log_service("engine"):
        log.write("first engine line\n")
        log.write("x" * 100 + "\n")
    with runtime_logging.log_service("gateway"):
        log.write("gateway line\n")
    log.close()

    rendered = "".join(candidate.read_text() for candidate in cli._log_paths(path))
    assert "[engine] first engine line" in rendered
    assert "[gateway] gateway line" in rendered
    assert path.with_name("runtime.log.1").exists()


def test_logs_filter_by_service(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = RuntimeConfig(data_dir=tmp_path)
    config.log_path.write_text("time [engine] one\ntime [gateway] two\n")

    cli._logs(config, tail=10, follow=False, service="engine")

    assert capsys.readouterr().out == "time [engine] one\n"


def test_benchmark_manifest_distinguishes_prepared_stale_and_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = RuntimeConfig(data_dir=tmp_path)
    destination = config.assets_dir / "medxpert"
    destination.mkdir(parents=True)
    monkeypatch.setattr(cli, "_benchmark_fingerprint", lambda _name: "medxpert:revision")

    assert cli._benchmark_status(config, "medxpert") == "incomplete"
    # WHY medxpert (OME-1527): draco, the original subject, then healthbench, are local inspect
    # Tasks now and their bundles are the Engine's to prepare, not this command's.
    (destination / "answers").mkdir()
    (destination / "cases.json").write_text('[{"id":1}]')
    cli._write_json_atomic(
        cli._benchmark_manifest_path(destination),
        {"fingerprint": "medxpert:old"},
    )
    assert cli._benchmark_status(config, "medxpert") == "stale"
    cli._write_json_atomic(
        cli._benchmark_manifest_path(destination),
        {"fingerprint": "medxpert:revision"},
    )
    assert cli._benchmark_status(config, "medxpert") == "prepared"


@pytest.mark.parametrize("name", ("medxpert",))
def test_benchmark_fingerprint_uses_engine_preparation_revision(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    imported: list[str] = []

    def import_module(module: str) -> object:
        imported.append(module)
        return type("Preparation", (), {"DATASET_REVISION": "revision"})

    monkeypatch.setattr(cli.importlib, "import_module", import_module)

    assert cli._benchmark_fingerprint(name) == f"{name}:revision"
    assert imported == [f"screamingface_engine.benchmarks.{name}.prepare"]


def test_prepare_list_rejects_mutating_options(tmp_path: Path) -> None:
    config = RuntimeConfig(data_dir=tmp_path)

    with pytest.raises(RuntimeError, match="cannot be combined"):
        cli._prepare(
            config,
            "draco",
            all_benchmarks=False,
            list_benchmarks=True,
            force=False,
        )


def test_plain_sdk_import_does_not_load_server_packages() -> None:
    output = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "import sys, screamingface; "
            "print(any(name in sys.modules "
            "for name in ('uvicorn', 'aigateway', 'screamingface_engine')))",
        ],
        text=True,
    )

    assert output.strip() == "False"


def test_local_runtime_enables_openrouter_without_overriding_an_explicit_choice() -> None:
    default_environment: dict[str, str] = {}
    disabled_environment = {"AIGW_OPENROUTER_ENABLED": "false"}

    enable_local_providers(default_environment)
    enable_local_providers(disabled_environment)

    # WHY no exact-dict assert since OME-1001: the local default set grew; this test
    # keeps guarding only its original invariant — the default enables, an explicit
    # choice survives.
    assert default_environment["AIGW_OPENROUTER_ENABLED"] == "true"
    assert disabled_environment["AIGW_OPENROUTER_ENABLED"] == "false"


def test_local_gateway_defaults_provide_exactly_the_required_environment() -> None:
    # FEATURE: one stack command (OME-1001) — the runtime itself supplies the env the
    # local stack needs, or local evals regress the moment it starts any other way.
    environment: dict[str, str] = {}

    enable_local_providers(environment)

    assert environment == {
        "AIGW_OPENROUTER_ENABLED": "true",
        # WHY 32: one Engine run fans out up to 32 concurrent model calls but the
        # gateway's per-provider default admits 4 — queued calls burn the Engine's
        # 600s per-call budget and full HealthBench evals die (OME-889).
        "AIGW_PROVIDER_MAX_CONCURRENCY_OVERRIDES": '{"openrouter": 32}',
        # WHY on (OME-1311): pulled community-cache rows only help a local run when the local
        # gateway caches, and hosted already does.
        "AIGW_REQUEST_CACHE_ENABLED": "true",
    }


def test_local_gateway_defaults_never_override_an_explicit_operator_choice() -> None:
    explicit = {
        "AIGW_OPENROUTER_ENABLED": "false",
        "AIGW_PROVIDER_MAX_CONCURRENCY_OVERRIDES": '{"openrouter": 4}',
        "AIGW_REQUEST_CACHE_ENABLED": "false",
    }

    environment = dict(explicit)
    enable_local_providers(environment)

    assert environment == explicit


def _running_state(config: RuntimeConfig, source_record: dict[str, object] | None) -> None:
    state: dict[str, object] = {
        "schema_version": 1,
        "pid": 42,
        "owner_token": "secret",
        "services": config.services,
    }
    if source_record is not None:
        state["source"] = source_record
    cli._write_state(config, state)


def _stub_runtime_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    # WHY a sys.modules stub: the server module imports uvicorn at import time, and
    # the SDK test environment deliberately installs no runtime extra.
    module = types.ModuleType("screamingface._runtime.server")
    module.require_runtime_extra = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "screamingface._runtime.server", module)


def _healthy_owned_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_runtime_extra(monkeypatch)
    monkeypatch.setattr(cli, "_verify_owner", lambda _state: True)
    monkeypatch.setattr(cli, "_health", lambda services: dict.fromkeys(services, True))


def test_up_adopts_a_healthy_stack_from_the_same_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = RuntimeConfig(data_dir=tmp_path)
    _running_state(config, {"mode": "bundled", "root": None})
    _healthy_owned_runtime(monkeypatch)
    monkeypatch.setenv("SCREAMINGFACE_RUNTIME_SOURCE", "bundled")

    cli._up(config, foreground=False)

    assert "already running" in capsys.readouterr().out


def test_up_refuses_a_healthy_stack_owned_by_a_different_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # INVARIANT (OME-1001): two worktrees must not silently share one stack — a
    # benchmark would run another branch's code and produce results that look
    # right but aren't.
    config = RuntimeConfig(data_dir=tmp_path)
    _running_state(config, {"mode": "checkout", "root": "/somewhere/else"})
    _healthy_owned_runtime(monkeypatch)
    monkeypatch.setenv("SCREAMINGFACE_RUNTIME_SOURCE", "bundled")

    with pytest.raises(RuntimeError, match="screamingface down"):
        cli._up(config, foreground=False)


def test_up_still_adopts_state_written_before_source_records_existed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # WHY: a stack started by a pre-OME-1001 build carries no source record; there
    # is no identity to compare, so adoption keeps working across the upgrade.
    config = RuntimeConfig(data_dir=tmp_path)
    _running_state(config, None)
    _healthy_owned_runtime(monkeypatch)
    monkeypatch.setenv("SCREAMINGFACE_RUNTIME_SOURCE", "bundled")

    cli._up(config, foreground=False)

    assert "already running" in capsys.readouterr().out


def test_up_refuses_a_partially_healthy_stack_owned_by_a_different_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY: covering only the all-healthy branch would walk the user into `restart`
    # via the partially-healthy advice — silently replacing the other checkout's
    # stack.
    config = RuntimeConfig(data_dir=tmp_path)
    _running_state(config, {"mode": "checkout", "root": "/somewhere/else"})
    _stub_runtime_extra(monkeypatch)
    monkeypatch.setattr(cli, "_verify_owner", lambda _state: True)
    monkeypatch.setattr(cli, "_health", lambda services: dict.fromkeys(services, False))
    monkeypatch.setenv("SCREAMINGFACE_RUNTIME_SOURCE", "bundled")

    with pytest.raises(RuntimeError, match="screamingface down"):
        cli._up(config, foreground=False)


def test_restart_refuses_to_tear_down_another_checkouts_stack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # INVARIANT: restart = down + up, so it must refuse a foreign stack the same way
    # `up` does — otherwise it silently replaces another checkout's running services.
    config = RuntimeConfig(data_dir=tmp_path)
    _running_state(config, {"mode": "checkout", "root": "/somewhere/else"})
    _healthy_owned_runtime(monkeypatch)
    monkeypatch.setenv("SCREAMINGFACE_RUNTIME_SOURCE", "bundled")
    args = cli._parser().parse_args(["--data-dir", str(tmp_path), "restart"])

    with pytest.raises(RuntimeError, match="screamingface down"):
        cli._restart(config, args, foreground=False)

    # Refusal means the other stack was left untouched.
    assert config.state_path.exists()


def test_recovery_commands_ignore_an_invalid_runtime_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # WHY: `down` and `logs` are how a user recovers from a broken environment; a
    # typoed SCREAMINGFACE_RUNTIME_SOURCE must not lock them out (mirrors the
    # recovery-command rule for invalid port environments above).
    monkeypatch.setenv("SCREAMINGFACE_RUNTIME_SOURCE", "editable")

    cli.main(["--data-dir", str(tmp_path), "down"])

    assert "not running" in capsys.readouterr().out


def test_up_surfaces_an_invalid_runtime_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SCREAMINGFACE_RUNTIME_SOURCE", "editable")

    with pytest.raises(SystemExit, match="SCREAMINGFACE_RUNTIME_SOURCE"):
        cli.main(["--data-dir", str(tmp_path), "up"])


def test_prepare_children_inherit_the_live_checkout_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from screamingface._runtime import source as runtime_source

    config = RuntimeConfig(data_dir=tmp_path)
    checkout = runtime_source.RuntimeSource(
        mode=runtime_source.MODE_CHECKOUT, root=tmp_path / "monorepo"
    )
    recorded: dict[str, object] = {}

    def record_run(command: list[str], *, check: bool, env: dict[str, str]) -> None:
        recorded["env"] = env

    _stub_runtime_extra(monkeypatch)
    monkeypatch.setattr(runtime_source, "resolve_source", lambda _environment: checkout)
    monkeypatch.setattr(cli, "_benchmark_status", lambda _config, _name: "missing")
    monkeypatch.setattr(cli, "_validate_benchmark_output", lambda _name, _out: ["cases.json"])
    monkeypatch.setattr(cli, "_benchmark_fingerprint", lambda _name: "draco:revision")
    monkeypatch.setattr(cli.subprocess, "run", record_run)

    cli._prepare(config, "draco", all_benchmarks=False)

    # INVARIANT: the preparer child is a fresh interpreter with no sys.path
    # activation of its own — PYTHONPATH is how the live engine code reaches it.
    environment = recorded["env"]
    assert isinstance(environment, dict)
    assert str(tmp_path / "monorepo" / "apps/screamingface-engine/src") in environment[
        "PYTHONPATH"
    ].split(os.pathsep)


def test_scoreboard_seed_is_derived_from_engine_benchmark_identity() -> None:
    class Benchmark:
        id = "ifeval"
        title = "IFEval"
        description = "Deterministic instruction following"
        revision = "revision-from-engine"

    assert json.loads(scoreboard_seed_json([Benchmark()])) == [
        {
            "id": "ifeval",
            "display_name": "IFEval",
            "description": "Deterministic instruction following",
            "revision": "revision-from-engine",
        }
    ]


def test_the_local_projection_carries_the_leaderboard_display_fields() -> None:
    # INVARIANT: the local board must show what the deployed board shows (OME-904). The Engine
    # publishes focus and dataset_url in its catalogue; a local stack reads the same registry by
    # import, so dropping them here would make a local leaderboard quietly poorer than the real
    # one — the two projections have to stay in step.
    class Benchmark:
        id = "draco"
        title = "DRACO"
        description = "Research reports"
        revision = "revision-from-engine"
        focus = "Research reports with citations"
        dataset_url = "https://huggingface.co/datasets/perplexity-ai/draco"

    projected = json.loads(scoreboard_seed_json([Benchmark()]))[0]

    assert projected["focus"] == "Research reports with citations"
    assert projected["dataset_url"] == "https://huggingface.co/datasets/perplexity-ai/draco"


def test_the_local_projection_omits_display_fields_a_benchmark_did_not_declare() -> None:
    # WHY omit rather than send null: the seed contract forbids unknown keys and treats an
    # absent optional as "leave it alone", which is what an undeclared focus line means.
    class Benchmark:
        id = "ifeval"
        title = "IFEval"
        description = "Deterministic instruction following"
        revision = "revision-from-engine"
        focus = None
        dataset_url = None

    projected = json.loads(scoreboard_seed_json([Benchmark()]))[0]

    assert "focus" not in projected
    assert "dataset_url" not in projected


def test_local_seed_preserves_current_and_historical_revision_notes() -> None:
    class Benchmark:
        id = "medxpert"
        title = "MedXpertQA"
        description = "Medical reasoning."
        revision = "5f6e01e4fa673215"

        def catalog_entry(self) -> dict[str, object]:
            return {
                "revision_notes": {
                    "490235dc9a53b7d9": "Earlier change.",
                    self.revision: "Latest change.",
                }
            }

    benchmark = Benchmark()
    row = json.loads(scoreboard_seed_json([benchmark]))[0]
    assert row["revision_notes"] == benchmark.catalog_entry()["revision_notes"]


def test_local_seed_carries_the_benchmark_overview_as_one_key() -> None:
    # INVARIANT (OME-2159): the local board must show the Benchmark Overview the deployed board
    # shows. The scoreboard's seed parser forbids unknown keys, so the block travels as the one
    # `overview` key, unchanged; its other half is the scoreboard's
    # `test_the_local_seed_twins_row_shape_is_accepted_by_the_seed_parser`.
    overview: dict[str, object] = {
        "summary": "All 1,161 puzzle-hunt puzzles with no stated instructions.",
        "sections": [{"title": "What it tests", "points": ["Long, multi-step puzzles."]}],
        "facts": [{"label": "Graded by", "value": "code, exact match"}],
    }

    class Benchmark:
        id = "enigmaeval"
        title = "EnigmaEval"
        description = "Puzzle-hunt puzzles."
        revision = "revision-from-engine"

        def catalog_entry(self) -> dict[str, object]:
            return {"overview": overview}

    class Plain(Benchmark):
        id = "ifeval"

        def catalog_entry(self) -> dict[str, object]:
            return {}

    described, plain = json.loads(scoreboard_seed_json([Benchmark(), Plain()]))

    assert described["overview"] == overview
    # WHY omitted, not null: an absent key is how the seed row says "no overview declared".
    assert "overview" not in plain


# --- the [runtime] extra preflight (OME-1036) ---------------------------------------------


def test_missing_runtime_modules_reports_each_absent_module() -> None:
    def find_spec(name: str) -> object:
        return None if name in {"litellm", "tortoise"} else object()

    missing = server._missing_runtime_modules(
        ("fastapi", "litellm", "tortoise", "uvicorn"), find_spec
    )

    assert missing == ("litellm", "tortoise")


def test_missing_runtime_modules_treats_a_raising_finder_as_absent() -> None:
    def find_spec(name: str) -> object:
        raise ModuleNotFoundError(f"No module named {name!r}")

    assert server._missing_runtime_modules(("tortoise",), find_spec) == ("tortoise",)


def test_require_runtime_extra_names_missing_modules_and_the_install_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server, "_missing_runtime_modules", lambda names: ("tortoise",))

    with pytest.raises(RuntimeError) as raised:
        server.require_runtime_extra()

    message = str(raised.value)
    assert "tortoise" in message
    assert 'Install "screamingface[runtime]"' in message


def test_the_probe_list_pins_the_colab_gap_differentiators() -> None:
    # Fresh Colab preinstalls uvicorn and fastapi (gradio needs them) but none of the
    # rest — exactly the host where the old five-import guard passed and the stack died
    # inside the child on `from tortoise import Tortoise` (OME-1036).
    assert {
        "aiosqlite",
        "bcrypt",
        "cryptography",
        "fastapi",
        "litellm",
        "prometheus_client",
        "pydantic_settings",
        "tortoise",
        "uvicorn",
    } == set(server._RUNTIME_ONLY_MODULES)


def test_serve_logs_the_install_hint_for_an_import_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = RuntimeConfig(data_dir=tmp_path)

    def fail(_config: object, _token: str) -> None:
        raise ModuleNotFoundError("No module named 'tortoise'")

    monkeypatch.setattr(cli, "_serve_logged", fail)

    with pytest.raises(ModuleNotFoundError):
        cli._serve(config, "token", foreground=True)

    # WHY `.out`: capture_runtime_log routes every line through RuntimeLog, whose console
    # stream is the process stdout — the stderr the print() targets is replaced by it.
    rendered = capsys.readouterr().out
    assert "SCREAMINGFACE_RUNTIME_ERROR No module named 'tortoise'" in rendered
    assert 'install "screamingface[runtime]"' in rendered


def test_serve_keeps_the_plain_runtime_error_for_other_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = RuntimeConfig(data_dir=tmp_path)

    def fail(_config: object, _token: str) -> None:
        raise RuntimeError("the port is taken")

    monkeypatch.setattr(cli, "_serve_logged", fail)

    with pytest.raises(RuntimeError):
        cli._serve(config, "token", foreground=True)

    rendered = capsys.readouterr().out
    assert "SCREAMINGFACE_RUNTIME_ERROR the port is taken" in rendered
    assert "screamingface[runtime]" not in rendered


class _DeadProcess:
    def __init__(self, exit_code: int) -> None:
        self._exit_code = exit_code

    def poll(self) -> int:
        return self._exit_code


def test_wait_ready_reports_the_log_tail_when_the_child_dies(tmp_path: Path) -> None:
    config = RuntimeConfig(data_dir=tmp_path)
    config.log_path.parent.mkdir(parents=True, exist_ok=True)
    config.log_path.write_text(
        "[engine] listening\nSCREAMINGFACE_RUNTIME_ERROR No module named 'tortoise'\n"
    )
    process = cast(subprocess.Popen[bytes], _DeadProcess(1))

    with pytest.raises(RuntimeError) as raised:
        cli._wait_ready(process, config, timeout=0.1)

    message = str(raised.value)
    assert "runtime exited during startup" in message
    assert "No module named 'tortoise'" in message


def test_wait_ready_still_points_at_the_log_when_it_cannot_be_read(tmp_path: Path) -> None:
    config = RuntimeConfig(data_dir=tmp_path)
    process = cast(subprocess.Popen[bytes], _DeadProcess(1))

    with pytest.raises(RuntimeError) as raised:
        cli._wait_ready(process, config, timeout=0.1)

    assert "runtime exited during startup; inspect the runtime log" in str(raised.value)


# --- embedded server configuration (OME-990) ----------------------------------------------


def _recording_uvicorn(configs: list[dict[str, object]]) -> types.ModuleType:
    # WHY a stub and not the real package: the SDK test job installs only the notebook extra
    # (screamingface-tests.yml), so uvicorn is absent here exactly as it is after a plain
    # `pip install screamingface` — the same reason `_stub_runtime_extra` exists above.
    class Config:
        def __init__(self, app: object, **options: object) -> None:
            configs.append(options)

    module = types.ModuleType("uvicorn")
    module.Config = Config  # type: ignore[attr-defined]
    return module


def test_every_embedded_server_is_configured_without_an_access_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # INVARIANT (OME-990): a run starts as `GET /?q=<url4 expression>` and the expression
    # carries the user's prompt verbatim, so uvicorn's access line writes that prompt into
    # runtime.log — which `_runtime_log_tail` also echoes back into the notebook when the
    # stack fails to start.
    #
    # WHY every construction and not merely one: uvicorn clears the `uvicorn.access`
    # handlers for the Config being built AT THAT MOMENT, but each later Config re-runs
    # dictConfig and re-creates them, and the HTTP protocol re-reads `hasHandlers()` per
    # connection. One server passing the flag does not protect a process that afterwards
    # builds another Config without it — so the assertion is over the whole sweep.
    configs: list[dict[str, object]] = []

    class Recorder:
        def __init__(self, config: object, *, name: str) -> None:
            self.config, self.name = config, name

    monkeypatch.setitem(sys.modules, "uvicorn", _recording_uvicorn(configs))
    # WHY patch the factory itself: `_embedded_server_type` is @cache'd and subclasses
    # uvicorn.Server, so a stub installed through it would outlive this test.
    monkeypatch.setattr(server, "_embedded_server_type", lambda: Recorder)

    server._server(object(), 9105, "AI Gateway")
    server._server(object(), 9106, "Engine")

    assert len(configs) == 2, "both the gateway and the Engine must be configured"
    assert all(options.get("access_log") is False for options in configs)
    # The rest of the boot contract is unchanged by this ticket.
    assert all(options["host"] == "127.0.0.1" for options in configs)
    assert all(options["lifespan"] == "on" for options in configs)


# --- runtime log file mode (OME-990) ------------------------------------------------------


def test_the_runtime_log_is_created_with_private_permissions(tmp_path: Path) -> None:
    # INVARIANT (OME-990): runtime.log holds the same class of secret as runtime.json beside
    # it — prompt-bearing output, and the Engine's WS capability ticket. runtime.json is
    # deliberately 0600 (`_write_state`); this file must not be the 0644 exception.
    path = tmp_path / "runtime.log"

    runtime_logging.RuntimeLog(path).close()

    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600


def test_a_world_readable_runtime_log_is_tightened_when_it_is_reopened(tmp_path: Path) -> None:
    # WHY reopening matters: creating the file privately does nothing for the logs already on
    # disk from before this change. Every `screamingface up` reopens the same path, so the
    # reopen is the remediation path for an existing world-readable log.
    path = tmp_path / "runtime.log"
    path.write_text("leaked ?q=an+earlier+prompt\n")
    path.chmod(0o644)

    runtime_logging.RuntimeLog(path).close()

    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600


def test_rotation_keeps_the_replacement_log_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY: `_rotate` reopens the path, so a mode applied only in __init__ would be silently
    # dropped the first time a busy runtime rolled its log over.
    path = tmp_path / "runtime.log"
    monkeypatch.setattr(runtime_logging, "MAX_LOG_BYTES", 100)
    monkeypatch.setattr(runtime_logging, "LOG_BACKUPS", 2)
    log = runtime_logging.RuntimeLog(path)

    log.write("x" * 100 + "\n")
    log.write("after the roll\n")
    log.close()

    assert path.with_name("runtime.log.1").exists()
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600


def test_the_local_projection_carries_the_case_count() -> None:
    """OME-1056: the board's ranking filter needs `case_count`, so the local twin must send it.

    INVARIANT: this function's docstring promises "the same fields the Engine's /v1/benchmarks
    catalogue publishes" and that keeping the two projections in step "is what makes a local
    leaderboard look like the deployed one". Omitting the count broke that silently and in the
    worst environment for it: every local seed left the column NULL, so the coverage filter was
    off exactly where running with `limit=1` is routine, and a one-case run scoring 1.0 still
    took rank 1 on the local board.
    """

    class Benchmark:
        id = "ifeval"
        title = "IFEval"
        description = "Deterministic instruction following"
        revision = "revision-from-engine"
        case_count = 541

    assert json.loads(scoreboard_seed_json([Benchmark()]))[0]["case_count"] == 541


def test_the_local_projection_omits_an_absent_case_count() -> None:
    # Keep the local JSON projection sparse, like the HTTP catalogue. Once parsed as an
    # authoritative engine_row, absence becomes None and clears any stale stored scope.
    class Benchmark:
        id = "ifeval"
        title = "IFEval"
        description = "Deterministic instruction following"
        revision = "revision-from-engine"

    assert "case_count" not in json.loads(scoreboard_seed_json([Benchmark()]))[0]


# FEATURE: OME-1169 — the local stack refuses a foreign database setting and prints the
# effective gateway config in the ready banner.


def test_up_refuses_a_foreign_gateway_database_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # INVARIANT: the local stack must never silently record into a database other than the
    # one the operator configured — a set AIGATEWAY_DATABASE_URL is refused at boot, not
    # overridden (the 2026-09-09 recording wrote paid rows into sqlite while the operator
    # believed Postgres was in use).
    config = RuntimeConfig(data_dir=tmp_path)
    _stub_runtime_extra(monkeypatch)
    monkeypatch.setenv("AIGATEWAY_DATABASE_URL", "postgresql://operator:pw@db.example/gw")

    with pytest.raises(RuntimeError, match="AIGATEWAY_DATABASE_URL") as refusal:
        cli._up(config, foreground=False)

    # The refusal carries the remediation, not just the diagnosis.
    assert "unset" in str(refusal.value)


def test_up_refuses_a_foreign_gateway_database_url_even_when_adopting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # WHY: adoption is exactly where a stale exported URL bites hardest — the operator
    # re-runs `up`, sees a healthy banner, and keeps believing the wrong database story.
    config = RuntimeConfig(data_dir=tmp_path)
    _running_state(config, {"mode": "bundled", "root": None})
    _healthy_owned_runtime(monkeypatch)
    monkeypatch.setenv("SCREAMINGFACE_RUNTIME_SOURCE", "bundled")
    monkeypatch.setenv("AIGATEWAY_DATABASE_URL", "postgresql://operator:pw@db.example/gw")

    with pytest.raises(RuntimeError, match="AIGATEWAY_DATABASE_URL"):
        cli._up(config, foreground=False)


def test_database_url_redaction_strips_userinfo_and_leaves_sqlite_alone() -> None:
    # INVARIANT: the banner never prints secrets — userinfo is redacted before a database
    # URL leaves the settings object.
    assert (
        server._redact_database_url("postgresql://operator:pw@db.example:5432/gw")
        == "postgresql://***@db.example:5432/gw"
    )
    assert (
        server._redact_database_url("sqlite:///home/dev/.screamingface/aigateway.sqlite3")
        == "sqlite:///home/dev/.screamingface/aigateway.sqlite3"
    )


def test_gateway_config_summary_reflects_the_constructed_settings() -> None:
    # WHY sourced from the settings object and not the shell: the OME-1098 flake was an env
    # var that never reached the child — only the constructed settings tell the truth.
    class Secret:
        def get_secret_value(self) -> str:
            return "postgresql://operator:pw@db.example/gw"

    class Settings:
        database_url = Secret()
        request_cache_enabled = False

    summary = server._gateway_config_summary(Settings())

    assert summary == {
        "database_url": "postgresql://***@db.example/gw",
        "request_cache": "off",
    }


def test_publishing_the_gateway_config_merges_into_owned_state(tmp_path: Path) -> None:
    config = RuntimeConfig(data_dir=tmp_path)
    state: dict[str, object] = {
        "schema_version": 1,
        "pid": 42,
        "owner_token": "secret",
        "services": config.services,
    }
    cli._write_state(config, state)

    cli._publish_gateway_config(
        config, state, {"database_url": "sqlite://x", "request_cache": "on"}
    )

    stored = json.loads(config.state_path.read_text())
    # The merge adds the config without dropping the ownership fields readers rely on.
    assert stored["gateway_config"] == {"database_url": "sqlite://x", "request_cache": "on"}
    assert stored["owner_token"] == "secret"
    assert stored["services"] == config.services


def test_adoption_banner_prints_the_running_stacks_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # STORY: as an operator re-running `up` over a live stack, I see the RUNNING stack's
    # effective config — not what my current shell would produce.
    config = RuntimeConfig(data_dir=tmp_path)
    state: dict[str, object] = {
        "schema_version": 1,
        "pid": 42,
        "owner_token": "secret",
        "services": config.services,
        "source": {"mode": "bundled", "root": None},
        "gateway_config": {"database_url": "sqlite://adopted.sqlite3", "request_cache": "off"},
    }
    cli._write_state(config, state)
    _healthy_owned_runtime(monkeypatch)
    monkeypatch.setenv("SCREAMINGFACE_RUNTIME_SOURCE", "bundled")

    cli._up(config, foreground=False)

    output = capsys.readouterr().out
    assert "gateway db=sqlite://adopted.sqlite3 · request_cache=off" in output


def test_gateway_config_line_is_omitted_for_pre_config_state(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # WHY: a stack started by an older build carries no gateway_config record; the banner
    # must not invent one.
    cli._print_gateway_config({"schema_version": 1})

    assert capsys.readouterr().out == ""


def test_restart_refuses_a_foreign_gateway_database_url_before_stopping_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # INVARIANT: the refusal must fire BEFORE `restart` tears the stack down — a
    # refusal that lands after `_down` leaves the operator with a dead stack instead
    # of a clean error (review finding on PR #891).
    config = RuntimeConfig(data_dir=tmp_path)
    _running_state(config, {"mode": "bundled", "root": None})
    _healthy_owned_runtime(monkeypatch)
    monkeypatch.setenv("SCREAMINGFACE_RUNTIME_SOURCE", "bundled")
    monkeypatch.setenv("AIGATEWAY_DATABASE_URL", "postgresql://operator:pw@db.example/gw")
    monkeypatch.setattr(
        cli,
        "_down",
        lambda _config: pytest.fail("restart reached _down while the environment was refused"),
    )
    args = cli._parser().parse_args(["--data-dir", str(tmp_path), "restart"])

    with pytest.raises(RuntimeError, match="AIGATEWAY_DATABASE_URL"):
        cli._restart(config, args, foreground=False)

    # Refusal means the running stack was left untouched.
    assert config.state_path.exists()


@pytest.mark.parametrize("name", ["missing.toml", "malformed.toml", "world.toml"])
def test_restart_refuses_invalid_runner_config_before_stopping_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    config = RuntimeConfig(data_dir=tmp_path)
    _running_state(config, {"mode": "bundled", "root": None})
    _healthy_owned_runtime(monkeypatch)
    monkeypatch.setenv("SCREAMINGFACE_RUNTIME_SOURCE", "bundled")

    bad_config = tmp_path / name
    if name == "malformed.toml":
        bad_config.write_text("invalid [ [ toml")
    elif name == "world.toml":
        # Syntactically valid TOML, but the WORLD contract is broken: `default_route` names
        # no declared route, so only the Engine loader (not a bare tomllib parse) can catch
        # it. This is the case that must never reach `_down` in `restart`.
        bad_config.write_text("[aigateway]\ndefault_route = 7\n")

    monkeypatch.setenv("URL4_RUNNER_CONFIG", str(bad_config))
    monkeypatch.setattr(
        cli,
        "_down",
        lambda _config: pytest.fail("restart reached _down while runner config was refused"),
    )
    args = cli._parser().parse_args(["--data-dir", str(tmp_path), "restart"])

    with pytest.raises(RuntimeError, match=r"runner config is invalid"):
        cli._restart(cli._config(args), args, foreground=False)

    assert config.state_path.exists()


def test_the_local_projection_skips_an_unlisted_benchmark() -> None:
    # INVARIANT (OME-1714): the local board must show what the deployed board shows. The
    # deployed board seeds from the Engine's listing, which skips an Unlisted Benchmark; this
    # twin reads the registry by import, so it has to apply the same skip or a local
    # leaderboard shows a board the real one hides.
    class Listed:
        id = "draco"
        title = "DRACO"
        description = "Research reports"
        revision = "revision-from-engine"
        unlisted = False

    class Unlisted:
        id = "inspect-wmdp_bio"
        title = "WMDP-Bio"
        description = "Hazardous biosecurity knowledge"
        revision = "557c21ed4fcf926e"
        unlisted = True

    class Undeclared:
        # A definition with no `unlisted` attribute at all (the Protocol does not name it) is
        # listed, exactly like `focus`: absent means the default.
        id = "ifeval"
        title = "IFEval"
        description = "Deterministic instruction following"
        revision = "revision-from-engine"

    rows = json.loads(scoreboard_seed_json([Listed(), Unlisted(), Undeclared()]))

    assert [row["id"] for row in rows] == ["draco", "ifeval"]
