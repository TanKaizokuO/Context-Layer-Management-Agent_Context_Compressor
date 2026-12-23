"""Token counting. The heuristic counter is the offline default."""

from __future__ import annotations

from typing import Protocol

from ctxlayer.errors import BudgetError, CtxError


class TokenCounter(Protocol):
    def count(self, text: str) -> int:
        """Number of tokens in `text`."""
        ...

    def truncate_to(self, text: str, n: int) -> str:
        """Longest prefix found that counts at most `n` tokens, cut between code points."""
        ...


def _check_limit(n: int) -> None:
    if n < 0:
        raise BudgetError(f"token limit must not be negative: {n}")


class HeuristicCounter:
    """`ceil(utf8_bytes / 4)`."""

    def count(self, text: str) -> int:
        return (len(text.encode("utf-8", "surrogatepass")) + 3) // 4

    def truncate_to(self, text: str, n: int) -> str:
        _check_limit(n)
        data = text.encode("utf-8", "surrogatepass")
        cut = n * 4
        if len(data) <= cut:
            return text
        # Step back over UTF-8 continuation bytes so no code point is split.
        while cut > 0 and data[cut] & 0xC0 == 0x80:
            cut -= 1
        return data[:cut].decode("utf-8", "surrogatepass")


class TiktokenCounter:
    """`o200k_base` counts. Needs the `eval` extra; a proxy for Claude's tokenizer."""

    def __init__(self, encoding: str = "o200k_base") -> None:
        try:
            import tiktoken
        except ImportError as error:
            raise CtxError("tiktoken is not installed; run `make setup`") from error
        try:
            self._encoding = tiktoken.get_encoding(encoding)
        except Exception as error:  # download, cache and name errors have no common base
            raise CtxError(f"cannot load {encoding}; run `make setup`: {error}") from error

    def _encode(self, text: str) -> list[int]:
        return list(self._encoding.encode(text, disallowed_special=()))

    def count(self, text: str) -> int:
        return len(self._encode(text))

    def truncate_to(self, text: str, n: int) -> str:
        _check_limit(n)
        tokens = self._encode(text)
        if len(tokens) <= n:
            return text
        for keep in range(n, 0, -1):
            # A token can end inside a code point; "ignore" drops that partial tail.
            prefix = bytes(self._encoding.decode_bytes(tokens[:keep])).decode("utf-8", "ignore")
            if self.count(prefix) <= n:
                return prefix
        return ""
