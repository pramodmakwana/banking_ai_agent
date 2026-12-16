"""Response cache keyed by a hash of the full request (NF-5, ES-4).

Evaluation runs and replays hit the cache, so re-running costs nothing and CI
can score the agent offline against recorded responses. Modes:

* ``read_write`` - normal: serve hits, record misses.
* ``replay``     - serve hits only; a miss is an error (used in CI).
* ``off``        - bypass.
"""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from pathlib import Path

from app.llm.types import ChatRequest, ChatResponse


class CacheMode(StrEnum):
    READ_WRITE = "read_write"
    REPLAY = "replay"
    OFF = "off"


class CacheMiss(LookupError):
    pass


def request_key(provider: str, request: ChatRequest) -> str:
    payload = {
        "provider": provider,
        "model": request.model,
        "messages": [m.model_dump(mode="json") for m in request.messages],
        "tools": [t.model_dump(mode="json") for t in request.tools],
        "response_format": request.response_format.model_dump(mode="json")
        if request.response_format
        else None,
        "max_output_tokens": request.max_output_tokens,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class ResponseCache:
    def __init__(self, directory: str | Path, mode: CacheMode = CacheMode.READ_WRITE) -> None:
        self.dir = Path(directory)
        self.mode = mode

    def _path(self, key: str) -> Path:
        return self.dir / key[:2] / f"{key}.json"

    def get(self, key: str) -> ChatResponse | None:
        if self.mode == CacheMode.OFF:
            return None
        path = self._path(key)
        if path.exists():
            resp = ChatResponse.model_validate_json(path.read_text())
            return resp.model_copy(update={"cached": True})
        if self.mode == CacheMode.REPLAY:
            raise CacheMiss(f"no recorded response for request {key[:12]} (replay mode)")
        return None

    def put(self, key: str, response: ChatResponse) -> None:
        if self.mode != CacheMode.READ_WRITE:
            return
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(response.model_dump_json(indent=1))
