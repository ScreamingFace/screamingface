from __future__ import annotations

from importlib import resources
from pathlib import Path

import pytest

from screamingface._ui.provider_icons import provider_icon_html

_BRAND_LOGOS = (
    Path(__file__).parents[3].parent.parent / "openmined/screamingface-brand/assets/model-logos"
)


def _vendored(provider: str, name: str) -> str:
    root = resources.files("screamingface._ui")
    return root.joinpath("assets", "provider_icons", provider, name).read_text(encoding="utf-8")


def test_openai_renders_its_real_mark_for_light_and_dark_backgrounds() -> None:
    # FEATURE: sf.connect() connection panel shows a real provider mark, not a monogram.
    html = provider_icon_html("openai")

    assert html is not None
    assert "sf-tile-icon--logo" in html
    assert f"<span class='sf-icon-light'>{_vendored('openai', 'icon.svg')}</span>" in html
    assert f"<span class='sf-icon-dark'>{_vendored('openai', 'icon-dark.svg')}</span>" in html
    assert _vendored("openai", "icon.svg") != _vendored("openai", "icon-dark.svg")


@pytest.mark.skipif(
    not _BRAND_LOGOS.is_dir(),
    reason="screamingface-brand not checked out beside this repo",
)
@pytest.mark.parametrize("name", ["icon.svg", "icon-dark.svg"])
def test_openai_marks_are_verbatim_copies_of_the_brand_repo(name: str) -> None:
    # INVARIANT: SFDS forbids redrawing or recolouring a provider mark.
    assert _vendored("openai", name) == (_BRAND_LOGOS / "openai" / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("provider", ["codex", "antigravity"])
def test_gapped_providers_stay_on_the_monogram(provider: str) -> None:
    # WHY: NOTICE.md forbids substituting another company's mark (OpenAI's for codex).
    assert provider_icon_html(provider) is None
