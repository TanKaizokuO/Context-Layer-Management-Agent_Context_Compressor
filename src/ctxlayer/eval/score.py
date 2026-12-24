"""Deterministic scoring of one answer to one synthetic probe (`docs/metric.md`, section 3.5).

Pure functions, no model. `score` is the only entry point.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from ctxlayer.eval.dataset import MAX_EXACT_TOKENS, Probe, fold, normalise

# A sign only counts when it does not follow a word: "ORD-88213" holds 88213, not -88213.
_NUMBER = re.compile(r"(?<![\w.])-\d+(?:\.\d+)?|\d+(?:\.\d+)?|(?<![\w.])\.\d+")
_WORD = r"[^\W\d_]+"

# How the number scorer reads "the unit, if present". The word after a number is its unit unless
# it is one of these, which only carry on the sentence ("1438 were billed twice").
_NOT_UNITS = frozenset(
    """a about after all altogether an and are approximately as at be because been before being but
    by can could did do does each exactly for from had has have if in is may might must not of on or
    overall per roughly should since so than that the then to total was were when which who whose
    will with would""".split()  # noqa: SIM905
)
# These change the value, so no later word can excuse them ("5 million rows" is not "5 rows").
_SCALES = frozenset(
    "hundred thousand million billion trillion lakh crore dozen percent k m bn".split()  # noqa: SIM905
)
_CURRENCY_CODES = frozenset("aud cad chf cny eur gbp inr jpy usd".split())  # noqa: SIM905
_UNIT_WINDOW = 3  # words searched for a unit: "1438 affected baskets"


class Outcome(StrEnum):
    CORRECT = "correct"
    LOST = "lost"
    STALE = "stale"
    WRONG = "wrong"


@dataclass(frozen=True)
class Answer:
    """What the answerer returned for one probe."""

    found: bool
    answer: str


def _present(text: str, value: str) -> bool:
    """True if `value` occurs in `text` as a whole-token sequence.

    A letter, digit or underscore on either side means it is part of a longer token, and so does a
    decimal point that joins it to another digit.
    """
    needle = normalise(value)
    pattern = re.escape(needle)
    if re.match(r"\w", needle[0]):
        pattern = r"(?<!\w)" + pattern
    if re.match(r"\w", needle[-1]):
        pattern += r"(?!\w)"
    if needle[0].isdigit():
        pattern = r"(?<!\d\.)" + pattern
    if needle[-1].isdigit():
        pattern += r"(?!\.\d)"
    return re.search(pattern, fold(text)) is not None


def _numbers(text: str) -> list[re.Match[str]]:
    return list(_NUMBER.finditer(fold(text).replace("\u2212", "-")))


def _is_currency_symbol(char: str) -> bool:
    return unicodedata.category(char) == "Sc"


def _unit_allowed(match: re.Match[str], units: Sequence[str]) -> bool:
    """True if every unit written next to the number is in `units`, or there is none."""
    allowed = {normalise(unit) for unit in units}

    before = match.string[: match.start()].rstrip()
    if before and _is_currency_symbol(before[-1]):
        if before[-1] not in allowed:
            return False
    else:
        code = re.search(rf"{_WORD}$", before)
        if code and code[0] in _CURRENCY_CODES and code[0] not in allowed:
            return False

    after = match.string[match.end() :].lstrip()
    if after and (after[0] == "%" or _is_currency_symbol(after[0])):
        return after[0] in allowed
    after = re.sub(rf"^-(?={_WORD})", "", after)  # "45-minute"
    word = re.match(_WORD, after)
    if word is None or word[0] in _NOT_UNITS:
        return True
    # Only words that run on from the number: punctuation ends the phrase.
    phrase = re.match(rf"{_WORD}(?:[ -]{_WORD}){{0,{_UNIT_WINDOW - 1}}}", after)
    assert phrase is not None  # `word` matched, so this does too
    if word[0] in _SCALES:
        return any(re.match(rf"{re.escape(unit)}(?!\w)", phrase[0]) for unit in allowed)
    return any(_present(phrase[0], unit) for unit in allowed)


def _is_stale(probe: Probe, text: str) -> bool:
    """True if the answer matches a listed superseded value."""
    if any(_present(text, wrong) for wrong in probe.wrong_values):
        return True
    if probe.scorer != "number":
        return False
    given = {Decimal(match[0]) for match in _numbers(text)}
    listed = (normalise(wrong) for wrong in probe.wrong_values)
    return any(Decimal(wrong) in given for wrong in listed if _NUMBER.fullmatch(wrong))


def _passes_exact(probe: Probe, text: str) -> bool:
    if len(normalise(text).split()) > MAX_EXACT_TOKENS:
        return False
    return any(_present(text, alias) for alias in probe.gold)


def _passes_number(probe: Probe, text: str) -> bool:
    found = _numbers(text)
    if len(found) != 1:
        return False
    if Decimal(found[0][0]) != Decimal(probe.gold["value"]):
        return False
    return _unit_allowed(found[0], probe.gold["units"])


def _passes_keywords(probe: Probe, text: str) -> bool:
    return all(any(_present(text, alias) for alias in group) for group in probe.gold["all_of"])


_SCORERS = {"exact": _passes_exact, "number": _passes_number, "keywords": _passes_keywords}


def score(probe: Probe, answer: Answer | None) -> Outcome:
    """The one outcome for `answer`; None means the reply had no entry for this probe."""
    if answer is None:
        return Outcome.LOST
    if probe.scorer is None:  # abstain: the right answer is "not in context"
        return Outcome.WRONG if answer.found else Outcome.CORRECT
    if not answer.found or not answer.answer.strip():
        return Outcome.LOST
    if _is_stale(probe, answer.answer):
        return Outcome.STALE
    if _SCORERS[probe.scorer](probe, answer.answer):
        return Outcome.CORRECT
    return Outcome.WRONG
