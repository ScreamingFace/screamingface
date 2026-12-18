"""Evaluation credit survives the initial HTML without implying model authorship."""

from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from scoreboard.board_content import _authors, _external_cells
from tests.unit import test_readable_pages as readable

client = readable.client


@pytest.mark.parametrize(
    "kind",
    [
        "model",
        "fusion",
        "unknown",
        None,
    ],
)
def test_credit_keeps_full_names_and_links(kind: str | None) -> None:
    name = 'Long <contributor> & name "with quotes"'
    row = {
        "candidate_kind": kind,
        "authors": [name],
        "authors_metadata": {name: {"website": "https://example.test/"}},
    }
    root = ET.fromstring("<root>" + _authors(row) + "</root>")
    role = root.find(".//span[@class='credit-role']")
    assert role is None
    full = root.find(".//details/span/a")
    assert full is not None and full.text == name
    assert full.attrib["href"] == "https://example.test/"
    assert root.find(".//contributor") is None


@pytest.mark.parametrize("authors", [None, []])
def test_empty_credit_does_not_add_a_role(authors: list[str] | None) -> None:
    root = ET.fromstring(
        "<root>" + _authors({"candidate_kind": "model", "authors": authors}) + "</root>"
    )
    assert root.text == "—"
    assert list(root) == []


def test_unsafe_website_is_not_linked() -> None:
    root = ET.fromstring(
        "<root>"
        + _authors(
            {
                "candidate_kind": "model",
                "authors": ["alice"],
                "authors_metadata": {"alice": {"website": "javascript:alert(1)"}},
            }
        )
        + "</root>"
    )
    assert root.find(".//a") is None
    assert "".join(root.itertext()) == "alice"


def test_imported_results_still_have_no_credit() -> None:
    assert _external_cells({"spec_id": "external", "score": 0.9})[3] == "—"


def test_ranked_and_history_tables_have_neutral_credit_headings(client: TestClient) -> None:
    class Headings(readable.Page):
        def __init__(self, markup: str) -> None:
            self.headings: list[str] = []
            super().__init__(markup)

        def handle_starttag(self, tag, attrs):
            super().handle_starttag(tag, attrs)
            if tag == "th":
                self.headings.append("")

        def handle_data(self, data):
            super().handle_data(data)
            if self.stack and self.stack[-1][0] == "th":
                self.headings[-1] += data

    board = Headings(client.get("/benchmarks/draco-3pass/").text)
    history = Headings(client.get("/spec.html").text)
    assert board.headings[4].strip() == "Credit"
    assert history.headings[3].strip() == "Credit"


def test_explicit_credit_is_independent_of_submitter() -> None:
    root = ET.fromstring(
        "<root>"
        + _authors({"candidate_kind": "model", "submitted_by": "bob", "authors": ["alice"]})
        + "</root>"
    )
    assert "".join(root.itertext()) == "alice"
    assert root.find(".//div") is None


def test_long_credit_disclosure_uses_neutral_label() -> None:
    root = ET.fromstring(
        "<root>"
        + _authors({"candidate_kind": "fusion", "authors": ["a very long credited contributor"]})
        + "</root>"
    )
    summary = root.find(".//summary")
    assert summary is not None
    assert summary.attrib["aria-label"] == "Show full credit list"
