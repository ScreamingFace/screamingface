"""The `$name` rename step of the setup fingerprint (spec §3.3).

FEATURE: E30 (OME-2195) — binding names never reach the setup fingerprint.
"""

from scoreboard.registry.references import rename_references


def bound(names: dict[str, str]):
    return lambda name, path: None if name not in names else names[name] + path


def test_a_bound_name_is_replaced_and_its_field_path_kept() -> None:
    text = "use $draft and $panel.outputs[0]"
    renamed = rename_references(text, bound({"draft": "<a>", "panel": "<b>"}))
    assert renamed == "use <a> and <b>.outputs[0]"


def test_an_unbound_name_and_an_escape_are_kept_as_written() -> None:
    text = "keep $input, $item.id and $$5"
    assert rename_references(text, bound({"draft": "<a>"})) == text


def test_a_numbered_reference_is_a_reference() -> None:
    assert rename_references("first: $1", bound({"1": "<a>"})) == "first: <a>"


def test_a_replacement_is_not_scanned_again() -> None:
    assert rename_references("$a", bound({"a": "$b", "b": "<b>"})) == "$b"
