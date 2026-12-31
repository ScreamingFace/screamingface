"""The re-grade of a score onto a Benchmark's bumped revision (OME-1909).

FEATURE: OME-1909 — a team member replays an old entry's pinned cache against the bumped revision
and posts the result to `POST /v1/scores/{source_id}/regrades`. The board stores it as a NEW row,
credited to the source's submitter, linked to the source, and naming who re-graded it. The source
row is never changed; it simply stops ranking once the board's revision moves on.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response

from scoreboard.config import Settings
from scoreboard.main import create_app
from scoreboard.routes import scores
from scoreboard.routes.dependencies import MISSING_IDENTITY_DETAIL, UNTRUSTED_PEER_DETAIL
from scoreboard.scores.models import Benchmark, Score
from scoreboard.scores.schemas import ScoreSubmission

SUBMITTER = "alice@example.test"
REGRADER = "carol@example.test"
OUTSIDER = "mallory@example.test"
COPY_ID = "0192a1b2-c3d4-4e5f-8a9b-0c1d2e3f4a5b"
OLD_REVISION = "rev-1"
WITHDRAWAL_REFUSAL = {
    "code": "regrade_blocked_by_withdrawal",
    "message": "a withdrawal permanently blocks this re-grade at this revision",
}
NEW_REVISION = "rev-2"


def _payload(**overrides: Any) -> dict[str, Any]:
    """A normal `ScoreSubmission` body: the source run, captured into a frozen copy."""
    payload: dict[str, Any] = {
        "benchmark_id": "hle",
        "benchmark_revision": OLD_REVISION,
        "spec_id": "spec-1",
        "url4_expression": "url4://benchmark/spec-1",
        "score": 0.5,
        "total_questions": 4,
        "ran_with_providers": ["openai"],
        "authors": [SUBMITTER, "bob@example.test"],
        "capture_status": "complete",
        "frozen_copy_id": COPY_ID,
        "answer_seed": 42,
    }
    payload.update(overrides)
    return payload


def _regrade(**overrides: Any) -> dict[str, Any]:
    """The re-grade body the SDK sends: the same recipe replayed at the new revision.

    It still carries the source's frozen copy and capture status, as a replay would; the route
    must ignore both, because that copy belongs to the source row.
    """
    body: dict[str, Any] = _payload(
        benchmark_revision=NEW_REVISION,
        score=0.75,
        authors=[REGRADER],
        submitted_by=REGRADER,
    )
    body.update(overrides)
    return body


def _as(email: str) -> dict[str, str]:
    """The identity header the mesh injects for `email`."""
    return {"X-User-Email": email}


async def _make_app(tortoise_db: None, **settings: object) -> FastAPI:
    """An app over the test database with the `hle` board registered at the OLD revision."""
    app = create_app(
        Settings.model_validate(
            {"database_url": "sqlite://:memory:", "cors_origins": [], **settings}
        )
    )
    await Benchmark.create(id="hle", display_name="Humanity's Last Exam", revision=OLD_REVISION)
    await Benchmark.create(id="gpqa", display_name="GPQA", revision=NEW_REVISION)
    return app


def _client(app: FastAPI, peer: tuple[str, int] | None = None) -> AsyncClient:
    """An HTTP client; by default its peer (127.0.0.1) is inside the trusted network below."""
    transport = ASGITransport(app=app) if peer is None else ASGITransport(app=app, client=peer)
    return AsyncClient(transport=transport, base_url="http://test")


@pytest_asyncio.fixture
async def cloudflare_app(tortoise_db: None, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """A `cloudflare_headers` app trusting 127.0.0.1 whose only re-grader is REGRADER."""
    # Same pins as `cloudflare_app` in test_score_reproductions.py: FORWARDED_ALLOW_IPS must be
    # disjoint from allowed_networks, and ASGITransport's fake peer is 127.0.0.1.
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "192.0.2.1")
    return await _make_app(
        tortoise_db,
        auth_mode="cloudflare_headers",
        allowed_networks="127.0.0.1/32",
        regrade_identities=(REGRADER,),
    )


@pytest_asyncio.fixture
async def client(cloudflare_app: FastAPI) -> AsyncGenerator[AsyncClient, None]:
    """A client on `cloudflare_app` from the trusted peer."""
    async with _client(cloudflare_app) as http:
        yield http


async def _submit_source(http: AsyncClient, **overrides: Any) -> str:
    """Submit the source score as SUBMITTER, then bump the board to the new revision."""
    created: Response = await http.post(
        "/v1/scores", json=_payload(**overrides), headers=_as(SUBMITTER)
    )
    assert created.status_code == 201, created.text
    await Benchmark.filter(id="hle").update(revision=NEW_REVISION)
    return str(created.json()["id"])


async def _post_regrade(
    http: AsyncClient, source_id: str, who: str = REGRADER, **overrides: Any
) -> Response:
    """POST the re-grade of `source_id` as `who`."""
    return await http.post(
        f"/v1/scores/{source_id}/regrades", json=_regrade(**overrides), headers=_as(who)
    )


def _code(response: Response) -> str:
    """The `code` of a `{code, message}` refusal."""
    detail: dict[str, Any] = response.json()["detail"]
    return str(detail["code"])


async def _withdraw_score(client: AsyncClient, score_id: str, owner: str) -> None:
    response = await client.request(
        "DELETE", f"/v1/scores/{score_id}", json={"confirmed": True}, headers=_as(owner)
    )
    assert response.status_code == 204, response.text


# --- the refusals, in the order the route checks them -------------------------------------------


@pytest.mark.asyncio
async def test_a_regrade_is_refused_for_everyone_when_auth_is_disabled(tortoise_db: None) -> None:
    # WHY: in `disabled` mode the identity header is an unverified claim, so naming REGRADER would
    # be enough to re-grade anything. The route refuses before it reads the header at all.
    app: FastAPI = await _make_app(tortoise_db, regrade_identities=(REGRADER,))
    async with _client(app) as http:
        created: Response = await http.post("/v1/scores", json=_payload(submitted_by=SUBMITTER))
        assert created.status_code == 201, created.text
        await Benchmark.filter(id="hle").update(revision=NEW_REVISION)

        refused: Response = await _post_regrade(http, str(created.json()["id"]))
        headless: Response = await http.post(
            f"/v1/scores/{created.json()['id']}/regrades", json=_regrade()
        )

    assert refused.status_code == 403
    assert _code(refused) == "regrade_unavailable"
    # No header at all is the same 403, not the 401 the identity check would give.
    assert headless.status_code == 403
    assert _code(headless) == "regrade_unavailable"
    assert await Score.filter(regraded_from_id__isnull=False).count() == 0


@pytest.mark.asyncio
async def test_a_refused_caller_learns_nothing_about_its_body(tortoise_db: None) -> None:
    # INVARIANT: the refusal is a dependency, so it answers before body validation. A malformed
    # body is the same 403, never the 422 that would tell the caller what the route expects.
    app: FastAPI = await _make_app(tortoise_db, regrade_identities=(REGRADER,))
    async with _client(app) as http:
        malformed: Response = await http.post(
            f"/v1/scores/{uuid4()}/regrades", json={}, headers=_as(REGRADER)
        )

    assert malformed.status_code == 403
    assert _code(malformed) == "regrade_unavailable"


@pytest.mark.asyncio
async def test_a_regrade_without_identity_is_401_and_stores_nothing(client: AsyncClient) -> None:
    # The route reads identity through `verified_identity` itself (not `VerifiedIdentity`), so the
    # header rule is pinned here: no header, or a blank one, is 401 before anything else.
    source_id: str = await _submit_source(client)

    missing: Response = await client.post(f"/v1/scores/{source_id}/regrades", json=_regrade())
    blank: Response = await client.post(
        f"/v1/scores/{source_id}/regrades", json=_regrade(), headers=_as("  ")
    )
    malformed: Response = await client.post(f"/v1/scores/{source_id}/regrades", json={})

    assert missing.status_code == 401
    assert missing.json() == {"detail": MISSING_IDENTITY_DETAIL}
    assert blank.status_code == 401
    assert malformed.status_code == 401
    assert await Score.filter(regraded_from_id__isnull=False).count() == 0


@pytest.mark.asyncio
async def test_a_regrade_from_an_untrusted_peer_is_403_even_naming_a_regrader(
    cloudflare_app: FastAPI,
) -> None:
    # INVARIANT: the peer network is checked BEFORE the header is read, so an untrusted peer
    # naming REGRADER is refused without its identity claim ever being consulted.
    async with _client(cloudflare_app) as trusted:
        source_id: str = await _submit_source(trusted)
    async with _client(cloudflare_app, peer=("203.0.113.5", 443)) as untrusted:
        refused: Response = await _post_regrade(untrusted, source_id)

    assert refused.status_code == 403
    assert refused.json() == {"detail": UNTRUSTED_PEER_DETAIL}
    assert await Score.filter(regraded_from_id__isnull=False).count() == 0


@pytest.mark.asyncio
async def test_a_verified_identity_outside_the_regrade_list_is_refused(
    client: AsyncClient,
) -> None:
    source_id: str = await _submit_source(client)

    outsider: Response = await _post_regrade(client, source_id, who=OUTSIDER)
    # The source's own submitter is not a re-grader either: credit is not permission.
    owner: Response = await _post_regrade(client, source_id, who=SUBMITTER)

    assert outsider.status_code == 403
    assert _code(outsider) == "not_allowed"
    assert owner.status_code == 403
    assert _code(owner) == "not_allowed"


@pytest.mark.asyncio
async def test_the_regrade_list_matches_an_identity_in_any_case(client: AsyncClient) -> None:
    # An email's case carries no identity: the mesh header and the operator's list need not agree.
    source_id: str = await _submit_source(client)

    created: Response = await _post_regrade(client, source_id, who="Carol@Example.TEST")

    assert created.status_code == 201, created.text
    stored: Score = await Score.get(id=created.json()["id"])
    assert stored.regraded_by == "Carol@Example.TEST"  # stored as the mesh verified it


@pytest.mark.asyncio
async def test_a_regrade_of_an_unknown_score_is_404(client: AsyncClient) -> None:
    missing: Response = await _post_regrade(client, str(uuid4()))

    assert missing.status_code == 404
    assert _code(missing) == "unknown_score"


@pytest.mark.asyncio
async def test_a_source_on_a_private_board_is_the_same_404_as_an_unknown_one(
    client: AsyncClient,
) -> None:
    # INVARIANT (OME-894): a private board's scores belong to their submitter alone, and holding a
    # real id must not be confirmable. A re-grader is not that submitter.
    source_id: str = await _submit_source(client)
    await Benchmark.filter(id="hle").update(visibility="private")

    refused: Response = await _post_regrade(client, source_id)

    assert refused.status_code == 404
    assert _code(refused) == "unknown_score"


@pytest.mark.asyncio
async def test_a_regrade_onto_another_benchmark_is_422(client: AsyncClient) -> None:
    source_id: str = await _submit_source(client)

    moved: Response = await _post_regrade(client, source_id, benchmark_id="gpqa")

    assert moved.status_code == 422
    assert _code(moved) == "different_benchmark"


@pytest.mark.asyncio
async def test_a_regrade_not_at_the_registered_revision_is_409(client: AsyncClient) -> None:
    source_id: str = await _submit_source(client)

    # A revision the board does not run: the re-graded entry would never rank.
    stale: Response = await _post_regrade(client, source_id, benchmark_revision="rev-9")
    # The revision named only in `metadata`, the deployed Client's wire shape, resolves the same.
    via_metadata: Response = await _post_regrade(
        client, source_id, benchmark_revision=None, metadata={"benchmark_revision": "rev-9"}
    )

    assert stale.status_code == 409
    assert _code(stale) == "not_current_revision"
    assert via_metadata.status_code == 409
    assert _code(via_metadata) == "not_current_revision"
    assert await Score.filter(regraded_from_id__isnull=False).count() == 0


@pytest.mark.asyncio
async def test_a_regrade_at_the_sources_own_revision_is_409(client: AsyncClient) -> None:
    # The board never moved: the source still ranks, so a "re-grade" would duplicate it.
    created: Response = await client.post("/v1/scores", json=_payload(), headers=_as(SUBMITTER))
    assert created.status_code == 201, created.text

    same: Response = await _post_regrade(
        client, str(created.json()["id"]), benchmark_revision=OLD_REVISION
    )

    assert same.status_code == 409
    assert _code(same) == "not_current_revision"


@pytest.mark.asyncio
async def test_a_second_regrade_of_one_source_is_409(client: AsyncClient) -> None:
    source_id: str = await _submit_source(client)

    first: Response = await _post_regrade(client, source_id)
    # A different result, so the refusal comes from the one-re-grade rule, not recipe dedup.
    second: Response = await _post_regrade(client, source_id, score=0.25)

    assert first.status_code == 201, first.text
    assert second.status_code == 409
    assert _code(second) == "already_regraded"
    # WHY: a retry whose first answer was lost can find the row it made.
    assert second.json()["detail"]["existing_score_id"] == first.json()["id"]
    assert await Score.filter(regraded_from_id=source_id).count() == 1


@pytest.mark.asyncio
async def test_a_later_revision_may_regrade_the_same_source_again(client: AsyncClient) -> None:
    """The root source re-grades once per revision, so the next grading change strands nothing."""
    # WHY (OME-1909): a re-grade row has no pinned cache, so after the board moves again only the
    # ROOT source can be replayed. One re-grade per source ever would strand every re-graded entry.
    source_id: str = await _submit_source(client)
    first: Response = await _post_regrade(client, source_id)
    await Benchmark.filter(id="hle").update(revision="rev-3")

    later: Response = await _post_regrade(client, source_id, benchmark_revision="rev-3", score=0.5)
    again: Response = await _post_regrade(client, source_id, benchmark_revision="rev-3", score=0.25)

    assert first.status_code == 201, first.text
    assert later.status_code == 201, later.text
    # The same revision twice is still the one-re-grade rule, naming the rev-3 re-grade.
    assert again.status_code == 409
    assert _code(again) == "already_regraded"
    assert again.json()["detail"]["existing_score_id"] == later.json()["id"]
    revisions: list[str] = sorted(
        str(row.benchmark_revision) for row in await Score.filter(regraded_from_id=source_id)
    )
    assert revisions == [NEW_REVISION, "rev-3"]


@pytest.mark.asyncio
async def test_tied_regrades_rank_by_their_sources_dates_not_the_batch_order(
    client: AsyncClient,
) -> None:
    """A re-graded row keeps its source's `submitted_at` (owner, 2026-11-20)."""
    # WHY: tied specs rank by the earlier claim. Dated the re-grade day, the batch's order would
    # decide every tie, and the frontier trend would put all moved entries on one day.
    early: str = await _submit_source(client, spec_id="spec-early", url4_expression="url4://a")
    await Benchmark.filter(id="hle").update(revision=OLD_REVISION)
    late: str = await _submit_source(
        client,
        spec_id="spec-late",
        url4_expression="url4://b",
        frozen_copy_id="0192a1b2-c3d4-4e5f-8a9b-0c1d2e3f4a5c",
    )
    await Score.filter(id=early).update(submitted_at=datetime(2026, 11, 1, tzinfo=UTC))
    await Score.filter(id=late).update(submitted_at=datetime(2026, 11, 5, tzinfo=UTC))

    # The batch reaches the later source first.
    second: Response = await _post_regrade(
        client, late, spec_id="spec-late", url4_expression="url4://b"
    )
    first: Response = await _post_regrade(
        client, early, spec_id="spec-early", url4_expression="url4://a"
    )

    assert second.status_code == 201, second.text
    assert first.status_code == 201, first.text
    stored: Score = await Score.get(id=first.json()["id"])
    assert stored.submitted_at == datetime(2026, 11, 1, tzinfo=UTC)
    board: Response = await client.get("/v1/leaderboard/hle")
    assert [entry["spec_id"] for entry in board.json()["entries"]] == ["spec-early", "spec-late"]


@pytest.mark.asyncio
async def test_a_regrade_that_runs_other_models_than_the_source_is_422(client: AsyncClient) -> None:
    """A body naming other models is another entry's result, not a re-grade of this one."""
    # WHY (OME-1909 review): a batch that mixed two results up would credit this researcher with
    # someone else's recipe and score, and the one-re-grade-per-revision index blocks the fix.
    source_id: str = await _submit_source(client, models=["openrouter/deepseek/deepseek-v4-pro"])

    mixed: Response = await _post_regrade(client, source_id, models=["openrouter/openai/gpt-6"])
    same: Response = await _post_regrade(
        client, source_id, models=["openrouter/deepseek/deepseek-v4-pro"]
    )

    assert mixed.status_code == 422
    assert _code(mixed) == "different_models"
    assert same.status_code == 201, same.text


@pytest.mark.asyncio
async def test_a_regrade_of_a_regraded_row_is_422_naming_the_original(client: AsyncClient) -> None:
    """Only the root source keeps a pinned cache, so the board refuses a re-grade's re-grade."""
    source_id: str = await _submit_source(client)
    first: Response = await _post_regrade(client, source_id)
    await Benchmark.filter(id="hle").update(revision="rev-3")

    again: Response = await _post_regrade(
        client, first.json()["id"], benchmark_revision="rev-3", score=0.5
    )

    assert first.status_code == 201, first.text
    assert again.status_code == 422
    assert _code(again) == "regrade_the_source"


@pytest.mark.asyncio
async def test_a_regrade_of_a_different_case_count_is_422(client: AsyncClient) -> None:
    """A body grading another number of Cases than the source is not a re-grade of it."""
    # WHY (OME-1909): the board does not take the posted body on trust. A replay of 3 Cases posted
    # against a 4-Case source would rank a score measured on a different exam.
    source_id: str = await _submit_source(client)

    fewer: Response = await _post_regrade(client, source_id, total_questions=3)

    assert fewer.status_code == 422
    assert _code(fewer) == "different_case_count"
    assert await Score.filter(regraded_from_id__isnull=False).count() == 0


@pytest.mark.asyncio
async def test_two_concurrent_regrades_of_one_source_store_exactly_one(
    client: AsyncClient,
) -> None:
    # INVARIANT: the unique index decides, not a pre-read, so two racing requests cannot both win.
    source_id: str = await _submit_source(client)

    results: list[Response] = list(
        await asyncio.gather(
            _post_regrade(client, source_id), _post_regrade(client, source_id, score=0.25)
        )
    )

    assert sorted(response.status_code for response in results) == [201, 409]
    assert await Score.filter(regraded_from_id=source_id).count() == 1


@pytest.mark.asyncio
async def test_a_regrade_whose_result_is_already_on_the_board_is_409(
    client: AsyncClient,
) -> None:
    # The submitter already re-ran the same recipe at the new revision and got the same result.
    # The recipe-identity index refuses a second copy; that is a 409, not a 503.
    source_id: str = await _submit_source(client)
    rerun: Response = await client.post(
        "/v1/scores",
        json=_payload(benchmark_revision=NEW_REVISION, score=0.75, frozen_copy_id=None),
        headers=_as(SUBMITTER),
    )
    assert rerun.status_code == 201, rerun.text

    duplicate: Response = await _post_regrade(client, source_id)

    assert duplicate.status_code == 409
    assert _code(duplicate) == "already_on_board"
    assert await Score.filter(regraded_from_id__isnull=False).count() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("conflict", ["source_revision", "content_hash"])
@pytest.mark.usefixtures("enable_owner_withdrawal")
async def test_withdrawal_blocks_regrade_without_naming_the_withdrawn_score(
    client: AsyncClient, conflict: str
) -> None:
    source_id = await _submit_source(client)
    if conflict == "source_revision":
        prior = await _post_regrade(client, source_id, score=0.25)
    else:
        prior = await client.post(
            "/v1/scores",
            json=_payload(benchmark_revision=NEW_REVISION, score=0.75, frozen_copy_id=None),
            headers=_as(SUBMITTER),
        )
    assert prior.status_code == 201, prior.text
    score_id = prior.json()["id"]
    await _withdraw_score(client, score_id, SUBMITTER)

    refused = await _post_regrade(client, source_id, score=0.75)

    assert (await client.get("/v1/leaderboard/hle")).json()["entries"] == []
    if conflict == "source_revision":
        # Withdrawing a re-grade withdraws its whole run, the source included (owner decision,
        # 2026-12-24), so the source is gone like any unknown score.
        assert refused.status_code == 404
        assert _code(refused) == "unknown_score"
        assert (await client.get(f"/v1/public/scores/{source_id}")).status_code == 404
        return
    assert refused.status_code == 409
    # The whole detail, compared exactly, so it cannot carry the withdrawn score's id.
    assert refused.json()["detail"] == WITHDRAWAL_REFUSAL
    assert (await client.get(f"/v1/public/scores/{source_id}")).status_code == 200


@pytest.mark.asyncio
@pytest.mark.usefixtures("enable_owner_withdrawal")
async def test_source_withdrawn_after_lookup_still_returns_unknown_score(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_id = await _submit_source(client)
    original = scores._regrade_source

    async def withdraw_after_lookup(selected: UUID, submission: ScoreSubmission) -> Score:
        source = await original(selected, submission)
        await _withdraw_score(client, source_id, SUBMITTER)
        return source

    monkeypatch.setattr(scores, "_regrade_source", withdraw_after_lookup)
    refused = await _post_regrade(client, source_id)

    assert (refused.status_code, _code(refused)) == (404, "unknown_score")
    assert await Score.filter(regraded_from_id=source_id).count() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("historical_identity", ["private", "pre_hash"])
@pytest.mark.parametrize("target_owner", [SUBMITTER, REGRADER])
@pytest.mark.usefixtures("enable_owner_withdrawal")
async def test_historical_withdrawal_follows_the_credited_source_owner(
    client: AsyncClient, historical_identity: str, target_owner: str
) -> None:
    source_id = await _submit_source(client)
    if historical_identity == "private":
        await Benchmark.filter(id="hle").update(visibility="private")
    target = _payload(benchmark_revision=NEW_REVISION, score=0.75, frozen_copy_id=None)
    prior = await client.post("/v1/scores", json=target, headers=_as(target_owner))
    assert prior.status_code == 201, prior.text
    score_id = prior.json()["id"]
    if historical_identity == "pre_hash":
        await Score.filter(id=score_id).update(content_hash=None)
    await _withdraw_score(client, score_id, target_owner)
    await Benchmark.filter(id="hle").update(visibility="public")

    replay = await _post_regrade(client, source_id)

    if target_owner == SUBMITTER:
        assert replay.status_code == 409, replay.text
        assert replay.json()["detail"] == WITHDRAWAL_REFUSAL
        assert await Score.filter(regraded_from_id=source_id).count() == 0
        assert (await client.get("/v1/leaderboard/hle")).json()["entries"] == []
        # A different owner can still publish a matching run. A subsequent re-grade then
        # collides with that active public result.
        other = await client.post("/v1/scores", json=target, headers=_as(OUTSIDER))
        assert other.status_code == 201, other.text
        duplicate = await _post_regrade(client, source_id)
        assert duplicate.status_code == 409
        assert _code(duplicate) == "already_on_board"
    else:
        assert replay.status_code == 201, replay.text
        assert replay.json()["regraded_from"] == source_id


# --- what a re-grade stores ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_regrade_is_credited_to_the_source_submitter_and_names_who_regraded_it(
    client: AsyncClient,
) -> None:
    source_id: str = await _submit_source(client, paper_url="https://arxiv.org/abs/2501.00001")
    source: Score = await Score.get(id=source_id)
    await Score.filter(id=source_id).update(verified_by_screamingface=False)

    created: Response = await _post_regrade(client, source_id)

    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    stored: Score = await Score.get(id=body["id"])
    # Credit is the source's, whatever the body claimed (it named REGRADER in both fields).
    assert stored.submitted_by == source.submitted_by == SUBMITTER
    assert stored.authors == [SUBMITTER, "bob@example.test"]
    assert stored.paper_url == "https://arxiv.org/abs/2501.00001"
    # Published masked, as every score read publishes a submitter: the email's local part.
    assert body["submitted_by"] == "alice"
    # The link and the worker.
    assert str(getattr(stored, "regraded_from_id")) == source_id
    assert stored.regraded_by == REGRADER
    assert body["regraded_from"] == source_id
    # WHY: an email, so it is stored for audit and on no read schema.
    assert "regraded_by" not in body
    # The frozen copy belongs to the source (one copy, one score), so the re-grade names none.
    assert stored.frozen_copy_id is None
    assert stored.capture_status is None
    assert stored.case_digest is None
    # Copied from the source, never from the request.
    assert stored.verified_by_screamingface is False
    # The result itself is the replay's.
    assert stored.score == 0.75
    assert stored.benchmark_revision == NEW_REVISION
    # The source row is untouched.
    unchanged: Score = await Score.get(id=source_id)
    assert unchanged.frozen_copy_id == COPY_ID
    assert unchanged.score == 0.5
    assert unchanged.benchmark_revision == OLD_REVISION
    assert getattr(unchanged, "regraded_from_id") is None


@pytest.mark.asyncio
async def test_the_score_read_names_the_source_only_on_a_regraded_row(
    client: AsyncClient,
) -> None:
    source_id: str = await _submit_source(client)
    created: Response = await _post_regrade(client, source_id)
    assert created.status_code == 201, created.text

    regraded: Response = await client.get(f"/v1/public/scores/{created.json()['id']}")
    original: Response = await client.get(f"/v1/public/scores/{source_id}")

    assert regraded.status_code == 200, regraded.text
    assert regraded.json()["regraded_from"] == source_id
    assert "regraded_by" not in regraded.json()
    # Backwards compatible: an ordinary row's read gains no key at all.
    assert "regraded_from" not in original.json()
    assert "regraded_by" not in original.json()


@pytest.mark.asyncio
async def test_the_regraded_entry_ranks_under_the_new_revision_and_the_source_does_not(
    client: AsyncClient,
) -> None:
    source_id: str = await _submit_source(client)
    created: Response = await _post_regrade(client, source_id)
    assert created.status_code == 201, created.text

    board: Response = await client.get("/v1/leaderboard/hle")

    assert board.status_code == 200, board.text
    entries: list[dict[str, Any]] = board.json()["entries"]
    assert [(entry["benchmark_revision"], entry["score"]) for entry in entries] == [
        (NEW_REVISION, 0.75)
    ]
    assert entries[0]["submitted_by"] == "alice"  # the source's submitter, published masked


@pytest.mark.asyncio
async def test_a_regrade_keeps_the_sources_cost_not_the_replays_unpriced_one(
    client: AsyncClient,
) -> None:
    # WHY: a replay serves every Candidate answer from the pinned cache, so the SDK reports an
    # unpriced `partial` with no amount. Stored as is, the re-graded entry would leave the cost
    # ranking for good (one re-grade per source per revision), though the source knows what the
    # Candidate run spent.
    source_id: str = await _submit_source(
        client,
        run_cost_usd="12.34",
        run_cost_status="complete",
        cache_saved_cost_usd="1.5",
        cache_saved_cost_archive_usd="0.25",
    )

    created: Response = await _post_regrade(
        client, source_id, run_cost_usd=None, run_cost_status="partial"
    )

    assert created.status_code == 201, created.text
    stored: Score = await Score.get(id=created.json()["id"])
    assert (stored.run_cost_usd, stored.run_cost_status) == (Decimal("12.34"), "complete")
    assert stored.cache_saved_cost_usd == Decimal("1.5")
    assert stored.cache_saved_cost_archive_usd == Decimal("0.25")
    board: Response = await client.get("/v1/leaderboard/hle")
    assert board.status_code == 200, board.text
    entry: dict[str, Any] = board.json()["entries"][0]
    # The board publishes the reproduction cost: what was spent plus what the cache saved.
    assert Decimal(entry["run_cost_usd"]) == Decimal("12.34") + Decimal("1.5") + Decimal("0.25")


@pytest.mark.asyncio
async def test_deleting_the_source_keeps_the_regraded_entry_and_drops_only_the_link(
    client: AsyncClient,
) -> None:
    # WHY SET_NULL: a source deletion (the delete CLI, a purge) must neither be blocked by its
    # re-grade nor silently take the re-graded entry with it.
    source_id: str = await _submit_source(client)
    created: Response = await _post_regrade(client, source_id)
    assert created.status_code == 201, created.text

    await Score.filter(id=source_id).delete()

    survivor: Score = await Score.get(id=created.json()["id"])
    assert getattr(survivor, "regraded_from_id") is None
    assert survivor.score == 0.75


def test_regrade_identities_read_a_comma_separated_list_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SCOREBOARD_REGRADE_IDENTITIES", " carol@example.test, dan@example.test ,")

    settings: Settings = Settings()

    assert settings.regrade_identities == ("carol@example.test", "dan@example.test")


def test_nobody_may_regrade_by_default() -> None:
    # Fail closed: a deployment that never set the list has no re-graders.
    assert Settings().regrade_identities == ()


@pytest.mark.asyncio
async def test_regrade_keeps_source_label_when_recipe_name_differs(client: AsyncClient) -> None:
    label = "model-with-explanation"
    source_id = await _submit_source(client, spec_id=label)
    wrong = await _post_regrade(client, source_id, spec_id="model")
    assert wrong.status_code == 422
    assert _code(wrong) == "different_spec_id"
    assert not await Score.filter(regraded_from_id=source_id).exists()

    correct = await _post_regrade(client, source_id, spec_id=label)
    assert correct.status_code == 201
    assert correct.json()["spec_id"] == label
    assert correct.json()["regraded_from"] == source_id


@pytest.mark.asyncio
async def test_regrade_without_models_keeps_source_classification_date_and_providers(
    client: AsyncClient,
) -> None:
    from scoreboard.scores.schemas import ScoreSubmission
    from scoreboard.scores.store import _content_hash

    payload = _payload(run_cost_usd="1", run_cost_status="complete")
    source = await client.post("/v1/scores", json=payload, headers=_as(SUBMITTER))
    assert source.status_code == 201, source.text
    source_id = source.json()["id"]
    await Score.filter(id=source_id).update(submitted_at=datetime(2025, 1, 1, tzinfo=UTC))
    models = ["openrouter/deepseek/deepseek-v4-pro", "openrouter/moonshotai/kimi-k2.6"]
    enriched = await client.post(
        "/v1/scores", json={**payload, "models": models}, headers=_as(SUBMITTER)
    )
    assert enriched.status_code == 200, enriched.text
    original = await Score.get(id=source_id)
    assert original.enriched_at is not None
    await Benchmark.filter(id="hle").update(revision=NEW_REVISION)

    created = await _post_regrade(client, source_id)
    assert created.status_code == 201, created.text
    frontier = (await client.get("/v1/leaderboard/hle/frontier")).json()
    assert [(p["at"], p["open_share"]) for p in frontier["trend"]] == [
        (original.enriched_at.isoformat().replace("+00:00", "Z"), 1.0)
    ]
    assert frontier["open_count"] == 1
    stored = await Score.get(id=created.json()["id"])
    assert stored.models == models
    assert stored.ran_with_providers == ["openrouter"]
    # INVARIANT: the wire provider list still identifies the recipe.
    assert stored.content_hash == _content_hash(ScoreSubmission.model_validate(_regrade()))
