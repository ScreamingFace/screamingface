"""embeddings-stub — a stand-in for an OpenAI-compatible embedding server inside a kind cluster
(OME-2183, the similarity vote; plan unit 8). It answers `POST /v1/embeddings` with deterministic
vectors, so a walkthrough can make answers agree or not agree without a real embedding model.

The model name selects how a text becomes a vector:

- `stub-last-number`: two texts with the same last number get the same vector (similarity 1.0).
  A text with no number uses its lowercase words.
- `stub-text-hash`: each different text gets a different vector, so different answers never agree.
- `stub-words`: a bag of lowercase words, so the similarity follows the word overlap.

Each other model name gets HTTP 404, which the Engine maps to `embedding_model_unknown`
(`screamingface_engine/world/embedding_client.py`). The reply gives a token count and no cost, as a
self-hosted server does, so the Engine uses its configured price or 0. `GET /stats` gives the
request counts: a replay of a captured run must not change them.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI(title="embeddings-stub")

# One sha256 digest gives one vector, so the vector has as many items as the digest has bytes.
_DIMS = hashlib.sha256().digest_size
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_WORD = re.compile(r"[a-z0-9]+")

_requests: Counter[str] = Counter()
_inputs: Counter[str] = Counter()


def _hash_vector(key: str) -> list[float]:
    """A deterministic vector of a key: the same key gives the same vector."""
    digest = hashlib.sha256(key.encode()).digest()
    vector = [(byte - 127.5) / 127.5 for byte in digest]
    # INVARIANT: the norm is never 0, because the Engine refuses a zero vector.
    vector[0] += 0.01
    return vector


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _last_number_key(text: str) -> str:
    """The last number of a text (`1,000` reads as 1000), or its words when it has no number."""
    numbers = _NUMBER.findall(text.replace(",", ""))
    if numbers:
        return f"number:{float(numbers[-1]):g}"
    return "words:" + " ".join(_words(text))


def _words_vector(text: str) -> list[float]:
    vector = [0.0] * _DIMS
    for word in _words(text):
        vector[int.from_bytes(hashlib.sha256(word.encode()).digest()[:4], "big") % _DIMS] += 1.0
    vector[0] += 0.01
    return vector


_MODELS: dict[str, Callable[[str], list[float]]] = {
    "stub-last-number": lambda text: _hash_vector(_last_number_key(text)),
    "stub-text-hash": lambda text: _hash_vector("text:" + text),
    "stub-words": _words_vector,
}


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"message": message, "code": status}})


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/stats")
async def stats() -> dict[str, object]:
    """How many requests and input texts each model name got since the process started."""
    return {
        "total_requests": sum(_requests.values()),
        "requests": dict(_requests),
        "inputs": dict(_inputs),
    }


@app.post("/v1/embeddings")
async def embeddings(request: Request) -> JSONResponse:
    body = await request.json()
    model = str(body.get("model") or "")
    texts = body.get("input")
    if isinstance(texts, str):
        texts = [texts]
    if not isinstance(texts, list) or not texts or not all(isinstance(t, str) for t in texts):
        return _error(400, "input must be a text or a list of texts that is not empty")
    _requests[model] += 1
    embed = _MODELS.get(model)
    if embed is None:
        return _error(404, f"No such embedding model: {model}")
    _inputs[model] += len(texts)
    tokens = sum(max(1, len(text.split())) for text in texts)
    return JSONResponse(
        status_code=200,
        content={
            "object": "list",
            "data": [
                {"object": "embedding", "index": index, "embedding": embed(text)}
                for index, text in enumerate(texts)
            ],
            "model": model,
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
        },
    )
