"""The public docs pages show the SyftHub source examples and rules of the README.

FEATURE: SyftHub route. public-docs has no test runner, so this SDK test reads the page sources
from the repo: the API pages Recipes, Chat, Clients and Modules. Each python block of the README
parts "Give a model the documents of a data source" and "Query a SyftHub source" is in its page word
for word. The Clients page shows the evaluate example of the README part too. The test skips when
public-docs is not in the checkout.

STORY: as a developer, I read the Recipes page or the Chat page, copy a source example, and it is
the same code that the README shows and that the README tests compile.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
DOCS = REPO / "public-docs"
PAGES = DOCS / "src/pages/sf-client/api"
RECIPES_PAGE = PAGES / "RecipesPage.vue"
CHAT_PAGE = PAGES / "ChatPage.vue"
CLIENTS_PAGE = PAGES / "ClientsPage.vue"
MODULES_PAGE = PAGES / "ModulesPage.vue"
pytestmark = pytest.mark.skipif(not DOCS.is_dir(), reason="public-docs is not in this checkout")

_README = Path(__file__).resolve().parents[1] / "README.md"
_RECIPE_HEADING = "### Give a model the documents of a data source"
_CHAT_HEADING = "### Query a SyftHub source"
_NEXT_HEADING = re.compile(r"^#{2,3} ", re.MULTILINE)
_CODE = re.compile(r"```python\n(.*?)\n```", re.DOTALL)
_TICKET = re.compile(r"\bOME-\d+\b")
_SOURCE_CONSTANT = re.compile(r"const (source\w*|syftHubSig) = `(.*?)`", re.S)


def _section(heading: str) -> str:
    text = _README.read_text(encoding="utf-8")
    assert text.count(heading + "\n") == 1, f"README.md must have {heading!r} once"
    rest = text[text.index(heading + "\n") + len(heading) :]
    end = _NEXT_HEADING.search(rest)
    return rest if end is None else rest[: end.start()]


def _blocks(heading: str) -> list[str]:
    blocks = _CODE.findall(_section(heading))
    assert blocks, f"README part {heading!r} has no python block"
    return blocks


def test_the_recipes_page_shows_each_example_of_the_readme_part() -> None:
    page = RECIPES_PAGE.read_text(encoding="utf-8")
    for block in _blocks(_RECIPE_HEADING):
        assert block in page, block


def test_the_chat_page_shows_each_source_example_of_the_readme() -> None:
    page = CHAT_PAGE.read_text(encoding="utf-8")
    for block in _blocks(_CHAT_HEADING):
        assert block in page, block


def test_the_clients_page_shows_the_evaluate_example_of_the_readme() -> None:
    page = CLIENTS_PAGE.read_text(encoding="utf-8")
    blocks = [block for block in _blocks(_RECIPE_HEADING) if "sf.evaluate(" in block]
    assert blocks, "the README part has no sf.evaluate example"
    for block in blocks:
        assert block in page, block


def test_the_chat_page_names_recipe_chat_for_the_token() -> None:
    page = CHAT_PAGE.read_text(encoding="utf-8")
    assert "Only on a client and on" not in page
    for phrase in (
        "recipe.chat",
        "last user message",
        "syfthub-source-v1",
        'sf.connect("syfthub", api_key=',
        "for the session",
        "SCREAMINGFACE_SYFTHUB_HOST",
    ):
        assert phrase in page, phrase


def test_the_evaluate_pages_name_the_connection() -> None:
    for page in (CLIENTS_PAGE, MODULES_PAGE):
        text = page.read_text(encoding="utf-8")
        assert 'connect("syfthub", api_key=' in text, page.name
        assert "for the session" in text, page.name


def test_the_recipes_page_names_the_rules() -> None:
    page = RECIPES_PAGE.read_text(encoding="utf-8")
    for phrase in (
        "sf.DataSource(",
        "sf.REQUEST",
        "context=",
        "for tests only",
        "syfthub-source-v1",
        "URL4-Auth-Token",
        "sf.REQUEST&nbsp;|&nbsp;sf.Model",
        "SCREAMINGFACE_SYFTHUB_HOST",
        "The token lasts for the session",
        "query model",
        "gets only the documents",
        "quorum",
        "two Hub calls",
    ):
        assert phrase in page, phrase
    lower = page.lower()
    assert "encrypt" not in lower
    assert "sealed" not in lower


def test_the_recipes_page_shows_the_main_form_first() -> None:
    page = RECIPES_PAGE.read_text(encoding="utf-8")
    part = _part(page, "<h2>SyftHub sources</h2>", ("<h2>",))
    main = part.index('<CodeBlock :code="sourceContext"')
    assert main < part.index('<CodeBlock :code="sourceForms"')


def _part(text: str, start: str, ends: tuple[str, ...]) -> str:
    assert start in text, start
    rest = text[text.index(start) + len(start) :]
    stops = [rest.index(end) for end in ends if end in rest]
    return rest if not stops else rest[: min(stops)]


def test_the_source_text_of_the_pages_names_no_ticket() -> None:
    """The SyftHub text of the pages names no ticket."""
    recipes = RECIPES_PAGE.read_text(encoding="utf-8")
    chat = CHAT_PAGE.read_text(encoding="utf-8")
    clients = CLIENTS_PAGE.read_text(encoding="utf-8")
    modules = MODULES_PAGE.read_text(encoding="utf-8")
    slices = [
        ("RecipesPage section", _part(recipes, "<h2>SyftHub sources</h2>", ("<h2>",))),
        (
            "ChatPage section",
            _part(chat, "<h2>Query a SyftHub source</h2>", ("<h2>", "</template>")),
        ),
    ]
    for name, text in (
        ("RecipesPage", recipes),
        ("ChatPage", chat),
        ("ClientsPage", clients),
        ("ModulesPage", modules),
    ):
        constants = [body for _, body in _SOURCE_CONSTANT.findall(text)]
        if name != "ModulesPage":
            assert constants, f"{name} has no source constant"
        slices += [(f"{name} constant", body) for body in constants]
    for name, text in slices:
        assert _TICKET.search(text) is None, name
