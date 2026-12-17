"""Runner settings of the similarity vote embedding server (OME-2183, unit 2).

FEATURE: `embeddings_from_env` reads the three deploy-time names (contracts C11) into one value the
similarity vote can use, or a refusal that names the setting. No network, no live service.
INVARIANT defended:
- A blank value is no value; with no base URL the server is disabled and the key and price are
  ignored, with no refusal.
- A key is never sent over plain HTTP to a non-loopback host: the setting is refused.
- A price must be a finite, non-negative decimal; any other text is refused by name.
- The key value never appears in `repr` of the config.
"""

from decimal import Decimal

import pytest

from screamingface_engine import job_env
from screamingface_engine.world.embeddings_config import EmbeddingsConfig, embeddings_from_env

_URL = job_env.EMBEDDINGS_BASE_URL
_KEY = job_env.EMBEDDINGS_API_KEY
_PRICE = job_env.EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS


def test_empty_env_is_disabled_with_nothing_set() -> None:
    config = embeddings_from_env({})
    assert config == EmbeddingsConfig()
    assert config.state == "disabled"
    assert config.base_url is None
    assert config.api_key is None
    assert config.price_usd_per_million_tokens is None
    assert config.refused_setting is None


def test_base_url_loses_its_trailing_slash_and_is_enabled() -> None:
    config = embeddings_from_env({_URL: "https://openrouter.ai/api/"})
    assert config.state == "enabled"
    assert config.base_url == "https://openrouter.ai/api"


def test_https_url_with_key_is_enabled_and_key_stays_out_of_repr() -> None:
    config = embeddings_from_env({_URL: "https://openrouter.ai/api", _KEY: "sk-test-secret"})
    assert config.state == "enabled"
    assert config.api_key == "sk-test-secret"
    assert "sk-test-secret" not in repr(config)


def test_key_over_plain_http_to_a_host_name_is_refused_by_the_url_setting() -> None:
    config = embeddings_from_env({_URL: "http://example.test", _KEY: "sk-test-secret"})
    assert config.state == "refused"
    assert config.refused_setting == "EMBEDDINGS_BASE_URL"
    assert "sk-test-secret" not in repr(config)


def test_key_over_plain_http_to_localhost_is_refused() -> None:
    config = embeddings_from_env({_URL: "http://localhost:8080", _KEY: "sk-test-secret"})
    assert config.state == "refused"
    assert config.refused_setting == "EMBEDDINGS_BASE_URL"


def test_key_over_plain_http_to_a_numeric_loopback_address_is_enabled() -> None:
    config = embeddings_from_env({_URL: "http://127.0.0.1:8080", _KEY: "sk-test-secret"})
    assert config.state == "enabled"
    assert config.base_url == "http://127.0.0.1:8080"


def test_plain_http_without_key_is_enabled_and_the_scheme_is_not_checked() -> None:
    config = embeddings_from_env({_URL: "http://example.test"})
    assert config.state == "enabled"
    assert config.api_key is None


@pytest.mark.parametrize("price", ["abc", "-1", "NaN", "Infinity"])
def test_invalid_price_is_refused_by_the_price_setting(price: str) -> None:
    config = embeddings_from_env({_URL: "https://openrouter.ai/api", _PRICE: price})
    assert config.state == "refused"
    assert config.refused_setting == "EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS"
    assert config.base_url == "https://openrouter.ai/api"


@pytest.mark.parametrize("price", ["1e3", "1_000", "+5", "-0", ".5", "5.", "\u0663"])
def test_a_price_that_is_not_plain_decimal_text_is_refused(price: str) -> None:
    # WHY: Decimal() reads exponents, underscores, signs and digits that are not ASCII; the setting
    # is plain decimal text, as the cost text of the similarity result is (contracts C4).
    config = embeddings_from_env({_URL: "https://openrouter.ai/api", _PRICE: price})
    assert config.state == "refused"
    assert config.refused_setting == "EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS"


def test_zero_price_is_valid() -> None:
    config = embeddings_from_env({_URL: "https://openrouter.ai/api", _PRICE: "0"})
    assert config.state == "enabled"
    assert config.price_usd_per_million_tokens == Decimal("0")


def test_price_is_stripped_before_it_is_parsed() -> None:
    config = embeddings_from_env({_URL: "https://openrouter.ai/api", _PRICE: " 0.02 "})
    assert config.state == "enabled"
    assert config.price_usd_per_million_tokens == Decimal("0.02")


def test_blank_key_is_no_key() -> None:
    config = embeddings_from_env({_URL: "http://example.test", _KEY: "   "})
    assert config.state == "enabled"
    assert config.api_key is None


def test_price_without_url_is_disabled_and_not_refused() -> None:
    config = embeddings_from_env({_PRICE: "abc", _KEY: "sk-test-secret"})
    assert config.state == "disabled"
    assert config.refused_setting is None


def test_the_three_names_are_deploy_time() -> None:
    assert {_URL, _KEY, _PRICE} <= job_env.DEPLOY_TIME
