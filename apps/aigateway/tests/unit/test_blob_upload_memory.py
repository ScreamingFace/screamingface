"""The upload route and the gateway's one memory total for Case files (OME-1970, PR 6).

FEATURE: Case files by blob reference (OME-1970, PR 6, review of #2164). An upload reserves 2.7 x
its declared size + 64 KiB in the memory total the store and the resolved calls share; the stored
file is then charged there as its base64 text.
STORY: the upload's reservation is its peak memory, which includes the base64 text it ends with,
so storing the file must be able to use the room the reservation leaves; storing it while the
reservation is still held could need room the total does not have.
INVARIANT under test: the route gives the reservation back just before it stores the file, in one
synchronous step, so an upload whose reservation fits the total is stored, and afterwards the
total holds exactly the store's charge.
"""

from __future__ import annotations

import asyncio

import httpx

from aigateway.core.blob_limits import upload_reservation_bytes
from aigateway.core.blob_memory import BlobMemoryBudget
from aigateway.core.media_store import MediaStore
from aigateway.core.upload_gate import UploadByteGate
from aigateway.routes import blobs
from tests.unit.test_blob_upload_inflight import (
    PDF,
    TOKEN_RUN_1,
    _app_with,
    _async_client,
    _digest,
    _path,
)


def test_an_upload_whose_reservation_fills_the_total_is_still_stored() -> None:
    # WHY: the total is exactly this upload's reservation (1,009 bytes: 2,725 + 65,536 = 68,261)
    # and the store is empty. Stored inside the reservation, the file would find no room (503);
    # stored after it is given back, it takes 1,348 + 1,024 + 1,024 of the 68,261 left.
    memory = BlobMemoryBudget(max_bytes=upload_reservation_bytes(len(PDF)))
    store = MediaStore(max_bytes=10_000_000, scope_ttl_seconds=600, memory=memory)
    gate = UploadByteGate(max_bytes=60_000_000, wait_seconds=0.05, memory=memory)
    app = _app_with(store, gate)

    async def scenario() -> httpx.Response:
        async with _async_client(app) as client:
            return await client.put(
                _path(_digest(PDF)), content=PDF, headers={blobs.RUN_TOKEN_HEADER: TOKEN_RUN_1}
            )

    response: httpx.Response = asyncio.run(scenario())

    assert response.status_code == 201, response.text
    assert store.held_files == 1
    assert gate.held_bytes == 0
    assert memory.held_bytes == store.held_bytes
