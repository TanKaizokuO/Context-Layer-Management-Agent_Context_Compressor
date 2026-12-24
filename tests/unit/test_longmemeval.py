import hashlib
import http.client
import io
import json
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from ctxlayer import cli
from ctxlayer.errors import DatasetError
from ctxlayer.eval import longmemeval

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "longmemeval_mini.json"
PAYLOAD = FIXTURE.read_bytes()
PAYLOAD_SHA256 = hashlib.sha256(PAYLOAD).hexdigest()
SUBSET = [
    "mini_ssu_1",
    "mini_ssu_2",
    "mini_ssu_4",
    "mini_ku_2",
    "mini_ku_3",
    "mini_ku_4",
    "mini_tr_4",
    "mini_tr_1",
    "mini_tr_2",
    "mini_ms_4",
    "mini_ms_2",
    "mini_ms_1",
]


def records() -> list[Mapping[str, Any]]:
    return longmemeval.load_records(FIXTURE)


def record(question_id: str) -> Mapping[str, Any]:
    return next(r for r in records() if r["question_id"] == question_id)


class Downloads:
    """A fake downloader that serves `payload`, then raises `error` if there is one."""

    def __init__(self, payload: bytes, error: BaseException | None = None) -> None:
        self.payload = payload
        self.error = error
        self.urls: list[str] = []

    def __call__(self, url: str) -> io.BytesIO:
        self.urls.append(url)
        error = self.error

        class Stream(io.BytesIO):
            def read(self, size: int | None = -1) -> bytes:
                chunk = super().read(7 if error else size)
                if error and self.tell() > 7:
                    raise error
                return chunk

        return Stream(self.payload)


def test_a_good_download_is_kept_and_not_repeated(tmp_path: Path) -> None:
    download = Downloads(PAYLOAD)
    path = longmemeval.fetch(tmp_path, download=download, sha256=PAYLOAD_SHA256)
    assert path.read_bytes() == PAYLOAD
    assert list(tmp_path.iterdir()) == [path]
    assert longmemeval.fetch(tmp_path, download=download, sha256=PAYLOAD_SHA256) == path
    assert download.urls == [longmemeval.URL]
    assert download.urls[0].startswith("https://")
    assert longmemeval.REVISION in download.urls[0]


def test_wrong_checksum_fails_and_leaves_no_file(tmp_path: Path) -> None:
    with pytest.raises(DatasetError, match="wrong checksum"):
        longmemeval.fetch(tmp_path, download=Downloads(PAYLOAD[:-1]), sha256=PAYLOAD_SHA256)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "error", [ConnectionResetError("reset"), http.client.IncompleteRead(b"part")]
)
def test_an_interrupted_download_leaves_no_file(tmp_path: Path, error: Exception) -> None:
    with pytest.raises(DatasetError, match="cannot download"):
        longmemeval.fetch(tmp_path, download=Downloads(PAYLOAD, error), sha256=PAYLOAD_SHA256)
    assert list(tmp_path.iterdir()) == []


def test_ctrl_c_during_a_download_leaves_no_file(tmp_path: Path) -> None:
    with pytest.raises(KeyboardInterrupt):
        download = Downloads(PAYLOAD, KeyboardInterrupt())
        longmemeval.fetch(tmp_path, download=download, sha256=PAYLOAD_SHA256)
    assert list(tmp_path.iterdir()) == []


def test_a_damaged_cached_file_is_downloaded_again(tmp_path: Path) -> None:
    (tmp_path / longmemeval.FILENAME).write_bytes(b"half a file")
    path = longmemeval.fetch(tmp_path, download=Downloads(PAYLOAD), sha256=PAYLOAD_SHA256)
    assert path.read_bytes() == PAYLOAD


def test_only_https_is_opened_or_followed() -> None:
    with pytest.raises(DatasetError, match="HTTPS"):
        longmemeval.open_url("http://example.invalid/data.json")
    with pytest.raises(DatasetError, match="HTTPS"):
        longmemeval._HttpsRedirects().redirect_request(
            urllib.request.Request("https://example.invalid/data.json"),
            io.BytesIO(),
            302,
            "Found",
            http.client.HTTPMessage(),
            "http://example.invalid/data.json",
        )


def test_subset_is_three_per_type_by_hash_without_abstentions() -> None:
    assert [r["question_id"] for r in longmemeval.select(records())] == SUBSET
    assert [r["question_id"] for r in longmemeval.select(records()[::-1])] == SUBSET


def test_too_few_questions_of_a_type_is_an_error() -> None:
    few = [r for r in records() if r["question_id"] not in ("mini_ms_1", "mini_ms_2")]
    with pytest.raises(DatasetError, match="multi-session"):
        longmemeval.select(few)


def test_ids_are_written_once_then_verified(tmp_path: Path) -> None:
    path = tmp_path / "ids.json"
    assert longmemeval.sync_ids(path, records()) is True
    written = path.read_bytes()
    assert json.loads(written)["ids"] == SUBSET
    assert longmemeval.sync_ids(path, records()) is False
    assert path.read_bytes() == written

    edited = json.loads(written)
    edited["ids"][0] = "mini_ssu_3"  # picked by hand
    path.write_text(json.dumps(edited), encoding="utf-8")
    with pytest.raises(DatasetError, match="does not match"):
        longmemeval.sync_ids(path, records())
    assert json.loads(path.read_text(encoding="utf-8")) == edited


def test_sessions_are_in_date_order_and_nothing_leaks_the_answer() -> None:
    question = longmemeval.convert(record("mini_ssu_1"))
    assert [(turn.role, turn.content) for turn in question.transcript.turns] == [
        ("system", "New session on 2023/12/30 (Sat) 23:00"),
        ("user", "I might get a bird."),
        ("assistant", "Think about noise."),
        ("system", "New session on 2024/03/09 (Sat) 08:05"),
        ("user", "My parrot is called Pippin."),
        ("assistant", "A lovely name."),
        ("system", "New session on 2024/03/09 (Sat) 18:30"),
        ("user", "Any tips for a quiet cage cover?"),
        ("assistant", "A dark cotton cloth works."),
    ]
    assert question.question == "(Asked on 2024/04/02 (Tue) 09:00) What is my parrot called?"
    everything = json.dumps(question.transcript.to_dict()) + question.question
    for leak in ("has_answer", "answer_session_ids", "answer_mini_ssu_1"):
        assert leak not in everything


def test_an_integer_answer_becomes_text() -> None:
    assert longmemeval.convert(record("mini_ssu_2")).gold == "43"


def test_fetch_command_writes_the_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(longmemeval, "open_url", Downloads(PAYLOAD))
    monkeypatch.setattr(longmemeval, "SHA256", PAYLOAD_SHA256)
    command = ["bench", "fetch", "--bench-dir", str(tmp_path / "bench")]
    command += ["--cache-dir", str(tmp_path / "cache")]
    assert cli.main(command) == 0
    ids = json.loads((tmp_path / "bench" / longmemeval.IDS_NAME).read_text(encoding="utf-8"))
    assert ids["ids"] == SUBSET
    assert cli.main(command) == 0
    assert "matches the selection rule" in capsys.readouterr().out
