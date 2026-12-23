"""Seeded filler for rendered scenarios: logs, listings, test output, web text and small talk.

Every function is a pure function of its `random.Random`, so one seed gives one output. The pools
are deliberately bland: they state nothing a probe could ask about.
"""

from __future__ import annotations

import random
from collections.abc import Callable

CHAT = "chat"

_LOG_EVENTS = (
    "health check ok",
    "request completed",
    "cache lookup finished",
    "heartbeat sent",
    "metrics flushed",
    "worker slot released",
    "scheduled sweep finished, nothing to do",
    "config reload not needed",
)
_DIRS = ("src", "lib", "internal", "scripts", "assets", "fixtures", "helpers", "vendor")
_STEMS = (
    "index",
    "utils",
    "common",
    "loader",
    "format",
    "constants",
    "adapter",
    "registry",
    "render",
    "schema",
    "context",
    "options",
    "output",
    "buffer",
    "parser",
    "wrapper",
)
_SUFFIXES = (".py", ".md", ".yaml", ".json", ".txt", ".sh")
_TEST_AREAS = ("parsing", "formatting", "serialization", "paths", "dates", "helpers", "logging")
_TEST_CASES = (
    "accepts_empty_input",
    "round_trips_unicode",
    "rejects_bad_type",
    "keeps_order",
    "handles_missing_field",
    "is_idempotent",
    "uses_default",
    "strips_whitespace",
)
_HEADLINES = (
    "a practical overview",
    "what to know before you start",
    "questions people often ask",
    "an illustrated introduction",
    "community discussion thread",
    "frequently compared options",
    "a beginner's walkthrough",
    "archive of older articles",
)
_SNIPPETS = (
    "Sign in to see personalised suggestions and saved items.",
    "This article collects general advice from readers over several seasons.",
    "Scroll down for related reading, photographs and reader comments.",
    "Our editors update this overview from time to time.",
    "Some links on this page may earn the site a commission.",
    "Members can download a printable version of this piece.",
    "The discussion below has been lightly moderated.",
    "See the site map for every section and topic.",
)
_PAGE = (
    "Skip to main content",
    "Accept all cookies | Manage preferences | Reject optional cookies",
    "Home > Browse > Topics > Overview",
    "Subscribe to our newsletter for occasional updates.",
    "Share this page: email, print, copy link",
    "Was this page helpful? Yes / No",
    "Related: popular reading, newest additions, editor picks",
    "Language: English | Accessibility | Privacy | Terms",
    "We use cookies to keep the site working and to measure visits.",
    "Back to top",
    "Advertisement",
    "Loading more results...",
)
_STATES = ("unchanged", "queued", "held", "synced", "pending review", "archived")
_SMALL_TALK = (
    (
        "Sorry, stepped away to refill the kettle. Where were we?",
        "No problem. I will carry on from where we paused.",
    ),
    (
        "It is absolutely pouring outside, my window is rattling.",
        "Sounds cosy from a desk, less so for anyone walking. Carrying on.",
    ),
    (
        "My cat just walked across the keyboard, ignore any stray characters.",
        "Noted, I have ignored them. Hello to the cat.",
    ),
    (
        "Lunch was a sandwich eaten over the sink. Glamorous.",
        "A classic. I will keep going while you recover.",
    ),
    (
        "The neighbours are drilling again, so forgive slow replies.",
        "Take your time, there is no rush on my side.",
    ),
    (
        "I should really get a better chair.",
        "Your back would probably agree. Shall I continue?",
    ),
    (
        "Back. That call ran long and said very little.",
        "Those happen. Picking up again now.",
    ),
    (
        "Do you ever get tired of reading this stuff? Rhetorical.",
        "I will take it as rhetorical and keep reading.",
    ),
)


def _clock(rng: random.Random, day: int) -> str:
    return f"2026-11-{day}T{rng.randint(8, 19):02d}:{rng.randint(0, 59):02d}Z"


def _log(rng: random.Random, label: str, day: int) -> str:
    level = rng.choice(("INFO", "INFO", "INFO", "DEBUG", "DEBUG"))
    return (
        f"{_clock(rng, day)} {level:5} [{label}] {rng.choice(_LOG_EVENTS)} "
        f"trace={rng.getrandbits(32):08x}"
    )


def _files(rng: random.Random, label: str, day: int) -> str:
    name = f"{rng.choice(_STEMS)}_{rng.choice(_STEMS)}{rng.choice(_SUFFIXES)}"
    return f"-rw-r--r--  {rng.randint(1000, 98000):>6}  {label}/{rng.choice(_DIRS)}/{name}"


def _tests(rng: random.Random, label: str, day: int) -> str:
    area = rng.choice(_TEST_AREAS)
    return f"{label}/test_{area}.py::test_{rng.choice(_TEST_CASES)} PASSED"


def _search(rng: random.Random, label: str, day: int) -> str:
    return (
        f"- {label}: {rng.choice(_HEADLINES)} (ref {rng.getrandbits(24):06x})\n"
        f"  {rng.choice(_SNIPPETS)}"
    )


def _page(rng: random.Random, label: str, day: int) -> str:
    return rng.choice((*_PAGE, f"{label} | {rng.choice(_HEADLINES)}"))


def _table(rng: random.Random, label: str, day: int) -> str:
    return f"{label}-{rng.getrandbits(24):06x},{rng.choice(_STATES)},{_clock(rng, day)}"


LINE_GENERATORS: dict[str, Callable[[random.Random, str, int], str]] = {
    "log": _log,
    "files": _files,
    "tests": _tests,
    "search": _search,
    "page": _page,
    "table": _table,
}
GENERATORS = (*LINE_GENERATORS, CHAT)
MAX_CHAT_PAIRS = len(_SMALL_TALK)


def lines(generator: str, rng: random.Random, label: str, min_bytes: int) -> list[str]:
    """Lines from one generator, adding until they hold at least `min_bytes` bytes."""
    make = LINE_GENERATORS[generator]
    day = rng.randint(10, 27)
    out: list[str] = []
    size = 0
    while size < min_bytes:
        line = make(rng, label, day)
        out.append(line)
        size += len(line.encode("utf-8")) + 1
    # A log reads in time order; its lines start with the timestamp.
    return sorted(out) if generator == "log" else out


def chat(rng: random.Random, pairs: int) -> list[tuple[str, str]]:
    """`pairs` distinct small-talk exchanges as (user, assistant)."""
    return rng.sample(_SMALL_TALK, pairs)
