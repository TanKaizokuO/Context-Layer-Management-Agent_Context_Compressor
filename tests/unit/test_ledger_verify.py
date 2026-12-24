from typing import Any

import pytest

from ctxlayer.ledger.model import Fact
from ctxlayer.ledger.verify import verify
from ctxlayer.types import Transcript, Turn

SESSION = Transcript(
    "s",
    (
        Turn("t1", "user", "The service listens on port 5432."),
        Turn("t2", "assistant", "Moved it:  the service now   listens on PORT 6000."),
        Turn("t3", "user", "Keep the old logs."),
    ),
)


def fact(id: str = "f1", **changes: Any) -> Fact:
    values: dict[str, Any] = {
        "kind": "value",
        "text": "The port is 5432",
        "source_turns": ("t1",),
        "quote": "listens on port 5432",
        **changes,
    }
    return Fact(id, **values)


def moved(id: str = "f2", **changes: Any) -> Fact:
    return fact(
        id,
        **{
            "text": "The port is 6000",
            "source_turns": ("t2",),
            "quote": "now listens on port 6000",
            **changes,
        },
    )


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"source_turns": ("t9",)}, "unknown_turn"),
        ({"source_turns": ("t1", "t9")}, "unknown_turn"),
        ({"source_turns": ()}, "unknown_turn"),
        ({"quote": "listens on port 9999"}, "unverified_quote"),
        ({"quote": "  "}, "unverified_quote"),
        ({"source_turns": ("t3",)}, "unverified_quote"),  # the quote is in a turn not cited
        ({"text": "The port is 6000"}, "unverified_number"),  # the number is too
    ],
)
def test_each_drop_reason(changes: dict[str, Any], reason: str) -> None:
    checked = verify([fact(**changes)], SESSION)
    assert checked.facts == ()
    assert [(item.id, item.reason) for item in checked.dropped] == [("f1", reason)]


def test_a_quote_may_differ_in_case_and_spacing_only() -> None:
    checked = verify([moved(quote="The service NOW listens\non port 6000")], SESSION)
    assert [kept.id for kept in checked.facts] == ["f2"]


@pytest.mark.parametrize(
    ("turn", "text", "passes"),
    [
        ("port 5432", "it is 54", False),
        ("port 5432", "it is 432", False),
        ("port 54", "it is 5432", False),
        ("limit 1,000 rows", "1000 rows at most", True),
        ("limit 1000 rows", "1,000 rows at most", True),
        ("limit 1,000,000 rows", "1000000 rows at most", True),
        ("limit 1,000 rows", "000 rows at most", False),
        ("takes 2.5 s", "takes 2 s", False),
        ("takes 2.5 s", "takes 5 s", False),
        ("takes 2 s", "takes 2.5 s", False),
        ("runs python 3.12.1", "python 3.12", False),
        ("release 1.2.3.", "release 1.2.3", True),
        ("db at localhost:5432/app", "port 5432", True),
        ("wait 45s then stop", "wait 45 seconds", True),
        ("sizes 3,40 and 7", "sizes 3 and 40", True),
    ],
)
def test_numbers_are_compared_as_whole_tokens(turn: str, text: str, passes: bool) -> None:
    session = Transcript("s", (Turn("t1", "user", turn),))
    checked = verify([fact(text=text, quote=turn)], session)
    assert [item.reason for item in checked.dropped] == ([] if passes else ["unverified_number"])


def test_numbers_may_come_from_any_cited_turn() -> None:
    both = fact(text="The port went from 5432 to 6000", source_turns=("t1", "t2"))
    assert verify([both], SESSION).dropped == ()


def test_a_supersede_link_marks_the_older_fact() -> None:
    checked = verify([fact(superseded_by="f2"), moved()], SESSION)
    assert [(kept.id, kept.status) for kept in checked.facts] == [
        ("f1", "superseded"),
        ("f2", "active"),
    ]
    assert checked.warnings == ()


@pytest.mark.parametrize(
    "replacement", [[], [moved(quote="port 7000")], [moved(source_turns=("t9",))]]
)
def test_the_older_fact_stays_active_without_a_verified_replacement(
    replacement: list[Fact],
) -> None:
    older = fact(superseded_by="f2", status="superseded")
    checked = verify([older, *replacement], SESSION)
    (kept,) = checked.facts
    assert (kept.id, kept.status, kept.superseded_by) == ("f1", "active", None)
    assert "f1 stays active" in checked.warnings[0]


def test_a_cycle_leaves_both_active_with_a_warning() -> None:
    facts = [
        fact(superseded_by="f2"),
        moved(superseded_by="f1"),
        fact("f3", superseded_by="f1"),  # leads into the cycle but is not part of it
    ]
    checked = verify(facts, SESSION)
    assert [(kept.id, kept.status) for kept in checked.facts] == [
        ("f1", "active"),
        ("f2", "active"),
        ("f3", "superseded"),
    ]
    assert len(checked.warnings) == 1 and "cycle" in checked.warnings[0]


def test_a_fact_cannot_supersede_itself() -> None:
    checked = verify([fact(superseded_by="f1")], SESSION)
    assert checked.facts[0].status == "active"
    assert checked.warnings
