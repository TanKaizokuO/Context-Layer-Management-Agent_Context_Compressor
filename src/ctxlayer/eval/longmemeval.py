"""The LongMemEval subset: download at a pinned revision, select, convert.

The dataset (MIT, https://github.com/xiaowu0162/LongMemEval) is downloaded into a git-ignored
cache and never committed. It is checked against a pinned SHA-256 before it gets its name.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import tempfile
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from ctxlayer.errors import DatasetError
from ctxlayer.types import Transcript, Turn, default_turn_id

REVISION = "98d7416c24c778c2fee6e6f3006e7a073259d48f"
FILENAME = "longmemeval_oracle.json"
URL = (
    f"https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/{REVISION}/{FILENAME}"
)
SHA256 = "821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c"
SPLIT = "longmemeval"  # its name in `bench run`
CACHE_DIR = Path(".cache/longmemeval")
IDS_NAME = "longmemeval_ids.json"
TYPES = ("single-session-user", "knowledge-update", "temporal-reasoning", "multi-session")
PER_TYPE = 3
_CHUNK = 1 << 20
_TIMEOUT_S = 60
# "2023/05/20 (Sat) 02:21"
_DATE = re.compile(r"(\d{4}/\d{2}/\d{2}) \(\w+\) (\d{2}:\d{2})")

Downloader = Callable[[str], AbstractContextManager[IO[bytes]]]


@dataclass(frozen=True)
class Question:
    id: str
    type: str
    question: str
    """Starts with the date it was asked on."""
    gold: str
    transcript: Transcript


# Downloading


def _require_https(url: str) -> None:
    if urllib.parse.urlsplit(url).scheme != "https":
        raise DatasetError("refusing to download over anything but HTTPS")


class _HttpsRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        _require_https(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(url: str) -> AbstractContextManager[IO[bytes]]:
    """Open `url` for reading. HTTPS only, redirects included."""
    _require_https(url)
    opener = urllib.request.build_opener(_HttpsRedirects)
    response: http.client.HTTPResponse = opener.open(url, timeout=_TIMEOUT_S)
    return response


def _file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(
    cache_dir: Path, *, download: Downloader | None = None, sha256: str | None = None
) -> Path:
    """The verified dataset file, downloaded unless the cache already holds it.

    The download is hashed as it is read into a temporary file, which gets the dataset's name only
    if the hash matches. Any failure leaves no file behind.
    """
    expected = sha256 or SHA256
    target = cache_dir / FILENAME
    if target.exists():
        if _file_sha256(target) == expected:
            return target
        target.unlink()
    cache_dir.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=cache_dir, suffix=".part")
    temporary = Path(name)
    digest = hashlib.sha256()
    try:
        with os.fdopen(handle, "wb") as out, (download or open_url)(URL) as stream:
            while chunk := stream.read(_CHUNK):
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != expected:
            # A connection that closes early ends up here too.
            raise DatasetError(
                f"wrong checksum for {FILENAME}: expected {expected}, got {digest.hexdigest()}"
            )
        temporary.replace(target)
    except (OSError, http.client.HTTPException) as error:
        raise DatasetError(f"cannot download {FILENAME}: {error}") from error
    finally:
        temporary.unlink(missing_ok=True)
    return target


# Selecting


def load_records(path: Path) -> list[Mapping[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DatasetError(f"cannot read {path}: {error}") from error
    if not isinstance(data, list) or not all(isinstance(record, dict) for record in data):
        raise DatasetError(f"{path} is not a list of questions")
    return data


def _id_hash(question_id: str) -> str:
    return hashlib.sha256(question_id.encode("utf-8")).hexdigest()


def select(records: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The subset: per type, the first `PER_TYPE` ids by SHA-256, leaving out `_abs` ones."""
    by_type: dict[str, list[Mapping[str, Any]]] = {name: [] for name in TYPES}
    try:
        for record in records:
            kind = record["question_type"]
            if kind in by_type and not record["question_id"].endswith("_abs"):
                by_type[kind].append(record)
        chosen: list[Mapping[str, Any]] = []
        for kind, found in by_type.items():
            if len(found) < PER_TYPE:
                raise DatasetError(f"need {PER_TYPE} {kind} questions, found {len(found)}")
            found.sort(key=lambda record: _id_hash(record["question_id"]))
            chosen += found[:PER_TYPE]
    except (KeyError, TypeError, AttributeError) as error:
        raise DatasetError(f"a question lacks an id or a type: {error!r}") from error
    return chosen


def sync_ids(path: Path, records: Sequence[Mapping[str, Any]]) -> bool:
    """Write the subset's ids if `path` is absent, else check them. True if it was written."""
    wanted = {
        "revision": REVISION,
        "sha256": SHA256,
        "ids": [record["question_id"] for record in select(records)],
    }
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(wanted, indent=2) + "\n", encoding="utf-8")
        return True
    try:
        committed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DatasetError(f"cannot read {path}: {error}") from error
    if committed != wanted:
        raise DatasetError(f"{path} does not match the selection rule")
    return False


# Converting


def _session_order(date: str) -> tuple[str, str]:
    match = _DATE.fullmatch(date)
    if match is None:
        raise DatasetError(f"unreadable session date: {date!r}")
    return match[1], match[2]


def convert(record: Mapping[str, Any]) -> Question:
    """One dataset record as a question and its transcript.

    Only `role` and `content` are taken from the sessions: `has_answer`, `answer_session_ids` and
    the session ids would give the answer away.
    """
    try:
        question_id = record["question_id"]
        gold = record["answer"]
        if not isinstance(gold, str | int | float):
            raise DatasetError(f"{question_id}: the answer is neither text nor a number")
        sessions = sorted(
            zip(record["haystack_dates"], record["haystack_sessions"], strict=True),
            key=lambda session: _session_order(session[0]),
        )
        turns: list[Turn] = []

        def add(role: str, content: str) -> None:
            turns.append(Turn(default_turn_id(len(turns) + 1), role, content))

        for date, messages in sessions:
            add("system", f"New session on {date}")
            for message in messages:
                if message["role"] not in ("user", "assistant"):
                    raise DatasetError(f"{question_id}: unknown role {message['role']!r}")
                add(message["role"], message["content"])
        return Question(
            id=question_id,
            type=record["question_type"],
            question=f"(Asked on {record['question_date']}) {record['question']}",
            gold=str(gold),
            transcript=Transcript(question_id, tuple(turns)),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise DatasetError(f"malformed question: {error!r}") from error


def load_subset(cache_dir: Path, bench_dir: Path) -> tuple[Question, ...]:
    """The committed subset, from the verified download. Never downloads or writes anything."""
    path = cache_dir / FILENAME
    ids_path = bench_dir / IDS_NAME
    if not path.exists() or _file_sha256(path) != SHA256:
        raise DatasetError(f"{path} is missing or damaged; run `ctxlayer bench fetch`")
    if not ids_path.exists():
        raise DatasetError(f"{ids_path} is missing; run `ctxlayer bench fetch`")
    records = load_records(path)
    sync_ids(ids_path, records)
    return tuple(convert(record) for record in select(records))
