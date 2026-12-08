"""OME-1920: bounded previews with full linked content in a native disclosure."""

from collections.abc import Sequence

from .page_data import text


def _part(label: str, href: str | None, full_label: str | None = None) -> str:
    if href is None:
        return text(label)
    aria = f' aria-label="{text(full_label)}"' if full_label else ""
    return f'<a href="{text(href)}"{aria}>{text(label)}</a>'


def compact_parts(parts: Sequence[tuple[str, str | None]], limit: int, label: str) -> str:
    full_label = "".join(value for value, _ in parts)
    full = "".join(_part(value, href) for value, href in parts)
    if len(full_label) <= limit:
        return full
    remaining = limit - 1
    preview = []
    for value, href in parts:
        selected = value[:remaining]
        if selected:
            preview.append(_part(selected, href, value))
        remaining -= len(selected)
    return (
        f'<div class="compact-text compact-text--{limit}" title="{text(full_label)}">'
        f'<span class="compact-text__short">{"".join(preview)}</span>'
        '<details class="compact-text__details">'
        f'<summary aria-label="Show full {text(label)}">…</summary>'
        f'<span class="compact-text__full" role="group" aria-label="Full {text(label)}">'
        f"{full}</span></details></div>"
    )
