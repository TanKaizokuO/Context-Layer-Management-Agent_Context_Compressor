"""The LLMLingua-2 wrapper with a stub in place of the model. None of this needs the extra."""

import subprocess
import sys
from collections.abc import Mapping
from types import ModuleType
from typing import Any

import pytest

from ctxlayer.compressors import base, lingua
from ctxlayer.errors import ProviderError
from ctxlayer.tokens import HeuristicCounter
from ctxlayer.types import Budget, Transcript, Turn

COUNTER = HeuristicCounter()
SOURCE = Transcript(
    "t",
    tuple(
        Turn(f"t{i:04d}", "user" if i % 2 else "assistant", " ".join(["word"] * 40))
        for i in range(1, 6)
    ),
)


class Stub:
    """Keeps the first words of each text: `overshoot` times as many as the rate asks, and
    never a smaller share than `floor`, as when digits are reserved."""

    def __init__(self, overshoot: float = 1.0, floor: float = 0.0) -> None:
        self.overshoot = overshoot
        self.floor = floor
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def compress_prompt(self, context: list[str], **options: Any) -> Mapping[str, Any]:
        self.calls.append((context, options))
        share = min(1.0, max(self.floor, options["rate"] * self.overshoot))
        return {
            "compressed_prompt_list": [
                " ".join(text.split()[: int(len(text.split()) * share)]) for text in context
            ]
        }

    @property
    def rates(self) -> list[float]:
        return [options["rate"] for _, options in self.calls]


def compress(stub: Stub, budget: int = 80, source: Transcript = SOURCE) -> base.CompressionResult:
    return lingua.Lingua(COUNTER, lambda: stub).compress(source, Budget(budget))


def test_each_turn_is_compressed_apart_and_keeps_its_id() -> None:
    stub = Stub()
    result = compress(stub)
    assert [line.split("] ")[0] for line in result.text.split("\n")] == [
        f"[{turn.id} {turn.role}" for turn in SOURCE.turns
    ]
    assert result.output_tokens <= 80
    assert result.warnings == ()
    context, options = stub.calls[0]
    assert context == [turn.content for turn in SOURCE.turns]
    assert options["use_context_level_filter"] is False
    assert options["force_reserve_digit"] is True
    assert options["drop_consecutive"] is True
    assert options["force_tokens"] == ["\n", ".", "?", "!", ","]


def test_an_overshoot_lowers_the_rate_until_the_text_fits() -> None:
    stub = Stub(overshoot=1.6)
    result = compress(stub)
    assert result.output_tokens <= 80
    assert result.meta["passes"] == len(stub.calls) > 1
    assert stub.rates == sorted(set(stub.rates), reverse=True)
    assert result.meta["rate"] == stub.rates[-1]


def test_it_stops_after_three_retries_and_says_it_is_over() -> None:
    stub = Stub(floor=0.5)
    result = compress(stub)
    assert len(stub.calls) == 4
    assert result.warnings == ("over_budget",)
    assert result.output_tokens > 80


def test_a_turn_with_no_text_left_has_no_line_and_is_listed() -> None:
    source = Transcript("t", (Turn("a", "user", "ok"), Turn("b", "user", "word " * 200)))
    result = compress(Stub(), 60, source)
    assert result.text.startswith("[b user] word")
    assert [(item.id, item.reason) for item in result.dropped] == [
        ("a", "no_text_kept"),
        ("b", "partly_cut"),
    ]


def test_a_source_that_fits_never_loads_the_model() -> None:
    def load() -> lingua.PromptCompressing:
        raise AssertionError("loaded")

    result = lingua.Lingua(COUNTER, load).compress(SOURCE, Budget(10_000))
    assert result.text == SOURCE.render()


def test_load_time_is_apart_from_compression_time(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [0.0]
    monkeypatch.setattr(lingua, "perf_counter", lambda: now[0])
    loads = []

    class Slow(Stub):
        def compress_prompt(self, context: list[str], **options: Any) -> Mapping[str, Any]:
            now[0] += 2
            return super().compress_prompt(context, **options)

    def load() -> lingua.PromptCompressing:
        loads.append(1)
        now[0] += 100
        return Slow()

    compressor = lingua.Lingua(COUNTER, load)
    for _ in range(2):
        result = compressor.compress(SOURCE, Budget(80))
        assert result.meta["load_s"] == 100
        assert result.usage.latency_s == 2 * result.meta["passes"]
        assert result.usage.calls == 0
    assert len(loads) == 1


def from_registry() -> base.Compressor:
    return base.spec_for("lingua").factory(base.Resources(COUNTER))


def test_without_the_extra_the_error_names_the_setup_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "llmlingua", None)  # makes the import fail
    compressor = from_registry()
    with pytest.raises(ProviderError, match="make setup-lingua"):
        compressor.compress(SOURCE, Budget(80))


def fake_modules(monkeypatch: pytest.MonkeyPatch, snapshot_download: Any, compressor: Any) -> None:
    for name, attribute, value in (
        ("huggingface_hub", "snapshot_download", snapshot_download),
        ("llmlingua", "PromptCompressor", compressor),
    ):
        module = ModuleType(name)
        setattr(module, attribute, value)
        monkeypatch.setitem(sys.modules, name, module)


def test_without_the_model_the_error_names_the_setup_step(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(*args: Any, **kwargs: Any) -> str:
        raise FileNotFoundError("not in the cache")

    fake_modules(monkeypatch, missing, None)
    with pytest.raises(ProviderError, match="make setup-lingua"):
        from_registry().compress(SOURCE, Budget(80))


def test_the_model_is_pinned_local_and_runs_no_remote_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: dict[str, Any] = {}

    def snapshot_download(repo: str, **kwargs: Any) -> str:
        asked.update(kwargs, repo=repo)
        return "/cache/snapshot"

    def compressor(**kwargs: Any) -> Stub:
        asked.update(kwargs)
        return Stub()

    fake_modules(monkeypatch, snapshot_download, compressor)
    from_registry().compress(SOURCE, Budget(80))
    assert asked == {
        "repo": "microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank",
        "revision": "5f0c82792b7ea14c6484e015b6a072009496b7f2",
        "local_files_only": True,
        "model_name": "/cache/snapshot",
        "device_map": "cpu",
        "model_config": {"trust_remote_code": False},
        "use_llmlingua2": True,
    }


def test_importing_the_compressors_imports_no_model_library() -> None:
    code = (
        "import sys, ctxlayer.compressors\n"
        "heavy = {'torch', 'transformers', 'llmlingua', 'huggingface_hub'} & set(sys.modules)\n"
        "sys.exit(str(heavy) if heavy else 0)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
