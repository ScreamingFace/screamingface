"""The changelog names each public name and keyword of a SyftHub source in a recipe.

FEATURE: SyftHub sources in the recipes of the sf client
(docs/spec/2026-12-03-syfthub-search-route.md, D16 and D17; plan SE-13 and U15). Offline: the test
reads CHANGELOG.md only.
"""

from __future__ import annotations

from pathlib import Path

_CHANGELOG = Path(__file__).resolve().parents[1] / "CHANGELOG.md"
_LEAD = "* A recipe can read a SyftHub source."
_CHAT_LEAD = (
    "* `client.chat.completions.create` and `sf.chat.completions.create` send the SyftHub token"
)


def _unreleased_added() -> str:
    text = _CHANGELOG.read_text(encoding="utf-8")
    start = text.index("## Unreleased")
    end = text.find("\n## ", start + 1)
    unreleased = text[start:] if end == -1 else text[start:end]
    added = unreleased.index("### Added")
    following = unreleased.find("\n### ", added + 1)
    return unreleased[added:] if following == -1 else unreleased[added:following]


def _entry() -> str:
    section = _unreleased_added()
    assert section.count(_LEAD) == 1, f"Unreleased/Added must have one entry that starts {_LEAD!r}"
    start = section.index(_LEAD)
    end = section.find("\n\n", start)
    return section[start:] if end == -1 else section[start:end]


def _chat_entry() -> str:
    section = _unreleased_added()
    starts = [p for p in section.split("\n\n") if p.startswith(_CHAT_LEAD)]
    assert len(starts) == 1, f"Unreleased/Added must have one entry that starts {_CHAT_LEAD!r}"
    return starts[0]


def test_the_changelog_names_each_new_name_and_keyword() -> None:
    entry = _entry()
    for phrase in (
        "`sf.DataSource(",
        "`sf.REQUEST`",
        "`context=",
        '`sf.connect("syfthub", api_key=...)`',
        "`Client.evaluate`",
        "`AsyncClient.evaluate`",
        "`sf.evaluate`",
        "`recipe.chat.completions.create`",
        "`DataSource.fetch(",
        "`syfthub-source-v1`",
        "`URL4-Auth-Token`",
        "for tests only",
        "`query=sf.Model(",
        "`sf.Model` that writes the query",
        "for the session",
        "No call takes the token as a keyword",
        "`SCREAMINGFACE_SYFTHUB_HOST`",
        "`quorum`",
    ):
        assert phrase in entry, phrase
    flat = " ".join(entry.split())
    assert "A model stage after a source stage gets only the documents" in flat


def test_each_line_of_the_source_entries_is_at_most_100_columns() -> None:
    lines = (_entry() + "\n" + _chat_entry()).splitlines()
    assert [line for line in lines if len(line) > 100] == []


def test_the_entry_makes_no_claim_that_the_token_is_sealed() -> None:
    entry = _entry().lower()
    assert "encrypt" not in entry
    assert "sealed" not in entry
