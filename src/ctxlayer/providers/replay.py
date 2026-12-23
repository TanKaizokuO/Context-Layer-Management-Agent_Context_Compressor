"""Cassettes: record model replies once, then answer from disk.

A cassette holds the reply, the model and the request tag. It never holds the request, session
ids or account data. Identical requests share one cassette, so asking again returns the same
reply: a retry must change the prompt.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

from ctxlayer.errors import ProviderError
from ctxlayer.providers.base import ModelProvider, ModelRequest, ModelResponse


def request_key(request: ModelRequest) -> str:
    """SHA-256 of the canonical JSON of model, system, prompt and schema."""
    canonical = json.dumps(
        {
            "model": request.model,
            "system": request.system,
            "prompt": request.prompt,
            "schema": request.schema,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ReplayProvider:
    """Wrap a call cap inside, so hits are free: `ReplayProvider(dir, CallBudget(live, n))`."""

    name = "replay"

    def __init__(self, directory: str | Path, inner: ModelProvider | None = None) -> None:
        self.directory = Path(directory)
        self.inner = inner

    def complete(self, request: ModelRequest) -> ModelResponse:
        path = self.directory / f"{request_key(request)}.json"
        if path.exists():
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                return ModelResponse.from_dict(record["response"])
            except (OSError, ValueError, KeyError, TypeError) as error:
                raise ProviderError(f"bad cassette {path}: {error}") from error
        if self.inner is None:
            raise ProviderError(f"no cassette for request {request.tag!r}: {path.name}")
        response = self.inner.complete(request)
        self._write(path, request, response)
        return response

    def _write(self, path: Path, request: ModelRequest, response: ModelResponse) -> None:
        record = {"model": request.model, "tag": request.tag, "response": response.to_dict()}
        self.directory.mkdir(parents=True, exist_ok=True)
        # Write then rename, so a stopped run never leaves half a cassette.
        handle, temporary = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(record, stream, indent=1, sort_keys=True)
            stream.write("\n")
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
