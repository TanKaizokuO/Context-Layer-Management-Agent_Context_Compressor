import pytest

from ctxlayer.compressors import base
from ctxlayer.errors import CtxError
from ctxlayer.tokens import HeuristicCounter, TiktokenCounter, TokenCounter
from ctxlayer.types import Budget, Transcript, Turn

COUNTER = HeuristicCounter()
FILLER = "We talked about the plan and the plan seemed fine to us."
FACTS = (
    "The pool limit is 40.",
    "Set max_retries in the worker.",
    "The config lives in deploy/prod/app.yaml now.",
)


def transcript() -> Transcript:
    turns = []
    for number, fact in enumerate(FACTS, start=1):
        content = f"{FILLER}\n{fact} {FILLER}"
        turns.append(Turn(f"t{number:04d}", "user" if number % 2 else "assistant", content))
    return Transcript("t", tuple(turns))


def compress(
    budget: int,
    source: Transcript | None = None,
    counter: TokenCounter = COUNTER,
    pins: tuple[str, ...] = (),
) -> base.CompressionResult:
    compressor = base.spec_for("extractive").factory(base.Resources(counter))
    return compressor.compress(source or transcript(), Budget(budget), pins=pins)


@pytest.mark.parametrize("counter_name", ["heuristic", "tiktoken"])
def test_output_never_goes_over_budget(counter_name: str) -> None:
    counter: TokenCounter = COUNTER
    if counter_name == "tiktoken":
        try:
            counter = TiktokenCounter()
        except CtxError as error:
            pytest.skip(f"tiktoken unavailable offline: {error}")
    for budget in range(1, 130, 3):
        result = compress(budget, counter=counter, pins=("pin",) if budget > 5 else ())
        assert counter.count(result.text) <= budget


def test_digits_identifiers_and_paths_win_over_filler() -> None:
    result = compress(45)
    assert result.text == (
        f"[t0001 user] {FACTS[0]}\n[t0002 assistant] {FACTS[1]}\n[t0003 user] {FACTS[2]}"
    )
    assert [(item.id, item.reason) for item in result.dropped] == [
        ("t0001", "partly_cut"),
        ("t0002", "partly_cut"),
        ("t0003", "partly_cut"),
    ]


def test_the_same_input_gives_the_same_output_in_source_order() -> None:
    result = compress(80)
    assert compress(80).text == result.text
    # A repeated line is kept once, the newest copy, and it stays where it stood.
    assert result.text.count(FILLER) == 1
    parts = (FACTS[0], "[t0002", FACTS[1], "[t0003", FACTS[2], FILLER)
    places = [result.text.index(part) for part in parts]
    assert places == sorted(places)


def test_a_turn_with_nothing_kept_is_listed_and_has_no_line() -> None:
    source = Transcript(
        "t", (Turn("a", "user", "well then " * 40), Turn("b", "user", "Port 5432 is open."))
    )
    result = compress(12, source)
    assert result.text == "[b user] Port 5432 is open."
    assert [(item.id, item.reason) for item in result.dropped] == [("a", "budget")]


def test_a_list_number_stays_with_its_item() -> None:
    source = Transcript("t", (Turn("a", "user", "2. Rotate key AB-12 today.\n" + "so so " * 40),))
    assert compress(15, source).text == "[a user] 2. Rotate key AB-12 today."
