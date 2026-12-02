"""Small, escaped HTML fragments for the portal's first response.

INVARIANT: callers supply JSON-mode public response data, after the last visibility check.
These functions do no I/O, so rendering cannot introduce a gap after that check.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any
from urllib.parse import urlsplit


def text(value: object) -> str:
    return html.escape(str(value))


def fill(markup: str, ident: str, content: str, *, hidden: bool = False) -> str:
    """Fill an empty/text-only shell element; nested content is supplied already escaped."""
    pattern = re.compile(rf'(<([\w-]+)\b[^>]*\bid="{re.escape(ident)}"[^>]*>).*?(</\2>)', re.S)

    def replace(match: re.Match[str]) -> str:
        opening = re.sub(r"\s+hidden(?=\s|>)", "", match[1])
        if hidden:
            opening = opening[:-1] + " hidden>"
        return opening + content + match[3]

    result, count = pattern.subn(replace, markup, count=1)
    if count != 1:
        raise RuntimeError(f"Portal shell is missing {ident}")
    return result


def reveal(markup: str, ident: str) -> str:
    pattern = re.compile(rf'(<[\w-]+\b[^>]*\bid="{re.escape(ident)}"[^>]*)(>)')
    return pattern.sub(lambda m: re.sub(r"\s+hidden(?=\s|$)", "", m[1]) + m[2], markup, count=1)


def embed(markup: str, path: str, data: dict[str, Any]) -> str:
    # WHY escape '<': JSON escaping alone allows a submitted </script> to end this element.
    payload = json.dumps({path: data}, ensure_ascii=True, allow_nan=False).replace("<", "\\u003c")
    node = f'<script type="application/json" id="portal-data">{payload}</script>\n'
    return markup.replace("</body>", node + "</body>")


def score(value: float | None) -> str:
    return "—" if value is None else format(value, ".6g")


def safe_url(value: object, *, allow_userinfo: bool = True) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parts = urlsplit(value)
        valid = parts.scheme in {"https", "http"} and bool(parts.netloc)
        if not allow_userinfo and (parts.username or parts.password):
            valid = False
    except ValueError:
        valid = False
    return value if valid else None
