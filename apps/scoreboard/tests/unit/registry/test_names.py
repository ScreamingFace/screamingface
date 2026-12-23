"""Model name rules: what a new name may contain, and when two names count as the same.

FEATURE: E30 (OME-2195) — the model registry. Spec §5.1 and §4.2 (`name_key`).
STORY: as a fusion builder I can name my model "Avengers 7B", and nobody can register a lookalike
such as "avengers-7b" next to it.
"""

import pytest

from scoreboard.registry.names import MAX_NAME_LENGTH, NameProblem, check_new_name, name_key


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Avengers", "avengers"),
        ("open-trio", "open trio"),
        ("open_trio", "Open Trio"),
        ("open  trio", "open trio"),
        ("  open trio ", "open trio"),
        ("a - b", "a b"),
    ],
)
def test_lookalike_names_share_a_key(first: str, second: str) -> None:
    assert name_key(first) == name_key(second)


@pytest.mark.parametrize(
    ("first", "second"),
    [("open-trio", "open-trios"), ("v1.2", "v12"), ("Avengers 7B", "Avengers 8B")],
)
def test_different_names_have_different_keys(first: str, second: str) -> None:
    assert name_key(first) != name_key(second)


@pytest.mark.parametrize(
    "name", ["Avengers 7B", "open-trio", "v1.2", "PanelSynth OpArAs-Ar V1", "x" * 40]
)
def test_a_valid_new_name_has_no_problem(name: str) -> None:
    assert check_new_name(name) is None


def test_the_limit_is_forty_characters() -> None:
    assert MAX_NAME_LENGTH == 40
    problem = check_new_name("x" * 41)
    assert isinstance(problem, NameProblem)
    assert problem.code == "too_long"


def test_an_underscore_is_rejected_with_a_hint() -> None:
    problem = check_new_name("open_trio")
    assert problem is not None
    assert problem.code == "invalid_character"
    assert problem.characters == ("_",)
    assert problem.suggestion == "open-trio"


@pytest.mark.parametrize(
    ("name", "bad"), [("gpt-5.5+claude", ("+",)), ("draft->review", (">",)), ("a,b:c", (",", ":"))]
)
def test_characters_outside_the_policy_are_named(name: str, bad: tuple[str, ...]) -> None:
    problem = check_new_name(name)
    assert problem is not None
    assert problem.code == "invalid_character"
    assert problem.characters == bad
    assert problem.suggestion is None


@pytest.mark.parametrize("name", ["", "   "])
def test_an_empty_name_is_rejected(name: str) -> None:
    problem = check_new_name(name)
    assert problem is not None
    assert problem.code == "empty"


def test_a_non_ascii_letter_is_rejected() -> None:
    # WHY: the policy says letters; lookalike Unicode letters (Cyrillic "а") would defeat the
    # uniqueness key, so only ASCII letters are allowed.
    problem = check_new_name("Аvengers")
    assert problem is not None
    assert problem.code == "invalid_character"
