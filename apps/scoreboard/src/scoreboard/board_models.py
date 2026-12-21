"""OME-1903: native fusion-model disclosure, usable without browser scripts."""

from typing import Any

from .page_data import text


def model_details(row: dict[str, Any]) -> str:
    if row.get("external") or row.get("candidate_kind") != "fusion":
        return ""
    models = row.get("declared_models")
    routes = (
        list(dict.fromkeys(m for m in models if isinstance(m, str) and m.strip()))
        if isinstance(models, list)
        else []
    )
    if not routes:
        return '<span class="model-details-unavailable meta">Models unavailable</span>'
    count = len(routes)
    label = f"{count} declared model{'s' if count != 1 else ''}"
    items = "".join(_model_item(route) for route in routes)
    return (
        '<details class="model-details">'
        f'<summary>{label}</summary><ul class="model-details__list">{items}</ul>'
        '<p class="model-details__note meta">Declared by the submitter; not verified execution.</p>'
        "</details>"
    )


def _model_item(route: str) -> str:
    # WHY: shorten presentation only; different routing providers remain distinct declarations.
    label = route.removeprefix("openrouter/") or route
    return f'<li><code title="{text(route)}">{text(label)}</code></li>'
