"""Live calls through the Claude Code CLI, billed to the subscription login."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from ctxlayer.errors import ProviderError, QuotaError
from ctxlayer.providers.base import ModelRequest, ModelResponse
from ctxlayer.types import Usage

TIMEOUT_S = 180.0

# Anything that could move billing off the subscription, and the variables that tie a child
# process to a parent Claude Code session.
STRIPPED_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDECODE",
    "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_CHILD_NOTES_DIR",
    "CLAUDE_EFFORT",
)

_QUOTA = re.compile(
    r"rate.?limit|(usage|session|weekly|5-hour) limit|hit your ([\w-]+ )?limit"
    r"|too many requests|quota|credit balance|\b429\b",
    re.IGNORECASE,
)

_INPUT_TOKEN_FIELDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def child_env() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key not in STRIPPED_ENV}


def claude_version(executable: str = "claude") -> str | None:
    """Version line of the CLI, or None when it cannot be run."""
    try:
        done = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            env=child_env(),
            timeout=30,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None


def _failure(message: str) -> ProviderError:
    short = " ".join(message.split())[:500]
    return QuotaError(short) if _QUOTA.search(short) else ProviderError(short)


def _kill_group(process: subprocess.Popen[str]) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.communicate()


class ClaudeCodeProvider:
    name = "claude-code"

    def __init__(self, executable: str = "claude", timeout_s: float = TIMEOUT_S) -> None:
        self.executable = executable
        self.timeout_s = timeout_s
        self.on_retry: Callable[[], None] | None = None

    def command(self, request: ModelRequest) -> list[str]:
        command = [
            self.executable,
            "-p",
            "--restricted",
            "--strict-mcp-config",
            "--tools",
            "",
            "--disable-slash-commands",
            "--no-session-persistence",
            "--system-prompt",
            request.system,
            "--model",
            request.model,
            "--output-format",
            "json",
        ]
        if request.schema is not None:
            command += ["--json-schema", json.dumps(request.schema, separators=(",", ":"))]
        return command

    def complete(self, request: ModelRequest) -> ModelResponse:
        if shutil.which(self.executable) is None:
            raise ProviderError(f"{self.executable} CLI not found on PATH")
        try:
            return self._attempt(request)
        except QuotaError:
            raise
        except ProviderError:
            if self.on_retry is not None:
                self.on_retry()
            response = self._attempt(request)
            return replace(response, usage=replace(response.usage, calls=2))

    def _attempt(self, request: ModelRequest) -> ModelResponse:
        started = time.monotonic()
        returncode, stdout, stderr = self._run(request)
        wall_s = time.monotonic() - started
        try:
            payload = json.loads(stdout)
        except json.JSONDecodeError:
            payload = None
        if not isinstance(payload, dict):
            raise _failure(f"claude exited {returncode}: {stderr.strip() or stdout.strip()}")
        # Error replies carry their message in `result`, so look at `is_error` first.
        if payload.get("is_error") or returncode != 0:
            detail = payload.get("result") or payload.get("errors") or payload.get("subtype")
            message = f"claude failed (exit {returncode}): {detail or stderr.strip()}"
            if payload.get("api_error_status") == 429:
                raise QuotaError(" ".join(message.split())[:500])
            raise _failure(message)
        return self._response(request, payload, wall_s)

    def _run(self, request: ModelRequest) -> tuple[int, str, str]:
        with tempfile.TemporaryDirectory(prefix="ctxlayer-claude-") as workdir:
            try:
                process = subprocess.Popen(
                    self.command(request),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=workdir,
                    env=child_env(),
                    encoding="utf-8",
                    errors="replace",
                    start_new_session=True,  # so a timeout can kill the whole process group
                )
            except OSError as error:
                raise ProviderError(f"cannot start {self.executable}: {error}") from error
            try:
                stdout, stderr = process.communicate(request.prompt, timeout=self.timeout_s)
            except subprocess.TimeoutExpired as error:
                _kill_group(process)
                raise ProviderError(f"claude timed out after {self.timeout_s:g} s") from error
            except BaseException:
                _kill_group(process)
                raise
            return process.returncode, stdout, stderr

    def _response(
        self, request: ModelRequest, payload: dict[str, Any], wall_s: float
    ) -> ModelResponse:
        data = None
        if request.schema is not None:
            data = payload.get("structured_output")
            if data is None:
                raise ProviderError("claude reply has no structured_output")
        text = payload.get("result")
        if request.schema is not None and not text:
            text = json.dumps(data)
        if not isinstance(text, str):
            raise ProviderError("claude reply has no result text")
        tokens = payload.get("usage") or {}
        api_ms = payload.get("duration_api_ms")
        usage = Usage(
            calls=1,
            input_tokens=sum(tokens.get(field) or 0 for field in _INPUT_TOKEN_FIELDS),
            output_tokens=tokens.get("output_tokens") or 0,
            latency_s=api_ms / 1000 if api_ms else wall_s,
            cost_usd_est=payload.get("total_cost_usd") or 0.0,
        )
        return ModelResponse(text, data, usage, request.model, self.name)
