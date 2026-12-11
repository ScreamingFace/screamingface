"""The README section "SyftHub sources": each url4 expression in it parses, and it names the
header, the settings and each failure code (SyftHub route, plan U4, DOC-1).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from screamingface_engine import job_env
from screamingface_engine.config import SYFTHUB_SOURCE_CAPABILITY_ID, Settings
from screamingface_engine.source_credentials import SOURCE_AUTH_HEADER
from screamingface_engine.world import syfthub_source
from url4.core.grammar import parse

README = Path(__file__).resolve().parents[2] / "README.md"
_HEADING = "## SyftHub sources"
_URL4_BLOCK = re.compile(r"```url4\n(.*?)```", re.S)


def _section() -> str:
    """The section text, from its heading up to the next level-2 heading."""
    lines = README.read_text(encoding="utf-8").splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith(_HEADING)]
    assert starts, f"README.md has no {_HEADING!r} section"
    start = starts[0]
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
        len(lines),
    )
    return "\n".join(lines[start:end])


def _expressions() -> list[str]:
    """Each non-empty line of each ```url4 block of the section."""
    return [
        line.strip()
        for block in _URL4_BLOCK.findall(_section())
        for line in block.splitlines()
        if line.strip()
    ]


def test_the_readme_has_a_syfthub_sources_section() -> None:
    """DOC-1: the section exists."""
    assert _section().startswith(_HEADING)


def test_each_url4_expression_of_the_section_parses() -> None:
    """DOC-1: the section shows the forms of spec D2, and each one parses with the url4 package."""
    expressions = _expressions()
    assert len(expressions) >= 8
    for expression in expressions:
        parse(expression)  # raises on an expression that does not parse


def test_the_section_names_the_header_the_settings_and_each_failure_code() -> None:
    """DOC-1: the header, the two settings, the chart values and each failure code are named."""
    section = _section()
    names = [
        SOURCE_AUTH_HEADER,
        job_env.SYFTHUB_URL,
        job_env.SYFTHUB_SPACE_URL,
        "config.syfthubUrl",
        "config.syfthubSpaceUrl",
        "malformed_header",
        syfthub_source.REQUEST_INVALID,
        syfthub_source.FROZEN_COPY_UNSUPPORTED,
        syfthub_source.UNCONFIGURED,
        syfthub_source.CREDENTIAL_MISSING,
        syfthub_source.CREDENTIAL_REFUSED,
        syfthub_source.SOURCE_UNAVAILABLE,
        syfthub_source.UNAVAILABLE,
    ]
    missing = [name for name in names if name not in section]
    assert missing == []


# --- the parts of the section for a recipe source of the sf client --------------------------

_ADVERTISED = re.compile(r"URL4_CLOUD_ADVERTISED_CAPABILITIES='(\[[^']*\])'")


def test_the_section_names_the_capability_and_its_setting() -> None:
    """The section names the capability id, the setting that advertises it, and the local form."""
    section = _section()
    names = [SYFTHUB_SOURCE_CAPABILITY_ID, "URL4_CLOUD_ADVERTISED_CAPABILITIES", "screamingface up"]
    missing = [name for name in names if name not in section]
    assert missing == []


def test_each_advertised_value_of_the_section_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each value of the setting that the section shows starts the Engine Settings, and it
    advertises the SyftHub source id."""
    monkeypatch.delenv("URL4_CLOUD_ADVERTISED_CAPABILITIES", raising=False)
    values = _ADVERTISED.findall(_section())
    assert values, "the section shows no value of URL4_CLOUD_ADVERTISED_CAPABILITIES"
    for value in values:
        settings = Settings(advertised_capabilities=value)
        assert SYFTHUB_SOURCE_CAPABILITY_ID in settings.advertised_capabilities, value


def test_the_section_states_the_envelope_rule() -> None:
    """The section says that the route reads the last user message of an input envelope."""
    section = _section()
    assert "last user message" in section
    assert "envelope" in section


def test_the_section_states_the_run_stop() -> None:
    """The section says that a credential code stops a benchmark run at the first Case."""
    section = _section()
    names = ["first Case", syfthub_source.CREDENTIAL_MISSING, syfthub_source.CREDENTIAL_REFUSED]
    missing = [name for name in names if name not in section]
    assert missing == []


def test_the_section_names_each_door_of_the_sf_client() -> None:
    """The section names the recipe doors of the sf client that send a source token."""
    section = _section()
    missing = [name for name in ("recipe.chat", "sf.evaluate", "fetch") if name not in section]
    assert missing == []


def test_the_section_uses_the_names_of_the_sf_client() -> None:
    """The section names the connect call and the source value that the sf client has."""
    section = _section()
    names = ('sf.connect("syfthub", api_key=...)', "sf.DataSource", "DataSource.fetch")
    missing = [name for name in names if name not in section]
    assert missing == []


def test_the_section_names_no_ticket_and_no_secret_claim() -> None:
    """The section names no ticket outside its `Epic:` line.

    The section also does not say that the token is sealed or encrypted.
    """
    section = _section()
    # WHY: the section names its epic on its 'Epic:' line, as the other sections of the README do.
    outside_epic_line = re.sub(r"Epic: OME-\d+", "", section)
    assert re.findall(r"\bOME-\d+\b", outside_epic_line) == []
    lowered = section.lower()
    assert "encrypt" not in lowered
    assert "sealed" not in lowered
