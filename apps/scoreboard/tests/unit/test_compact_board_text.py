"""The compact view preserves full, escaped evidence and original destinations."""

from xml.etree import ElementTree as ET

import pytest

from scoreboard.board_compact import compact_parts


@pytest.mark.parametrize("limit", [20, 25])
def test_exact_boundary_and_full_link(limit: int) -> None:
    label = "x" * limit
    parts = [(label, "https://example.test/a")]
    plain = ET.fromstring("<root>" + compact_parts(parts, limit, "Name") + "</root>")
    assert plain.find(".//details") is None
    parts = [(label + "y", parts[0][1])]
    clipped = ET.fromstring(compact_parts(parts, limit, "Name"))
    prefix = clipped.find("./span")
    assert prefix is not None
    assert "".join(prefix.itertext()) == label[: limit - 1]
    full = clipped.find("./details/span/a")
    assert full is not None
    assert full.text == parts[0][0]
    assert full.attrib["href"] == parts[0][1]


def test_escaping_and_unicode() -> None:
    label = "😱" * 24 + '<script>&"'
    root = ET.fromstring(compact_parts([(label, "https://example.test/?a=1&b=2")], 25, "Name"))
    assert root.find(".//script") is None
    prefix = root.find("./span/a")
    full = root.find("./details/span/a")
    assert prefix is not None and full is not None
    assert prefix.text == "😱" * 24
    assert full.text == label


def test_author_budget_spans_parts() -> None:
    parts = [("a" * 12, None), (", ", None), ("b" * 15, "https://example.test/b")]
    root = ET.fromstring(compact_parts(parts, 20, "Authors"))
    prefix = root.find("./span")
    link = root.find("./span/a")
    full = root.find("./details/span/a")
    assert prefix is not None and link is not None and full is not None
    assert "".join(prefix.itertext()) == "a" * 12 + ", " + "b" * 5
    assert link.attrib["aria-label"] == "b" * 15
    assert full.text == "b" * 15
