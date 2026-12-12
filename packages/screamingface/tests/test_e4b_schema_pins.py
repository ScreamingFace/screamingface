"""E4b changes neither report.v1 nor report-trace.v1 (E4b CS-D4).

CHAR (CS#10): passes before and after every E4b unit. Neither record lists reducer names or abstain
reasons, so a new reducer (``mean``) or a new abstain reason (``output_missing``) leaves both
frozen files as they are.
INVARIANT defended: the report-trace.v1 snapshot and the two report.v1 goldens keep their bytes
(SHA-256 below, taken from the files at e4b-combine-extensions 0b848c219).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

_DATA = Path(__file__).parent / "data"


@pytest.mark.parametrize(
    ("name", "sha256"),
    [
        (
            "schemas/screamingface.report-trace.v1.json",
            "687605763d666ce2ad69ef6e4c9420eb8ffa3f13e7e8a574f8a662510884567c",
        ),
        (
            "report_v1_combine_report.json",
            "15169a5ef2cb828e40f3d5f82d545fd9e049a018ffdfe22266e10dab7efd3ece",
        ),
        (
            "report_v1_vote_median_report.json",
            "4650b83c78a2fa12dec63c88e4eb4f89820be7ca885d016584cc215556fe0f50",
        ),
    ],
)
def test_report_v1_and_trace_v1_snapshots_are_unchanged(name: str, sha256: str) -> None:
    assert hashlib.sha256((_DATA / name).read_bytes()).hexdigest() == sha256
