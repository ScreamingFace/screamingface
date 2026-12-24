"""The root GET and DELETE declare what their answers mean for a prepared run (Unit 6, C14).

FEATURE: Unit 6 prepared Router inputs. The API declaration is what a client reads first.
STORY: as an SDK author, the OpenAPI document tells me apart a stop that was decided from a worker
that received it, and the three ``409`` answers of a root GET from each other.

INVARIANT: ``DELETE /`` ``204`` means the durable decision committed and the stop operation
completed, with the bound stop where one applies; never that a worker received it. A prepared
run's stop purges no stream; an ordinary run's stop deletes it, keeping its terminal frame.
INVARIANT: the root GET ``409`` names ``cancelled`` (a stop after the admission),
``run_canceled`` (a stop before it) and the duplicate (no code) apart.
"""

from __future__ import annotations

from typing import Any

from screamingface_engine.app import create_app


def _responses(method: str) -> dict[str, Any]:
    return create_app().openapi()["paths"]["/"][method]["responses"]


def test_a_root_stop_204_is_the_decision_and_the_stop_not_a_worker_receipt() -> None:
    described = _responses("delete")["204"]["description"]

    assert "durable" in described
    assert "bound stop" in described
    assert "not mean that a worker received" in described
    assert "prepared" in described and "no stream" in described


def test_a_root_stop_503_declares_its_retry_after() -> None:
    unconfirmed = _responses("delete")["503"]

    assert "Retry-After" in unconfirmed["headers"]
    assert "retrying is safe" in unconfirmed["description"]


def test_the_root_stop_operation_promises_no_purge_of_a_prepared_run() -> None:
    operation = create_app().openapi()["paths"]["/"]["delete"]

    assert "purge" not in operation["summary"]
    assert "prepared" in operation["description"]


def test_the_root_get_409_names_cancelled_run_canceled_and_the_duplicate_apart() -> None:
    described = _responses("get")["409"]["description"]

    assert "`code: cancelled`" in described
    assert "`code: run_canceled`" in described
    assert "with no code" in described
    assert "after its admission" in described and "before" in described
