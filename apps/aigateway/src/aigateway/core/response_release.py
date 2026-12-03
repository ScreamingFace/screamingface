"""Free a model call's request body as soon as its response is closed (OME-2004).

# WHY: httpx binds every response's stream back to the response (`Client._send_single_request`
# sets `response.stream = BoundAsyncStream(..., response=response)`), so the two form a reference
# loop, and the `Request` with its encoded JSON body hangs off that loop. Reference counting cannot
# free a loop; only CPython's cyclic GC can, and a busy gateway rarely reaches a full collection.
# One 45.7 MB picture request kept a 43.6 MiB body alive this way, so two such calls per wave grew
# the gateway 213 → 719 MiB in six waves (one `gc.collect()` → 197 MiB). Breaking the loop lets
# reference counting free response → request → body the moment the caller drops the response.
# Upstream fix, open and unmerged at httpx 0.28.1: https://github.com/encode/httpx/pull/3733
# (a weakref for the bound stream's response). Remove this module once a released httpx has it.
# INVARIANT: only a CLOSED response is touched. Before close its stream is the body the caller has
# yet to read; after close httpx raises `StreamConsumed`/`StreamClosed` before ever reading the
# stream again, and a read body stays cached on `response.content`.
"""

from __future__ import annotations

import httpx


def release_request_body(response: object) -> None:
    """Break a closed response's loop with its stream so its request body is freed with it."""
    if isinstance(response, httpx.Response) and response.is_closed:
        response.stream = httpx.ByteStream(b"")
