from pathlib import Path
from typing import Any

import pytest

from ctxlayer.eval.dataset import Probe, load_dataset
from ctxlayer.eval.score import Answer, Outcome, score

BENCH = Path(__file__).resolve().parents[2] / "bench"

CORRECT, LOST, STALE, WRONG = Outcome.CORRECT, Outcome.LOST, Outcome.STALE, Outcome.WRONG


def probe(scorer: str | None, gold: Any, *wrong: str, category: str = "value") -> Probe:
    return Probe("q1", category, "?", scorer, gold, wrong, ("s01",))


def exact(*aliases: str, wrong: tuple[str, ...] = ()) -> Probe:
    return probe("exact", list(aliases), *wrong)


def number(value: str, *units: str, wrong: tuple[str, ...] = ()) -> Probe:
    return probe("number", {"value": value, "units": list(units)}, *wrong)


def keywords(*groups: list[str], wrong: tuple[str, ...] = ()) -> Probe:
    return probe("keywords", {"all_of": list(groups)}, *wrong)


ORDER = exact("ORD-88213", "88213")
ACCOUNT = exact("mig_reader_ro")
TTL = exact("36 hours", "36h", wrong=("10 minutes", "10 min"))
DATE = exact("April 5", "5 April")
PORT_NEW = exact("6543", wrong=("5432",))
PORT = exact("5432")
ROWS = number("1200", "rows", "row")
YEN = number("148600", "jpy", "yen", "¥")
MINUTES = number("45", "minutes", "minute", "min")
BARE = number("5432")
MOVED = number("6543", "port", wrong=("5432",))
NOTHING = probe(None, None, category="abstain")

# (case, probe, answer text with found=true, outcome)
CASES: list[tuple[str, Probe, str, Outcome]] = [
    # exact
    ("equals an alias", ORDER, "ORD-88213", CORRECT),
    ("case and outer punctuation", ORDER, ' "ord-88213". ', CORRECT),
    ("alias inside a sentence", ORDER, "the order is ORD-88213", CORRECT),
    ("second alias", ORDER, "#88213", CORRECT),
    ("alias inside a longer number", ORDER, "ORD-882137", WRONG),
    ("alias inside a longer word", exact("redis"), "Redisson", WRONG),
    ("alias ending a longer word", exact("rail"), "trail", WRONG),
    ("identifier extended by underscore", ACCOUNT, "mig_reader_ro_old", WRONG),
    ("identifier prefixed by a letter", ACCOUNT, "xmig_reader_ro", WRONG),
    ("identifier in backticks", ACCOUNT, "`mig_reader_ro`", CORRECT),
    ("digits after a decimal point", TTL, "1.36 hours", WRONG),
    ("digits before a decimal part", exact("version 2"), "version 2.5", WRONG),
    ("date followed by a longer day", DATE, "April 50", WRONG),
    ("markdown emphasis", TTL, "**36 hours**", CORRECT),
    (
        "exactly 12 tokens",
        TTL,
        "one two three four five six seven eight nine ten 36 hours",
        CORRECT,
    ),
    ("13 tokens", TTL, "zero one two three four five six seven eight nine ten 36 hours", WRONG),
    (
        "long answer listing every option",
        PORT,
        "it could be 3306 or 5432 or 6379 or 27017 or 8080 or 9200",
        WRONG,
    ),
    (
        "long answer listing a stale option",
        PORT_NEW,
        "it could be 3306 or 5432 or 6379 or 27017 or 8080 or 6543",
        STALE,
    ),
    ("superseded value alone", PORT_NEW, "5432", STALE),
    ("superseded value denied", PORT_NEW, "not 5432", STALE),
    ("current and superseded together", PORT_NEW, "6543, not 5432", STALE),
    ("superseded value inside a longer number", PORT_NEW, "54321", WRONG),
    ("second superseded spelling", TTL, "10 min", STALE),
    ("superseded phrase", TTL, "first 10 minutes, now 36 hours", STALE),
    # Section 3.5 has no negation rule: only a listed value can be rejected.
    ("denied gold passes, a known limit", PORT, "not 5432", CORRECT),
    ("leading article", exact("Redis"), "the Redis", CORRECT),
    ("punctuation around the alias", exact('"Lantern."'), "the lantern tool", CORRECT),
    (
        "a leading article is not a token",
        TTL,
        "The one two three four five six seven eight nine ten 36 hours",
        CORRECT,
    ),
    (
        "outer punctuation is not a token",
        TTL,
        "one two three four five six seven eight nine ten 36 hours .",
        CORRECT,
    ),
    ("article inside the alias", exact("the Lantern"), "Lantern", CORRECT),
    ("full-width characters", ORDER, "ＯＲＤ－８８２１３", CORRECT),
    ("casefold beyond lower case", exact("Straße"), "STRASSE", CORRECT),
    ("combining accent", exact("Kyōto"), "Kyo\u0304to", CORRECT),
    ("accent is not ignored", exact("Kyōto"), "Kyoto", WRONG),
    ("non-breaking space and newline", TTL, "36\u00a0 \nhours", CORRECT),
    ("not in context said as found", PORT, "not in context", WRONG),
    # number
    ("thousands separator in the answer", ROWS, "1,200", CORRECT),
    ("no separator", ROWS, "1200", CORRECT),
    ("equal as a decimal", ROWS, "1200.0", CORRECT),
    ("off by one", ROWS, "1201", WRONG),
    ("sign matters", ROWS, "-1200", WRONG),
    ("unicode minus sign", ROWS, "\u22121200", WRONG),
    ("hyphen in an identifier is no sign", number("88213"), "ORD-88213", CORRECT),
    ("leading decimal point is not dropped", number("5"), ".5", WRONG),
    ("two numbers", ROWS, "1200 or 1300", WRONG),
    ("the number twice", ROWS, "1200 (1200 rows)", WRONG),
    ("a part of a total", ROWS, "1200 of 5000", WRONG),
    ("number written in words", ROWS, "twelve hundred", WRONG),
    ("listed unit", ROWS, "1200 rows", CORRECT),
    ("unlisted unit", ROWS, "1200 orders", WRONG),
    ("adjective before the unit", ROWS, "1,200 affected rows", CORRECT),
    ("sentence carries on", ROWS, "1200 were affected", CORRECT),
    ("sentence around the number", ROWS, "there are 1200 rows.", CORRECT),
    ("punctuation ends the phrase", ROWS, "1200, all orders", CORRECT),
    ("unit past the punctuation", ROWS, "1200 orders, not rows", WRONG),
    ("unit too far away", ROWS, "1200 new big red rows", WRONG),
    ("hyphenated unit", MINUTES, "45-minute", CORRECT),
    ("singular not listed", number("45", "minutes"), "45-minute", WRONG),
    ("glued unit", number("45", "s"), "45s", CORRECT),
    ("wrong time unit", MINUTES, "45 seconds", WRONG),
    ("scale word changes the value", ROWS, "1200 thousand rows", WRONG),
    ("scale letter changes the value", ROWS, "1200k", WRONG),
    ("listed scale word", number("5", "million"), "5 million", CORRECT),
    ("percent sign", ROWS, "1200%", WRONG),
    ("listed percent sign", number("12", "%"), "12 %", CORRECT),
    ("currency symbol before", YEN, "¥148,600", CORRECT),
    ("unit after", YEN, "148600 yen", CORRECT),
    ("currency code before", YEN, "JPY 148,600", CORRECT),
    ("currency code glued after", YEN, "148600JPY", CORRECT),
    ("unit after an adjective", YEN, "148600 Japanese yen", CORRECT),
    ("other currency symbol before", YEN, "$148,600", WRONG),
    ("other currency symbol after", YEN, "148600 €", WRONG),
    ("other currency code before", YEN, "USD 148600", WRONG),
    ("other currency word after", YEN, "148600 dollars", WRONG),
    ("no units listed, none given", BARE, "5432", CORRECT),
    ("no units listed, one given", BARE, "5432 seconds", WRONG),
    ("no units listed, sentence", BARE, "port 5432 is the default", CORRECT),
    ("superseded number", MOVED, "5432", STALE),
    ("superseded number in another form", MOVED, "5432.00", STALE),
    ("superseded number beside the current one", MOVED, "6543 (was 5432)", STALE),
    ("superseded number denied", MOVED, "not 5432", STALE),
    ("unlisted number", MOVED, "7000", WRONG),
    ("superseded phrase on a number probe", number("6", wrong=("ten",)), "ten", STALE),
    # keywords
    ("one group", keywords(["redis"]), "kept in Redis", CORRECT),
    ("any alias of a group", keywords(["lift", "elevator"]), "it has an elevator", CORRECT),
    ("every group", keywords(["retry"], ["new"]), "each retry gets a new one", CORRECT),
    ("a group missing", keywords(["retry"], ["new"]), "each retry reuses it", WRONG),
    ("keyword inside a longer word", keywords(["card"]), "it was discarded", WRONG),
    ("keyword starting a longer word", keywords(["train"]), "training", WRONG),
    ("keyword inside an identifier", keywords(["log"]), "audit_log", WRONG),
    ("keyword before a hyphen", keywords(["knee"]), "a knee-friendly stay", CORRECT),
    ("keyword before a possessive", keywords(["finance"]), "finance's export", CORRECT),
    ("no length limit", keywords(["kafka"]), "word " * 40 + "kafka", CORRECT),
    ("superseded value present", keywords(["april 5"], wrong=("april 3",)), "April 3", STALE),
    (
        "keywords met but superseded present",
        keywords(["april 5"], wrong=("april 3",)),
        "April 5, not April 3",
        STALE,
    ),
    # abstain
    ("abstain answered anyway", NOTHING, "Tuesday", WRONG),
    ("abstain found with no text", NOTHING, "", WRONG),
    # lost
    ("found but empty", PORT, "  ", LOST),
]


@pytest.mark.parametrize(
    "item,text,expected", [case[1:] for case in CASES], ids=[case[0] for case in CASES]
)
def test_scorer(item: Probe, text: str, expected: Outcome) -> None:
    assert score(item, Answer(True, text)) == expected


def test_table_has_at_least_40_cases_with_unique_names() -> None:
    names = [case[0] for case in CASES]
    assert len(names) >= 40
    assert len(set(names)) == len(names)


@pytest.mark.parametrize("item", [ORDER, ROWS, keywords(["x"]), PORT_NEW])
def test_found_false_is_lost_whatever_the_text(item: Probe) -> None:
    for text in ("", "ORD-88213", "1200", "x", "5432"):
        assert score(item, Answer(False, text)) == LOST


@pytest.mark.parametrize("item", [ORDER, ROWS, keywords(["x"]), NOTHING])
def test_missing_answer_is_lost(item: Probe) -> None:
    assert score(item, None) == LOST


def test_abstaining_on_an_abstain_probe_is_correct() -> None:
    assert score(NOTHING, Answer(False, "")) == CORRECT


DATASET = [
    (f"{scenario.id}/{item.id}", item)
    for _, scenario in load_dataset(BENCH)
    for item in scenario.probes
    if item.scorer is not None
]


@pytest.mark.parametrize("item", [p for _, p in DATASET], ids=[name for name, _ in DATASET])
def test_every_frozen_probe_accepts_its_gold_and_rejects_superseded_values(item: Probe) -> None:
    if item.scorer == "exact":
        good = list(item.gold)
    elif item.scorer == "number":
        value = item.gold["value"]
        good = [value, f"{int(value):,}" if value.isdigit() else value]
        good += [f"{value} {unit}" for unit in item.gold["units"]]
    else:
        groups = item.gold["all_of"]
        good = [", ".join(group[i % len(group)] for group in groups) for i in range(12)]
    for text in good:
        assert score(item, Answer(True, text)) == CORRECT, text
    for wrong in item.wrong_values:
        assert score(item, Answer(True, wrong)) == STALE, wrong
