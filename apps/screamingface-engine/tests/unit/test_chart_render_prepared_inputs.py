"""The chart gives the App, and only the App, its capability advertisement, the prepared-input
fleet switch and the grant key (C12, C14).

WHY split: the drift checks compare the chart's files with the live config and need no helm, so
they run everywhere; the render checks feed what helm wrote into the code that reads it.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from screamingface_engine import config
from screamingface_engine.config import Settings
from screamingface_engine.runs.prepared_grant import grant_key
from screamingface_engine.runs.prepared_input_serving import PreparedInputConfigError
from screamingface_engine.runs.prepared_wiring import check_fleet_switch

_CHART = Path(__file__).resolve().parents[2] / "deploy" / "helm"
_RELEASE = "url4-cloud"
_NATS = "config.natsUrl=nats://nats.example:4222"
_RUNS_ON = "database.existingSecret=engine-db"
_FLEET_ON = "preparedInputs.fleetEnabled=true"
_OWN_SECRET = "preparedInputs.grantKey.existingSecret"
_OWN_KEY = "preparedInputs.grantKey.existingSecretKey"

_CAPS_VAR = "URL4_CLOUD_ADVERTISED_CAPABILITIES"
_FLEET_VAR = "URL4_CLOUD_PREPARED_INPUT_FLEET_ENABLED"
_KEY_VAR = "URL4_CLOUD_PREPARED_INPUT_GRANT_KEY"
_SECRET_SUFFIX = "prepared-input-grant-key"
_CHECKSUM = f"checksum/{_SECRET_SUFFIX}"
_APP_ONLY = (_CAPS_VAR, _FLEET_VAR, _KEY_VAR, _SECRET_SUFFIX)

_DEV_ROUTER = ["router-v1", "router-placement-v1", "classify-frozen-copy-v1"]
_DEPENDENT = sorted(config._CAPABILITY_DEPENDENCIES)
# WHY `--set-json`: `--set key={}` renders a list holding one empty string, not an empty list.
_OPT_OUT = ("--set-json", "config.advertisedCapabilities=[]")

needs_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="helm is not installed")


def _capabilities(*ids: str) -> str:
    return f"config.advertisedCapabilities={{{','.join(ids)}}}"


def _helm(*settings: str, flags: tuple[str, ...] = ()) -> subprocess.CompletedProcess[str]:
    args = ["helm", "template", _RELEASE, str(_CHART), "--set-string", _NATS, *flags]
    for setting in settings:
        args += ["--set", setting]
    return subprocess.run(args, capture_output=True, text=True, check=False)


def _render(*settings: str, flags: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    result = _helm(*settings, flags=flags)
    assert result.returncode == 0, result.stderr
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def _named(docs: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any]:
    return next(d for d in docs if d["kind"] == kind and d["metadata"]["name"] == name)


def _app(docs: list[dict[str, Any]]) -> dict[str, Any]:
    return _named(docs, "Deployment", "url4-cloud-url4-cloud")


def _app_config(docs: list[dict[str, Any]]) -> dict[str, str]:
    return _named(docs, "ConfigMap", "url4-cloud-url4-cloud")["data"]


def _app_env(docs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    container = _app(docs)["spec"]["template"]["spec"]["containers"][0]
    return {entry["name"]: entry for entry in container["env"]}


def _key_ref(docs: list[dict[str, Any]]) -> tuple[str, str]:
    ref = _app_env(docs)[_KEY_VAR]["valueFrom"]["secretKeyRef"]
    return ref["name"], ref["key"]


def _checksum(docs: list[dict[str, Any]], name: str = _CHECKSUM) -> str:
    return _app(docs)["spec"]["template"]["metadata"]["annotations"][name]


def _generated_secrets(docs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        d for d in docs if d["kind"] == "Secret" and d["metadata"]["name"].endswith(_SECRET_SUFFIX)
    ]


def _live_settings(
    monkeypatch: pytest.MonkeyPatch, data: dict[str, str], key: str | None = None
) -> Settings:
    """`Settings` built as the App builds it: from the rendered environment and nothing else."""
    for name in [name for name in os.environ if name.startswith("URL4_CLOUD_")]:
        monkeypatch.delenv(name)
    env = data if key is None else {**data, _KEY_VAR: key}
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return Settings()


def _helper_json(name: str) -> Any:
    text = (_CHART / "templates" / "_helpers.tpl").read_text(encoding="utf-8")
    pattern = rf'define "screamingface-engine\.{name}" -}}}}\n(.*?)\n{{{{- end'
    found = re.search(pattern, text, re.DOTALL)
    assert found is not None, f"no {name} helper"
    return json.loads(found.group(1))


# --- helm-free: the chart's files against the live config ---------------------------------------


def test_the_schema_admits_exactly_the_recognized_capabilities() -> None:
    schema = json.loads((_CHART / "values.schema.json").read_text(encoding="utf-8"))
    field = schema["properties"]["config"]["properties"]["advertisedCapabilities"]

    assert sorted(field["items"]["enum"]) == sorted(config.RECOGNIZED_CAPABILITY_IDS)
    assert (field["type"], field["uniqueItems"]) == ("array", True)


def test_the_template_guard_holds_the_live_ids_and_dependencies() -> None:
    dependencies = {k: frozenset(v) for k, v in _helper_json("capabilityDependencies").items()}

    assert sorted(_helper_json("recognizedCapabilities")) == sorted(
        config.RECOGNIZED_CAPABILITY_IDS
    )
    assert dependencies == dict(config._CAPABILITY_DEPENDENCIES)


def test_the_default_values_are_dormant_in_the_live_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dormant means prepared inputs: the Router IDs that need no other setting are advertised."""
    values = yaml.safe_load((_CHART / "values.yaml").read_text(encoding="utf-8"))
    prepared = values["preparedInputs"]
    settings = _live_settings(
        monkeypatch,
        {
            _CAPS_VAR: json.dumps(values["config"]["advertisedCapabilities"]),
            _FLEET_VAR: json.dumps(prepared["fleetEnabled"]),
        },
    )

    assert settings.advertised_capabilities == _DEV_ROUTER
    assert "router-input-ref-v1" not in settings.advertised_capabilities
    assert "syfthub-source-v1" not in settings.advertised_capabilities
    assert settings.prepared_input_fleet_enabled is False
    assert prepared["grantKey"] == {"existingSecret": "", "existingSecretKey": _KEY_VAR}


def test_32_random_bytes_in_base64_are_a_usable_grant_key() -> None:
    """`randBytes 32` writes base64 text, and `grant_key` signs with that text undecoded."""
    assert grant_key(base64.b64encode(os.urandom(32)).decode("ascii")) is not None


# --- helm: accepted values ----------------------------------------------------------------------


@needs_helm
def test_the_default_render_is_dormant(monkeypatch: pytest.MonkeyPatch) -> None:
    """Dormant means prepared inputs: the Router IDs are on, the fleet switch and key are not."""
    docs = _render()
    settings = _live_settings(monkeypatch, _app_config(docs))

    assert settings.advertised_capabilities == _DEV_ROUTER
    assert settings.prepared_input_fleet_enabled is False
    check_fleet_switch(settings, hosted=True)
    assert _KEY_VAR not in _app_env(docs)
    assert _generated_secrets(docs) == []


@needs_helm
def test_an_empty_advertisement_opts_out_of_the_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    docs = _render(flags=_OPT_OUT)
    settings = _live_settings(monkeypatch, _app_config(docs))

    assert settings.advertised_capabilities == []
    assert settings.prepared_input_fleet_enabled is False
    check_fleet_switch(settings, hosted=True)
    assert _KEY_VAR not in _app_env(docs)
    assert _generated_secrets(docs) == []


@needs_helm
def test_the_cloud_values_keep_the_default_advertisement(monkeypatch: pytest.MonkeyPatch) -> None:
    docs = _render(
        "gateway.parentRef.name=ci-gateway",
        "gateway.cloudflareAccess.teamDomain=ci.cloudflareaccess.com",
        "gateway.cloudflareAccess.audience=ci-aud",
        "config.aigatewayBaseUrl=http://aigateway.example:9105",
        flags=("-f", str(_CHART / "values-cloud.yaml")),
    )
    settings = _live_settings(monkeypatch, _app_config(docs))

    assert settings.advertised_capabilities == _DEV_ROUTER
    assert settings.prepared_input_fleet_enabled is False
    assert _KEY_VAR not in _app_env(docs)
    assert _generated_secrets(docs) == []


@needs_helm
def test_router_capabilities_need_no_prepared_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    docs = _render(_capabilities(*_DEV_ROUTER))
    settings = _live_settings(monkeypatch, _app_config(docs))

    assert settings.advertised_capabilities == _DEV_ROUTER
    check_fleet_switch(settings, hosted=True)
    assert _KEY_VAR not in _app_env(docs)
    assert _generated_secrets(docs) == []


@needs_helm
def test_the_generated_key_reaches_the_app_and_passes_its_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    docs = _render(_RUNS_ON, _FLEET_ON, _capabilities("router-v1", "router-input-ref-v1"))
    name, key = _key_ref(docs)
    secret = _named(docs, "Secret", name)
    value = secret["stringData"][key]
    settings = _live_settings(monkeypatch, _app_config(docs), value)

    assert key == _KEY_VAR
    assert len(base64.b64decode(value, validate=True)) == 32
    assert secret["metadata"]["annotations"]["helm.sh/resource-policy"] == "keep"
    assert settings.prepared_input_fleet_enabled is True
    check_fleet_switch(settings, hosted=True)
    assert grant_key(settings.prepared_input_grant_key) is not None
    assert _checksum(docs)


@needs_helm
def test_the_fleet_switch_goes_on_before_anything_is_advertised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rollout order (`Settings.prepared_input_fleet_enabled`): the switch, then the ID."""
    docs = _render(_RUNS_ON, _FLEET_ON, flags=_OPT_OUT)
    settings = _live_settings(monkeypatch, _app_config(docs))

    assert settings.prepared_input_fleet_enabled is True
    assert settings.advertised_capabilities == []


@needs_helm
def test_an_operators_own_secret_is_used_and_none_is_generated() -> None:
    docs = _render(_RUNS_ON, _FLEET_ON, f"{_OWN_SECRET}=my-key", f"{_OWN_KEY}=k")

    assert _key_ref(docs) == ("my-key", "k")
    assert _generated_secrets(docs) == []


@needs_helm
def test_a_key_name_set_without_a_secret_still_reads_the_generated_one() -> None:
    docs = _render(_RUNS_ON, _FLEET_ON, f"{_OWN_KEY}=other")
    name, key = _key_ref(docs)

    assert key == _KEY_VAR
    assert key in _named(docs, "Secret", name)["stringData"]


@needs_helm
def test_an_own_secret_with_the_switch_off_stays_unused() -> None:
    """WHY accepted, as for `database.emailKey`: a rollback turns the switch off alone, and must
    not be refused because the values still name the Secret."""
    docs = _render(_RUNS_ON, f"{_OWN_SECRET}=my-key")

    assert _KEY_VAR not in _app_env(docs)
    assert _generated_secrets(docs) == []


@needs_helm
def test_the_app_rolls_when_the_key_source_changes() -> None:
    def checksum(name: str, key: str) -> str:
        return _checksum(_render(_RUNS_ON, _FLEET_ON, f"{_OWN_SECRET}={name}", f"{_OWN_KEY}={key}"))

    first = checksum("key-1", "k")
    assert checksum("key-1", "k") == first
    assert len({first, checksum("key-2", "k"), checksum("key-1", "k2")}) == 3
    # Without a cluster to read, each render mints a key, so a changed key changes the checksum.
    assert _checksum(_render(_RUNS_ON, _FLEET_ON)) != _checksum(_render(_RUNS_ON, _FLEET_ON))


@needs_helm
def test_the_app_rolls_when_the_advertisement_changes() -> None:
    dormant = _checksum(_render(), "checksum/config")

    assert _checksum(_render(_capabilities("router-v1")), "checksum/config") != dormant


@needs_helm
@pytest.mark.parametrize("own", [False, True], ids=["generated", "own-secret"])
def test_nothing_but_the_app_sees_these_settings(own: bool) -> None:
    """INVARIANT (C14): only the App holds the grant key; no worker or migrate Job names any."""
    extra = [f"{_OWN_SECRET}=x-{_SECRET_SUFFIX}"] if own else []
    docs = _render(_RUNS_ON, _FLEET_ON, _capabilities("router-v1", "router-input-ref-v1"), *extra)
    app_objects = [_app(docs), _named(docs, "ConfigMap", "url4-cloud-url4-cloud")]
    others = [d for d in docs if d not in app_objects + _generated_secrets(docs)]

    names = {(d["kind"], d["metadata"]["name"]) for d in others}
    assert ("Deployment", "url4-cloud-url4-cloud-runner") in names
    assert ("ConfigMap", "url4-cloud-url4-cloud-runner-env") in names
    assert ("Job", "url4-cloud-url4-cloud-migrate") in names
    leaks = [
        (d["metadata"]["name"], text)
        for d in others
        for text in _APP_ONLY
        if text in yaml.safe_dump(d)
    ]
    assert leaks == []


# --- helm: refused values -----------------------------------------------------------------------


@needs_helm
@pytest.mark.parametrize("flags", [(), ("--skip-schema-validation",)], ids=["schema", "template"])
@pytest.mark.parametrize("ids", [("router-v2",), ("router-v1", "router-v1")])
def test_unknown_and_duplicate_ids_are_refused(
    ids: tuple[str, ...], flags: tuple[str, ...]
) -> None:
    """The template refuses them too: an install may skip the schema."""
    result = _helm(_capabilities(*ids), flags=flags)

    assert result.returncode != 0
    assert "advertisedCapabilities" in result.stderr


@needs_helm
@pytest.mark.parametrize("dependent", _DEPENDENT)
def test_a_dependent_id_without_its_base_is_refused(dependent: str) -> None:
    result = _helm(_RUNS_ON, _FLEET_ON, _capabilities(dependent))

    assert result.returncode != 0
    assert f"{dependent} requires router-v1" in result.stderr


@needs_helm
def test_a_null_advertisement_is_refused() -> None:
    """Helm deletes a null value, which would render `null`, and the App refuses to start on it."""
    result = _helm("config.advertisedCapabilities=null")

    assert result.returncode != 0
    assert "config.advertisedCapabilities must be a list" in result.stderr


@needs_helm
def test_prepared_inputs_by_reference_need_the_fleet_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The render refuses exactly what `check_fleet_switch` would refuse at the App's start."""
    ids = ["router-v1", "router-input-ref-v1"]
    result = _helm(_RUNS_ON, _capabilities(*ids))
    settings = _live_settings(monkeypatch, {_CAPS_VAR: json.dumps(ids), _FLEET_VAR: "false"})

    assert result.returncode != 0
    assert "preparedInputs.fleetEnabled" in result.stderr
    with pytest.raises(PreparedInputConfigError):
        check_fleet_switch(settings, hosted=True)


@needs_helm
@pytest.mark.parametrize(
    ("settings", "message"),
    [
        pytest.param((_FLEET_ON,), "requires database.existingSecret", id="runs-off"),
        pytest.param(
            (_RUNS_ON, _FLEET_ON, f"{_OWN_SECRET}=my-key", f"{_OWN_KEY}="),
            "existingSecretKey must name",
            id="own-secret-without-key-name",
        ),
    ],
)
def test_an_incomplete_prepared_inputs_block_is_refused(
    settings: tuple[str, ...], message: str
) -> None:
    result = _helm(*settings)

    assert result.returncode != 0
    assert message in result.stderr
