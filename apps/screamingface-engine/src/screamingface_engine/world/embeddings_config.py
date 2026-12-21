"""Runner settings of the similarity vote embedding server (OME-2183, unit 2).

FEATURE: the similarity vote calls an OpenAI-compatible embedding server. This module reads its
three deploy-time names (`screamingface_engine.job_env`, contracts C11) into one value, or into a
refusal that names the setting that is not valid. Pure: no I/O, no logging.
INVARIANT: a blank value is no value. With no base URL the server is disabled and the key and the
price are ignored, with no refusal. The key is never sent over plain HTTP to a host that is not a
numeric loopback address. A price is plain decimal text, zero or more. The key never appears in a
repr or a message.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from screamingface_engine import job_env
from screamingface_engine.network_policy import is_numeric_loopback_url


@dataclass(frozen=True, slots=True)
class EmbeddingsConfig:
    """The similarity vote embedding server, as the runner environment states it."""

    base_url: str | None = None
    # INVARIANT: a secret; excluded from repr so a log or traceback of the config never shows it.
    api_key: str | None = field(default=None, repr=False)
    price_usd_per_million_tokens: Decimal | None = None
    # The env name whose value is not valid; None means every value given is valid.
    refused_setting: str | None = None

    @property
    def state(self) -> Literal["enabled", "disabled", "refused"]:
        if self.refused_setting is not None:
            return "refused"
        return "disabled" if self.base_url is None else "enabled"


def _text(raw: str | None) -> str | None:
    """A stripped value, or `None` when it is blank (the rule of `world.web_tools.tavily_key`)."""
    return (raw or "").strip() or None


# WHY a pattern before `Decimal`: `Decimal()` also reads a sign, an exponent, underscores, NaN,
# Infinity and digits that are not ASCII. The setting is plain decimal text, as the cost text of
# the similarity result is (contracts C4).
_PRICE_TEXT = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def _price(text: str | None) -> tuple[Decimal | None, bool]:
    """The parsed price and whether it is valid. Absent text is valid and gives `None`."""
    if text is None:
        return None, True
    if not _PRICE_TEXT.fullmatch(text):
        return None, False
    return Decimal(text), True


def _refused(base_url: str, api_key: str | None, price_valid: bool) -> str | None:
    """The env name whose value is not valid, or `None`. The URL is checked before the price."""
    # WHY loopback only over plain HTTP: a key may travel to 127.0.0.1 or ::1 (a local server),
    # never to a host name over an unencrypted connection.
    if (
        api_key is not None
        and not base_url.startswith("https://")
        and not is_numeric_loopback_url(base_url)
    ):
        return job_env.EMBEDDINGS_BASE_URL
    if not price_valid:
        return job_env.EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS
    return None


def embeddings_from_env(env: Mapping[str, str]) -> EmbeddingsConfig:
    base_url = (_text(env.get(job_env.EMBEDDINGS_BASE_URL)) or "").rstrip("/") or None
    if base_url is None:
        return EmbeddingsConfig()
    api_key = _text(env.get(job_env.EMBEDDINGS_API_KEY))
    price, price_valid = _price(_text(env.get(job_env.EMBEDDINGS_PRICE_USD_PER_MILLION_TOKENS)))
    return EmbeddingsConfig(
        base_url=base_url,
        api_key=api_key,
        price_usd_per_million_tokens=price,
        refused_setting=_refused(base_url, api_key, price_valid),
    )


__all__ = ["EmbeddingsConfig", "embeddings_from_env"]
