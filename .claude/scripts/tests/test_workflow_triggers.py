#!/usr/bin/env python3
"""A test lane runs once per pull request head and keeps its push run on main.

WHY: a `push` trigger without a branch filter fires on every branch, so a pull request head
started each lane twice: once for `push` (ref `refs/heads/<branch>`) and once for
`pull_request` (ref `refs/pull/<n>/merge`). A concurrency group keyed on the ref cannot merge
those two runs. Pull requests from forks raise no `push` event here, so they are unaffected,
and `main` keeps its push run, which the cost-diff baseline reads.

INVARIANT: the `on:` reader accepts only this repository's canonical shape (a block mapping of
events, each with a block body of `key: value` lines) and raises on anything else, so an
unfamiliar shape fails the test instead of being read as "no push trigger".

Stdlib only, like every other gate of the repo stack.
"""

from __future__ import annotations

import pathlib
import re
import tempfile
import unittest
from unittest.mock import patch

REPO = pathlib.Path(__file__).resolve().parents[3]
WORKFLOWS = REPO / ".github/workflows"

STANDARD = frozenset({"push", "pull_request", "workflow_dispatch"})
PER_PULL_REQUEST = "${{ github.event.pull_request.number || github.run_id }}"
PER_REF = "${{ github.ref }}"
# The lanes that run for both pushes and pull requests, with the exact events each declares and
# its concurrency key. PER_REF lanes also cancel an older `main` run; that is their existing
# policy and changing it is a separate decision.
LANES: dict[str, tuple[frozenset[str], str]] = {
    "aigateway-tests": (STANDARD, PER_PULL_REQUEST),
    "aigateway-ui-tests": (STANDARD, PER_REF),
    "charts": (STANDARD, PER_REF),
    "public-docs-tests": (STANDARD, PER_REF),
    "repo-checks": (STANDARD | {"schedule"}, PER_PULL_REQUEST),
    "report-intake-tests": (STANDARD, PER_REF),
    "scoreboard-tests": (STANDARD, PER_PULL_REQUEST),
    "screamingface-e2e-replay": (STANDARD, PER_PULL_REQUEST),
    "screamingface-engine-tests": (STANDARD, PER_REF),
    "screamingface-tests": (STANDARD, PER_PULL_REQUEST),
    "url4-tests": (STANDARD, PER_PULL_REQUEST),
}
# Keys a YAML reader may take as the `on:` key; only the bare lowercase spelling is accepted.
ON_SPELLINGS = {"on", "On", "ON", '"on"', "'on'", "true", "True", "TRUE"}

Body = dict[str, tuple[str, list[str]]]


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _is_noise(line: str) -> bool:
    return not line.strip() or line.lstrip().startswith("#")


def _without_comment(value: str) -> str:
    return re.sub(r"\s+#.*$", "", value).strip()


def top_level(text: str) -> dict[str, list[str]]:
    """Each top-level key with the raw lines of its body; raises on a repeated key."""
    blocks: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        if _is_noise(line) and _indent(line) == 0:
            continue
        if _indent(line) == 0:
            key, sep, rest = line.partition(":")
            if not sep:
                raise ValueError(f"unsupported top-level line: {line!r}")
            if key in blocks:
                raise ValueError(f"repeated top-level key: {key!r}")
            current = blocks[key] = []
            if _without_comment(rest):
                current.append(
                    " " + rest
                )  # INVARIANT: an inline value is kept, never dropped
            continue
        if current is not None:
            current.append(line)
    return blocks


def events(text: str) -> dict[str, Body]:
    """The events of the top-level `on:` block mapping, each with its keys.

    A key maps to (inline value, block items): `branches: [main]` -> ("[main]", []), and a
    block list of paths -> ("", ["apps/**", ...]).
    """
    blocks = top_level(text)
    spellings = [key for key in blocks if key.strip() in ON_SPELLINGS]
    if spellings != ["on"]:
        raise ValueError(f"expected exactly one top-level `on:` key, found {spellings}")
    result: dict[str, Body] = {}
    event: Body | None = None
    key: list[str] | None = None
    for line in blocks["on"]:
        if _is_noise(line):
            continue
        depth = _indent(line)
        content = line.strip()
        if depth == 1 or (content.startswith("- ") and depth == 2):
            raise ValueError(
                f"`on:` must be a block mapping of events, not {content!r}"
            )
        if depth == 2:
            match = re.fullmatch(r"([a-z_]+):", _without_comment(content))
            if not match or match.group(1) in result:
                raise ValueError(f"unsupported or repeated event line: {content!r}")
            event = result[match.group(1)] = {}
            key = None
        elif depth == 4 and event is not None and not content.startswith("- "):
            name, sep, rest = content.partition(":")
            if not sep or name in event:
                raise ValueError(f"unsupported or repeated event key: {content!r}")
            event[name] = (_without_comment(rest), [])
            key = event[name][1]
        elif depth >= 4 and event is not None and content.startswith("- "):
            item = _without_comment(content[2:]).strip("\"'")
            (key if key is not None else event.setdefault("-", ("", []))[1]).append(
                item
            )
        elif depth >= 6 and key is not None:
            key.append(
                _without_comment(content)
            )  # nested mapping, e.g. dispatch inputs
        else:
            raise ValueError(f"unsupported `on:` line: {line!r}")
    return result


def concurrency(text: str) -> dict[str, str]:
    body = top_level(text).get("concurrency", [])
    pairs = [line.strip().partition(":") for line in body if not _is_noise(line)]
    return {name: value.strip() for name, _, value in pairs}


class WorkflowTriggerTests(unittest.TestCase):
    def workflows(self) -> dict[str, str]:
        paths_by_stem: dict[str, pathlib.Path] = {}
        for path in sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")]):
            # INVARIANT: GitHub runs both extensions; a shared stem must not hide either file.
            if previous := paths_by_stem.get(path.stem):
                raise ValueError(
                    f"duplicate workflow stem: {previous.name}, {path.name}"
                )
            paths_by_stem[path.stem] = path
        self.assertTrue(paths_by_stem, f"no workflow found under {WORKFLOWS}")
        return {stem: path.read_text() for stem, path in paths_by_stem.items()}

    def test_inventory_rejects_a_yaml_sibling_that_hides_an_unrestricted_workflow(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = pathlib.Path(tmp)
            (directory / "lane.yml").write_text(
                "on:\n  push:\n    branches: [main]\n  pull_request:\njobs: {}\n"
            )
            (directory / "lane.yaml").write_text(
                "on:\n  push:\n  pull_request:\njobs: {}\n"
            )
            with (
                patch.dict(globals(), WORKFLOWS=directory),
                self.assertRaisesRegex(ValueError, r"lane\.yaml.*lane\.yml"),
            ):
                self.workflows()

    def test_inventory_accepts_both_extensions_with_distinct_stems(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = pathlib.Path(tmp)
            (directory / "apple.yaml").write_text(
                "on:\n  workflow_dispatch:\njobs: {}\n"
            )
            (directory / "pear.yml").write_text("on:\n  pull_request:\njobs: {}\n")
            with patch.dict(globals(), WORKFLOWS=directory):
                self.assertEqual(set(self.workflows()), {"apple", "pear"})

    def test_every_workflow_has_the_canonical_on_mapping(self) -> None:
        for stem, text in self.workflows().items():
            with self.subTest(workflow=stem):
                self.assertTrue(events(text))

    def test_a_push_and_pull_request_pair_pushes_only_on_main(self) -> None:
        for stem, text in self.workflows().items():
            on = events(text)
            if "push" not in on or "pull_request" not in on:
                continue
            with self.subTest(workflow=stem):
                push = on["push"]
                self.assertEqual(
                    push.get("branches"),
                    ("[main]", []),
                    "push needs `branches: [main]`",
                )
                self.assertFalse({"tags", "tags-ignore", "branches-ignore"} & set(push))

    def test_each_lane_keeps_its_exact_triggers(self) -> None:
        workflows = self.workflows()
        for stem, (declared, _key) in LANES.items():
            with self.subTest(lane=stem):
                on = events(workflows[stem])
                self.assertEqual(set(on), declared)
                self.assertEqual(set(on["push"]), {"branches", "paths"})
                self.assertEqual(set(on["pull_request"]), {"paths"})
                push_paths, pull_paths = (
                    on["push"]["paths"],
                    on["pull_request"]["paths"],
                )
                self.assertEqual(push_paths[0], "", "paths must be a block list")
                self.assertEqual(
                    push_paths, pull_paths, "push and pull_request paths must match"
                )
                self.assertIn(f".github/workflows/{stem}.yml", pull_paths[1])

    def test_each_lane_cancels_only_its_own_pull_requests_older_run(self) -> None:
        workflows = self.workflows()
        for stem, (_declared, key) in LANES.items():
            with self.subTest(lane=stem):
                self.assertEqual(
                    concurrency(workflows[stem]),
                    {"group": f"{stem}-{key}", "cancel-in-progress": "true"},
                )

    def test_the_lane_list_names_every_push_and_pull_request_pair(self) -> None:
        precedent = {
            "analytics-tests",
            "mirror-status",
        }  # main-only before this guard existed
        pairs = {
            s
            for s, t in self.workflows().items()
            if {"push", "pull_request"} <= set(events(t))
        }
        self.assertEqual(
            pairs - precedent,
            set(LANES),
            "a workflow with both push and pull_request must be listed in LANES with its "
            "exact events and concurrency key",
        )


class ReaderTests(unittest.TestCase):
    CANONICAL = (
        "on:\n"
        "  push:\n"
        "    branches: [main]\n"
        "    paths:\n"
        '      - "a/**" # note\n'
        "  pull_request:\n"
        "    paths:\n"
        '      - "a/**"\n'
        "jobs: {}\n"
    )

    def test_it_reads_the_canonical_shape(self) -> None:
        on = events(self.CANONICAL)
        self.assertEqual(
            on["push"], {"branches": ("[main]", []), "paths": ("", ["a/**"])}
        )
        self.assertEqual(on["pull_request"], {"paths": ("", ["a/**"])})

    def test_it_rejects_event_sequences_and_other_spellings(self) -> None:
        for text in (
            "on:\n  - push\n  - pull_request\njobs: {}\n",
            "on: [push, pull_request]\njobs: {}\n",
            '"on":\n  push:\njobs: {}\n',
            "true:\n  push:\njobs: {}\n",
            "on:\n  push: {branches: [main]}\njobs: {}\n",
            "on:\n  push:\n  push:\njobs: {}\n",
            "name: x\njobs: {}\n",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                events(text)

    def test_it_stops_at_the_next_top_level_key(self) -> None:
        self.assertEqual(
            events("on:\n  pull_request:\njobs:\n  push:\n    x: y\n"),
            {"pull_request": {}},
        )


if __name__ == "__main__":
    unittest.main()
