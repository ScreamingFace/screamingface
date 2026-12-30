"""What the Engine chart renders for its capability advertisement and prepared Router inputs.

Called by `verify_chart_wiring.py`, which passes its own `check`.

WHY `config.py` is parsed and never imported: the chart lane has PyYAML and no Engine
environment. The Engine's own tests feed the rendered values to the live `Settings`.
"""

from __future__ import annotations

import ast
import base64
import binascii
import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
ENGINE = REPO / "apps/screamingface-engine"
CHART = ENGINE / "deploy/helm"
CONFIG = ENGINE / "src/screamingface_engine/config.py"

RELEASE = "url4-cloud"
FULLNAME = f"{RELEASE}-{RELEASE}"
CAPS_VAR = "URL4_CLOUD_ADVERTISED_CAPABILITIES"
FLEET_VAR = "URL4_CLOUD_PREPARED_INPUT_FLEET_ENABLED"
KEY_VAR = "URL4_CLOUD_PREPARED_INPUT_GRANT_KEY"
SECRET_SUFFIX = "prepared-input-grant-key"
GENERATED = f"{FULLNAME}-{SECRET_SUFFIX}"
CHECKSUM = f"checksum/{SECRET_SUFFIX}"
APP_ONLY = (CAPS_VAR, FLEET_VAR, KEY_VAR, SECRET_SUFFIX)

BASE_ID = "router-v1"
INPUT_REF_ID = "router-input-ref-v1"
DEV_ROUTER = (BASE_ID, "router-placement-v1", "classify-frozen-copy-v1")

RUNS_ON = "database.existingSecret=ci-placeholder-db"
FLEET_ON = "preparedInputs.fleetEnabled=true"
OWN_SECRET = "preparedInputs.grantKey.existingSecret"
OWN_KEY = "preparedInputs.grantKey.existingSecretKey"

Check = Callable[[bool, str], None]
Doc = dict[str, Any]


def _capabilities(*ids: str) -> str:
    return f"config.advertisedCapabilities={{{','.join(ids)}}}"


# WHY `--set-json`: `--set key={}` renders a list holding one empty string, not an empty list.
OPT_OUT = ("--set-json", "config.advertisedCapabilities=[]")
FULL = (RUNS_ON, FLEET_ON, _capabilities(BASE_ID, INPUT_REF_ID))


# --- the Engine's config, read with `ast` ---------------------------------------------


def _assigned(module: ast.Module) -> dict[str, ast.expr]:
    """Every module-level name that is assigned a value, plain or annotated."""
    found: dict[str, ast.expr] = {}
    for node in module.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value
        elif (
            isinstance(node, ast.AnnAssign)
            and node.value is not None
            and isinstance(node.target, ast.Name)
        ):
            found[node.target.id] = node.value
    return found


def _string(node: ast.expr | None, names: dict[str, ast.expr]) -> str:
    """The text of a string literal, or of the constant a name refers to."""
    if isinstance(node, ast.Name):
        node = names[node.id]
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    raise ValueError("config.py: expected a string constant")


def _string_set(node: ast.expr, names: dict[str, ast.expr]) -> set[str]:
    """The members of a `frozenset({...})` call.

    INVARIANT: any other shape raises, so a rewritten constant fails here, not reads empty.
    """
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "frozenset"
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Set)
    ):
        return {_string(item, names) for item in node.args[0].elts}
    raise ValueError("config.py: expected frozenset({...})")


def engine_capabilities() -> tuple[set[str], dict[str, set[str]]]:
    """`RECOGNIZED_CAPABILITY_IDS` and `_CAPABILITY_DEPENDENCIES` from the Engine's source."""
    names = _assigned(ast.parse(CONFIG.read_text(encoding="utf-8")))
    dependencies = names["_CAPABILITY_DEPENDENCIES"]
    if not isinstance(dependencies, ast.Dict):
        raise TypeError("config.py: _CAPABILITY_DEPENDENCIES is not a dict literal")
    return _string_set(names["RECOGNIZED_CAPABILITY_IDS"], names), {
        _string(key, names): _string_set(value, names)
        for key, value in zip(dependencies.keys, dependencies.values, strict=True)
    }


# --- the chart ------------------------------------------------------------------------


def _helper_json(name: str) -> Any:
    """The JSON body of one named template in `_helpers.tpl`."""
    text = (CHART / "templates/_helpers.tpl").read_text(encoding="utf-8")
    pattern = rf'define "screamingface-engine\.{name}" -}}}}\n(.*?)\n{{{{- end'
    found = re.search(pattern, text, re.DOTALL)
    if found is None:
        raise ValueError(f"_helpers.tpl: no {name} template")
    return json.loads(found.group(1))


def _helm(
    *settings: str, flags: tuple[str, ...] = ()
) -> subprocess.CompletedProcess[str]:
    args = ["helm", "template", RELEASE, str(CHART), *flags]
    for setting in ("config.natsUrl=nats://nats.example:4222", *settings):
        args += ["--set", setting]
    return subprocess.run(args, capture_output=True, text=True, check=False)


def _render(*settings: str, flags: tuple[str, ...] = ()) -> list[Doc]:
    result = _helm(*settings, flags=flags)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def _find(docs: list[Doc], kind: str, name: str) -> Doc | None:
    for doc in docs:
        if doc["kind"] == kind and doc["metadata"]["name"] == name:
            return doc
    return None


def _named(docs: list[Doc], kind: str, name: str) -> Doc:
    doc = _find(docs, kind, name)
    if doc is None:
        raise AssertionError(f"no {kind} {name} in the rendered chart")
    return doc


def _app_config(docs: list[Doc]) -> dict[str, str]:
    data: dict[str, str] = _named(docs, "ConfigMap", FULLNAME)["data"]
    return data


def _advertised(docs: list[Doc]) -> tuple[Any, str | None]:
    data = _app_config(docs)
    return json.loads(data.get(CAPS_VAR, "null")), data.get(FLEET_VAR)


def _key_ref(docs: list[Doc]) -> tuple[str, str] | None:
    """The (Secret, key) the App reads its grant key from, or None when it reads none."""
    pod = _named(docs, "Deployment", FULLNAME)["spec"]["template"]["spec"]
    for entry in pod["containers"][0]["env"]:
        if entry["name"] == KEY_VAR:
            ref = entry["valueFrom"]["secretKeyRef"]
            return ref["name"], ref["key"]
    return None


def _checksum(docs: list[Doc]) -> str | None:
    template = _named(docs, "Deployment", FULLNAME)["spec"]["template"]
    checksum: str | None = template["metadata"]["annotations"].get(CHECKSUM)
    return checksum


def _key_bytes(secret: Doc) -> int:
    """How many bytes the generated key decodes to; 0 when it is not base64."""
    try:
        return len(base64.b64decode(secret["stringData"][KEY_VAR], validate=True))
    except (KeyError, binascii.Error):
        return 0


# --- the checks -----------------------------------------------------------------------


def _verify_drift(check: Check, dependencies: dict[str, set[str]]) -> None:
    recognized, _ = engine_capabilities()
    schema = json.loads((CHART / "values.schema.json").read_text(encoding="utf-8"))
    config = schema["properties"]["config"]["properties"]
    enum = config["advertisedCapabilities"]["items"]["enum"]
    check(
        sorted(enum) == sorted(recognized),
        "engine: the advertisedCapabilities enum equals config.py's recognized IDs",
    )
    check(
        sorted(_helper_json("recognizedCapabilities")) == sorted(recognized),
        "engine: the template guard's IDs equal config.py's recognized IDs",
    )
    charted = _helper_json("capabilityDependencies")
    check(
        {key: set(value) for key, value in charted.items()} == dependencies,
        "engine: the template guard's dependencies equal config.py's",
    )


def _verify_dormant_and_router(check: Check) -> None:
    default = _render()
    check(
        _advertised(default) == (list(DEV_ROUTER), "false")
        and _key_ref(default) is None
        and _find(default, "Secret", GENERATED) is None,
        "engine: by default the Router capabilities are advertised, the fleet switch is off "
        "and no key exists",
    )
    opt_out = _render(flags=OPT_OUT)
    check(
        _advertised(opt_out) == ([], "false")
        and _key_ref(opt_out) is None
        and _find(opt_out, "Secret", GENERATED) is None,
        "engine: an explicit [] opts out: nothing is advertised, the fleet switch is off "
        "and no key exists",
    )
    router = _render(_capabilities(*DEV_ROUTER))
    check(
        _advertised(router) == (list(DEV_ROUTER), "false") and _key_ref(router) is None,
        "engine: Router capabilities are advertised in order, with no prepared inputs",
    )


def _verify_grant_key(check: Check) -> None:
    generated = _render(*FULL)
    secret = _named(generated, "Secret", GENERATED)
    check(
        _advertised(generated) == ([BASE_ID, INPUT_REF_ID], "true")
        and _key_ref(generated) == (GENERATED, KEY_VAR)
        and _key_bytes(secret) == 32,
        "engine: prepared inputs give the App a generated 32-byte grant key",
    )
    check(
        secret["metadata"]["annotations"].get("helm.sh/resource-policy") == "keep"
        and _checksum(generated) is not None,
        "engine: the generated grant key outlives an uninstall and its checksum is on the App",
    )
    renamed = _render(*FULL, f"{OWN_KEY}=other")
    check(
        _key_ref(renamed) == (GENERATED, KEY_VAR)
        and _key_bytes(_named(renamed, "Secret", GENERATED)) == 32,
        "engine: existingSecretKey without existingSecret leaves the generated key's name alone",
    )


def _verify_own_secret(check: Check) -> None:
    def own(name: str, key: str) -> list[Doc]:
        return _render(*FULL, f"{OWN_SECRET}={name}", f"{OWN_KEY}={key}")

    first = own("key-1", "k")
    check(
        _key_ref(first) == ("key-1", "k") and _find(first, "Secret", GENERATED) is None,
        "engine: an operator's own grant key Secret is referenced and none is generated",
    )
    checksums = {
        _checksum(docs) for docs in (first, own("key-2", "k"), own("key-1", "k2"))
    }
    check(
        _checksum(own("key-1", "k")) == _checksum(first)
        and None not in checksums
        and len(checksums) == 3,
        "engine: the App rolls when the grant key Secret's name or key changes, and only then",
    )
    off = _render(RUNS_ON, f"{OWN_SECRET}=key-1")
    check(
        _key_ref(off) is None and _find(off, "Secret", GENERATED) is None,
        "engine: with the fleet switch off a named grant key Secret reaches no pod",
    )


def _verify_refusals(check: Check, dependencies: dict[str, set[str]]) -> None:
    def refused(reason: str, *settings: str, flags: tuple[str, ...] = ()) -> None:
        """INVARIANT: the error must name its reason, so an unrelated failure is no pass."""
        result = _helm(*settings, flags=flags)
        check(
            result.returncode != 0 and reason in result.stderr,
            f"engine: the render refuses {' '.join((*settings, *flags))}",
        )

    unknown, twice = _capabilities("router-v2"), _capabilities(BASE_ID, BASE_ID)
    refused("advertisedCapabilities", unknown)
    refused("advertisedCapabilities", twice)
    # WHY again without the schema: it answers first, and an install may skip it.
    no_schema = ("--skip-schema-validation",)
    refused("unknown capability ID", unknown, flags=no_schema)
    refused("names a capability ID twice", twice, flags=no_schema)
    for dependent in sorted(dependencies):
        reason = f"{dependent} requires {BASE_ID}"
        refused(reason, RUNS_ON, FLEET_ON, _capabilities(dependent))
    refused(
        "requires preparedInputs.fleetEnabled=true",
        RUNS_ON,
        _capabilities(BASE_ID, INPUT_REF_ID),
    )
    refused("requires database.existingSecret", FLEET_ON)
    refused("existingSecretKey must name", *FULL, f"{OWN_SECRET}=key-1", f"{OWN_KEY}=")


def _verify_isolation(check: Check) -> None:
    """INVARIANT: only the App holds the grant key, and only it reads the two settings."""
    docs = _render(*FULL)
    for kind, name in (
        ("Deployment", f"{FULLNAME}-runner"),
        ("ConfigMap", f"{FULLNAME}-runner-env"),
        ("Job", f"{FULLNAME}-migrate"),
    ):
        text = yaml.safe_dump(_named(docs, kind, name))
        leaked = [word for word in APP_ONLY if word in text]
        check(
            not leaked,
            f"engine: {kind} {name} names no prepared-input setting (got {leaked})",
        )
    for template in ("deployment-runner", "configmap-runner-env", "job-migrate"):
        source = (CHART / f"templates/{template}.yaml").read_text(encoding="utf-8")
        check(
            not any(word in source for word in APP_ONLY),
            f"engine: {template}.yaml names no prepared-input setting on any branch",
        )


def verify(check: Check) -> None:
    """Run every check of this module, reporting each through ``check``."""
    _, dependencies = engine_capabilities()
    _verify_drift(check, dependencies)
    _verify_dormant_and_router(check)
    _verify_grant_key(check)
    _verify_own_secret(check)
    _verify_refusals(check, dependencies)
    _verify_isolation(check)
