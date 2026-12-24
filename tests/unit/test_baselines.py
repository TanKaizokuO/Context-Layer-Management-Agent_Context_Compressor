import pytest

from ctxlayer.compressors import base
from ctxlayer.compressors.baselines import RandomTurns, TruncateRecent
from ctxlayer.errors import BudgetError, CtxError
from ctxlayer.tokens import HeuristicCounter, TiktokenCounter, TokenCounter
from ctxlayer.types import Budget, Transcript, Turn

COUNTER = HeuristicCounter()
NAMES = ("truncate_recent", "random_turns")
PINS = ("never touch  the prod DB", "  ticket ORD-7 — café 🎉  ")


def transcript(turns: int = 12) -> Transcript:
    return Transcript(
        "t",
        tuple(
            Turn(
                f"t{i:04d}", "user" if i % 2 else "assistant", f"turn {i} " + "word " * (i % 5 * 4)
            )
            for i in range(1, turns + 1)
        ),
    )


def make(name: str, counter: TokenCounter = COUNTER, seed: int = 7) -> base.Compressor:
    return base.spec_for(name).factory(base.Resources(counter, seed=seed))


def lines(source: Transcript) -> list[str]:
    return [f"[{turn.id} {turn.role}] {turn.content}" for turn in source.turns]


@pytest.mark.parametrize("name", NAMES)
def test_registry_builds_each_baseline(name: str) -> None:
    compressor = make(name)
    assert compressor.name == name
    assert base.spec_for(name).calls(transcript(), COUNTER) == 0


def test_registry_rejects_unknown_and_taken_names() -> None:
    with pytest.raises(CtxError, match="unknown compressor 'nope'"):
        base.spec_for("nope")
    for name in ("truncate_recent", "full", "none"):
        with pytest.raises(CtxError, match="taken"):
            base.register(name, TruncateRecent)  # type: ignore[arg-type]


@pytest.mark.parametrize("name", NAMES)
def test_pins_are_copied_word_for_word_to_the_top(name: str) -> None:
    result = make(name).compress(transcript(), Budget(60), pins=PINS)
    assert result.text.startswith("\n".join(PINS) + "\n")
    assert result.output_tokens == COUNTER.count(result.text) <= 60


@pytest.mark.parametrize("name", NAMES)
def test_pins_over_the_budget_raise(name: str) -> None:
    with pytest.raises(BudgetError, match="pins take"):
        make(name).compress(transcript(), Budget(3), pins=PINS)


@pytest.mark.parametrize("name", NAMES)
def test_pins_that_fill_the_budget_leave_nothing_else(name: str) -> None:
    result = make(name).compress(transcript(), Budget(COUNTER.count("abcd" * 5)), pins=["abcd" * 5])
    assert result.text == "abcd" * 5


@pytest.mark.parametrize("name", NAMES)
def test_empty_transcript_gives_empty_text(name: str) -> None:
    result = make(name).compress(Transcript("t", ()), Budget(10))
    assert (result.text, result.source_tokens, result.output_tokens) == ("", 0, 0)


@pytest.mark.parametrize("name", NAMES)
def test_a_source_under_budget_is_returned_unchanged(name: str) -> None:
    source = transcript(3)
    size = COUNTER.count(source.render())
    result = make(name).compress(source, Budget(size))
    assert result.text == source.render()
    assert (result.meta["passthrough"], result.dropped, result.usage.calls) == (True, (), 0)
    pinned = make(name).compress(source, Budget(size + 40), pins=["keep"])
    assert pinned.text == "keep\n" + source.render()
    assert pinned.meta["passthrough"] is True
    assert "passthrough" not in make(name).compress(source, Budget(size - 1)).meta


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("counter_name", ["heuristic", "tiktoken"])
def test_output_never_goes_over_budget(name: str, counter_name: str) -> None:
    counter: TokenCounter = COUNTER
    if counter_name == "tiktoken":
        try:
            counter = TiktokenCounter()
        except CtxError as error:
            pytest.skip(f"tiktoken unavailable offline: {error}")
    for budget in range(1, 201, 3):
        result = make(name, counter).compress(transcript(), Budget(budget))
        assert counter.count(result.text) <= budget


def test_truncate_recent_keeps_the_newest_text_that_fits() -> None:
    source = transcript()
    text = source.render()
    result = TruncateRecent(COUNTER).compress(source, Budget(50))
    assert result.text == text[-200:]  # 50 tokens are 200 ascii bytes
    assert COUNTER.count(text[-201:]) == 51
    reasons = {item.id: item.reason for item in result.dropped}
    cut = len(text) - 200
    start = 0
    for turn, line in zip(source.turns, lines(source), strict=True):
        expected = "budget" if start + len(line) <= cut else "partly_cut" if start < cut else None
        assert reasons.get(turn.id) == expected, turn.id
        start += len(line) + 1


def test_random_turns_keeps_whole_turns_in_source_order() -> None:
    source = transcript()
    result = RandomTurns(COUNTER).compress(source, Budget(60))
    dropped = {item.id for item in result.dropped}
    kept = [
        line
        for turn, line in zip(source.turns, lines(source), strict=True)
        if turn.id not in dropped
    ]
    assert result.text == "\n".join(kept)
    assert 0 < len(kept) < len(source.turns)
    # Greedy to the end: no dropped turn would still fit.
    for line in set(lines(source)) - set(kept):
        longer = sorted([*kept, line], key=lines(source).index)
        assert COUNTER.count("\n".join(longer)) > 60


def test_random_turns_is_decided_by_the_seed() -> None:
    source = transcript()
    first = make("random_turns", seed=1).compress(source, Budget(60)).text
    assert make("random_turns", seed=1).compress(source, Budget(60)).text == first
    others = {make("random_turns", seed=s).compress(source, Budget(60)).text for s in range(2, 8)}
    assert others != {first}
    # The newest turns have no priority, which is what tells it from truncate_recent.
    assert first != make("truncate_recent").compress(source, Budget(60)).text
