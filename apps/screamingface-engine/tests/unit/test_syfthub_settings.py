"""The SyftHub settings in the world configuration (SR-5).

WHY these tests: the `/syfthub` route sends the caller's token to the Hub, so the Hub origin and the
one Space origin are read strictly. A plain `http` origin is refused unless nothing crosses a
network. Plan SR-5, spec D7 and D12.
"""

from __future__ import annotations

import tomllib

import pytest
import syfthub.hub

from screamingface_engine import job_env
from screamingface_engine.world.config import (
    DEFAULT_SYFTHUB_URL,
    SyftHubSettings,
    WorldConfigError,
    parse_config,
    url_origin,
)
from screamingface_engine.world.models.registry import EMPTY_MODEL_WORLD

_AIGATEWAY = '[aigateway]\ndefault_route = "/m"\nmodels = ["m"]\n'


def _settings(env: dict[str, str]) -> SyftHubSettings:
    section = parse_config(tomllib.loads(_AIGATEWAY), env, registry=EMPTY_MODEL_WORLD).aigateway
    assert section is not None
    return section.syfthub


def test_the_hub_default_is_the_public_hub_and_no_space_is_set() -> None:
    """SR-5: with no variable set, the Hub is the public Hub and no Space is permitted."""
    assert _settings({}) == SyftHubSettings(hub_url="https://syfthub.openmined.org", space_url=None)
    assert DEFAULT_SYFTHUB_URL == syfthub.hub.DEFAULT_URL


def test_the_world_configuration_reads_both_settings() -> None:
    """SR-5: both settings are read, trimmed, and stored without a trailing slash."""
    settings = _settings(
        {
            job_env.SYFTHUB_URL: "https://hub.test/",
            job_env.SYFTHUB_SPACE_URL: " https://space.test ",
        }
    )
    assert settings.hub_url == "https://hub.test"
    assert settings.space_url == "https://space.test"
    assert settings.credential_key == "hub.test"


def test_a_blank_setting_is_absence() -> None:
    """SR-5: a blank value is the same as an unset variable."""
    settings = _settings({job_env.SYFTHUB_SPACE_URL: "  ", job_env.SYFTHUB_URL: ""})
    assert settings.space_url is None
    assert settings.hub_url == DEFAULT_SYFTHUB_URL


def test_the_credential_key_keeps_the_port_in_lower_case() -> None:
    """SR-5: the credential key is the lower-case host with its port."""
    assert SyftHubSettings(hub_url="https://Hub.Test:8443").credential_key == "hub.test:8443"


@pytest.mark.parametrize("name", [job_env.SYFTHUB_URL, job_env.SYFTHUB_SPACE_URL])
def test_an_http_url_is_refused_for_a_host_that_is_not_loopback(name: str) -> None:
    """SR-5: plain http is refused for a host that is not loopback, outside a local run."""
    with pytest.raises(WorldConfigError, match="https"):
        _settings({name: "http://space.test"})


@pytest.mark.parametrize(
    "value", ["http://127.0.0.1:8080", "http://localhost:9000", "http://[::1]:9000"]
)
def test_an_http_url_is_accepted_for_a_loopback_host(value: str) -> None:
    """SR-5: plain http is accepted for a loopback host, and the trailing slash is dropped."""
    assert _settings({job_env.SYFTHUB_SPACE_URL: value + "/"}).space_url == value


def test_an_http_url_is_accepted_in_a_local_run() -> None:
    """SR-5: plain http is accepted when the run is a local-runtime run."""
    settings = _settings(
        {job_env.SYFTHUB_SPACE_URL: "http://space.test", job_env.LOCAL_RUNTIME: "1"}
    )
    assert settings.space_url == "http://space.test"


@pytest.mark.parametrize(
    "value",
    [
        "https://space.test/api",
        "ftp://space.test",
        "https://user:pw@space.test",
        "https://space.test?x=1",
        "https://space.test#f",
        "space.test",
    ],
)
def test_a_value_that_is_not_an_origin_is_refused(value: str) -> None:
    """SR-5: a value that is not a bare origin is refused when the world is read."""
    with pytest.raises(WorldConfigError):
        _settings({job_env.SYFTHUB_SPACE_URL: value})


def test_the_origin_form_is_lower_case_scheme_and_host() -> None:
    """SR-5: url_origin gives scheme://host[:port] in lower case, with no path or query."""
    assert url_origin("HTTPS://Space.Test:8443/x?y") == "https://space.test:8443"


def test_the_origin_form_drops_the_default_port_of_the_scheme() -> None:
    """SR-5: url_origin drops :443 for https and :80 for http, as httpx does; other ports stay."""
    assert url_origin("https://Space.Test:443/x") == "https://space.test"
    assert url_origin("http://localhost:80") == "http://localhost"
    assert url_origin("http://hub.test:443") == "http://hub.test:443"
    assert url_origin("https://hub.test:4443") == "https://hub.test:4443"


def test_the_credential_key_drops_the_default_port() -> None:
    """SR-5: a Hub set with :443 has the same credential key as the Hub without a port."""
    assert SyftHubSettings(hub_url="https://Hub.Test:443").credential_key == "hub.test"
    assert _settings({job_env.SYFTHUB_URL: "https://hub.test:443"}).credential_key == "hub.test"


def test_the_settings_default_is_the_public_hub() -> None:
    """SR-5: the settings type and the environment reader give the same Hub default."""
    assert SyftHubSettings().hub_url == DEFAULT_SYFTHUB_URL
    assert _settings({}).hub_url == DEFAULT_SYFTHUB_URL


# --- review round of 2026-12-15 ---


@pytest.mark.parametrize(
    ("hub_url", "key"),
    [
        ("https://hub.test", "hub.test"),
        ("https://hub.test", "hub.test:443"),
        ("https://hub.test:443", "hub.test:443"),
        ("http://localhost", "localhost:80"),
        ("https://hub.test:8443", "hub.test:8443"),
    ],
)
def test_the_credential_of_the_hub_is_found_with_or_without_the_default_port(
    hub_url: str, key: str
) -> None:
    """A key with the default port of the Hub scheme names the same Hub as a key with no port."""
    assert SyftHubSettings(hub_url=hub_url).credential({key: "token"}) == "token"


@pytest.mark.parametrize(
    ("hub_url", "key"),
    [
        ("https://hub.test", "hub.test:8443"),
        ("https://hub.test", "hub.test:80"),
        ("https://hub.test:8443", "hub.test"),
        ("https://hub.test", "other.test"),
    ],
)
def test_a_key_for_a_different_host_or_port_gives_no_credential(hub_url: str, key: str) -> None:
    assert SyftHubSettings(hub_url=hub_url).credential({key: "token"}) is None


@pytest.mark.parametrize("name", [job_env.SYFTHUB_URL, job_env.SYFTHUB_SPACE_URL])
@pytest.mark.parametrize(
    "value",
    [
        "https://hub.test:abc",
        "https://hub.test:99999",
        "https://h" + chr(0xFC) + "b.test",  # a host with a letter that is not ASCII
    ],
)
def test_a_bad_port_or_a_host_that_is_not_ascii_is_refused_at_load(name: str, value: str) -> None:
    """A value that httpx cannot call fails when the world is read, and not at the first call."""
    with pytest.raises(WorldConfigError):
        _settings({name: value})
