import pytest

from ctxlayer.errors import BudgetError, CtxError
from ctxlayer.tokens import HeuristicCounter, TiktokenCounter, TokenCounter

MULTIBYTE = "naïve café — 日本語テキスト 🎉🎉 end"


def tiktoken_counter() -> TiktokenCounter:
    try:
        return TiktokenCounter()
    except CtxError as error:
        pytest.skip(f"tiktoken unavailable offline: {error}")


@pytest.fixture(params=["heuristic", "tiktoken"])
def counter(request: pytest.FixtureRequest) -> TokenCounter:
    return HeuristicCounter() if request.param == "heuristic" else tiktoken_counter()


@pytest.mark.parametrize(
    ("text", "expected"), [("", 0), ("a", 1), ("abcd", 1), ("abcde", 2), ("é", 1), ("🎉🎉", 2)]
)
def test_heuristic_is_ceil_of_utf8_bytes_over_4(text: str, expected: int) -> None:
    assert HeuristicCounter().count(text) == expected


def test_count_is_monotonic_in_length(counter: TokenCounter) -> None:
    counts = [counter.count("word " * size) for size in range(50)]
    assert counts == sorted(counts)
    assert counts[-1] > counts[1]


def test_truncation_never_splits_a_code_point(counter: TokenCounter) -> None:
    for limit in range(counter.count(MULTIBYTE) + 2):
        cut = counter.truncate_to(MULTIBYTE, limit)
        assert MULTIBYTE.startswith(cut)
        assert counter.count(cut) <= limit


def test_truncation_keeps_all_that_fits(counter: TokenCounter) -> None:
    assert counter.truncate_to(MULTIBYTE, counter.count(MULTIBYTE)) == MULTIBYTE
    assert counter.truncate_to(MULTIBYTE, 0) == ""


def test_heuristic_truncation_is_tight() -> None:
    # 3-byte characters: 2 tokens are 8 bytes, so two whole characters fit.
    assert HeuristicCounter().truncate_to("日本語", 2) == "日本"


def test_negative_limit_raises(counter: TokenCounter) -> None:
    with pytest.raises(BudgetError):
        counter.truncate_to("abc", -1)
