"""LLMLingua-2 on the CPU, turn by turn so that turn ids survive. See `docs/lingua.md`.

Needs the `lingua` extra. Nothing heavy is imported until a transcript that does not fit is
compressed. A missing extra or model is an error: the caller chooses another compressor.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from time import perf_counter
from typing import Any, Protocol

from ctxlayer.compressors.base import (
    Body,
    CompressionResult,
    Dropped,
    Frame,
    compress_within,
    register,
)
from ctxlayer.errors import ProviderError
from ctxlayer.tokens import TokenCounter
from ctxlayer.types import Budget, Transcript, Turn, Usage

MODEL = "microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank"
REVISION = "5f0c82792b7ea14c6484e015b6a072009496b7f2"
FORCE_TOKENS = ("\n", ".", "?", "!", ",")
MAX_RETRIES = 3
MIN_RATE = 0.02  # llmlingua 0.2.2 fails on a rate of 0
RETRY_MARGIN = 0.95  # aim a little under the room, because the model keeps more than asked


class PromptCompressing(Protocol):
    """The part of `llmlingua.PromptCompressor` that is used."""

    def compress_prompt(self, context: list[str], **options: Any) -> Mapping[str, Any]: ...


def download() -> None:
    """Fetch what `load_model` then reads offline. `make setup-lingua` runs this."""
    import tiktoken
    from huggingface_hub import snapshot_download

    snapshot_download(MODEL, revision=REVISION)
    tiktoken.encoding_for_model("gpt-3.5-turbo")  # llmlingua counts tokens with this one


def load_model() -> PromptCompressing:
    """The pinned model from the local cache."""
    try:
        from huggingface_hub import snapshot_download
        from llmlingua import PromptCompressor
    except ImportError as error:
        raise ProviderError(
            f"the lingua extra is not installed; run `make setup-lingua`: {error}"
        ) from error
    try:
        # llmlingua tells the model family from its name, which the cache path holds.
        path = snapshot_download(MODEL, revision=REVISION, local_files_only=True)
        compressor: PromptCompressing = PromptCompressor(
            model_name=str(path),
            device_map="cpu",
            model_config={"trust_remote_code": False},
            use_llmlingua2=True,
        )
    except Exception as error:  # cache, file and load errors have no common base
        raise ProviderError(f"cannot load {MODEL}; run `make setup-lingua`: {error}") from error
    return compressor


def _render(turns: Sequence[Turn], texts: Sequence[str]) -> str:
    """As `Transcript.render`, without the turns that have no text left."""
    return "\n".join(
        f"[{turn.id} {turn.role}] {text.strip()}"
        for turn, text in zip(turns, texts, strict=True)
        if text.strip()
    )


class Lingua:
    """`meta.load_s` is the model load time; `usage.latency_s` is the compression alone."""

    name = "lingua"

    def __init__(
        self, counter: TokenCounter, load: Callable[[], PromptCompressing] = load_model
    ) -> None:
        self.counter = counter
        self._load = load
        self._model: PromptCompressing | None = None
        self._load_s = 0.0

    def _loaded(self) -> PromptCompressing:
        if self._model is None:
            started = perf_counter()
            self._model = self._load()
            self._load_s = perf_counter() - started
        return self._model

    def compress(
        self, transcript: Transcript, budget: Budget, *, pins: Sequence[str] = ()
    ) -> CompressionResult:
        def shrink(frame: Frame) -> Body:
            model = self._loaded()
            started = perf_counter()
            turns = transcript.turns
            contents = [turn.content for turn in turns]

            def size(body: str) -> int:
                return frame.counter.count(frame.join(body))

            # The pins and the turn labels are not the model's to shorten.
            fixed = size("\n".join(f"[{turn.id} {turn.role}] " for turn in turns))
            limit = frame.budget.max_tokens
            room = max(0, limit - fixed)
            content_tokens = max(1, frame.counter.count("\n".join(contents)))
            rate = max(MIN_RATE, min(1.0, room / content_tokens))

            passes = 0
            while True:
                passes += 1
                reply = model.compress_prompt(
                    list(contents),
                    rate=rate,
                    use_context_level_filter=False,  # it would drop whole turns
                    force_tokens=list(FORCE_TOKENS),
                    force_reserve_digit=True,
                    drop_consecutive=True,
                )
                texts: list[str] = reply["compressed_prompt_list"]
                body = _render(turns, texts)
                total = size(body)
                if total <= limit or passes > MAX_RETRIES or rate == MIN_RATE:
                    break
                rate = max(MIN_RATE, rate * RETRY_MARGIN * room / max(1, total - fixed))

            dropped = tuple(
                Dropped(turn.id, "partly_cut" if text.strip() else "no_text_kept")
                for turn, text in zip(turns, texts, strict=True)
                if text.strip() != turn.content.strip()
            )
            return Body(
                body,
                usage=Usage(latency_s=perf_counter() - started),
                dropped=dropped,
                warnings=("over_budget",) if total > limit else (),
                meta={"load_s": self._load_s, "passes": passes, "rate": rate},
            )

        return compress_within(transcript, budget, pins, self.counter, shrink)


register("lingua", lambda resources: Lingua(resources.counter))
