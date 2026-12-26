import pytest

from ctxlayer.memory.scrub import REDACTED, scrub
from ctxlayer.memory.store import MemoryStore

# Built from pieces, so that a secret scanner does not take this file for a leak.
BODY = "Ab1" * 14
TOKENS = (
    "sk-" + "ant-api03-" + BODY,
    "sk-" + BODY,
    "ghp_" + BODY,
    "gho_" + BODY,
    "github_" + "pat_" + BODY,
    "glpat-" + BODY,
    "xoxb-" + BODY,
    "AKIA" + "ABCDEFGH23456789",
    "ASIA" + "ABCDEFGH23456789",
    "AIza" + BODY,
    "hf_" + BODY,
    "npm_" + BODY,
    "eyJ" + BODY + "." + BODY + "." + BODY,
)


@pytest.mark.parametrize("token", TOKENS)
def test_tokens(token):
    assert scrub(f"the key is {token}.") == f"the key is {REDACTED}."


def test_private_key_block():
    mark = "PRIVATE " + "KEY-----"
    for kind in ("", "RSA ", "OPENSSH ", "EC "):
        block = f"-----BEGIN {kind}{mark}\nabc\ndef\n-----END {kind}{mark}"
        assert scrub(f"before\n{block}\nafter\n") == f"before\n{REDACTED}\nafter\n"
    armoured = "-----BEGIN PGP PRIVATE KEY " + "BLOCK-----\nx\n-----END PGP PRIVATE KEY BLOCK-----"
    assert scrub(armoured) == REDACTED


def test_private_key_with_no_end_is_cut_to_the_end():
    assert scrub("a\n-----BEGIN PRIVATE " + "KEY-----\nabc\ndef\n") == f"a\n{REDACTED}"


@pytest.mark.parametrize(
    ("text", "expected"),
    (
        ("password=hunter2", f"password={REDACTED}"),
        ("PASSWORD = hunter2 # prod", f"PASSWORD = {REDACTED} # prod"),
        ("DB_PASSWORD=p,a;s", f"DB_PASSWORD={REDACTED}"),
        ('password="two words"', f"password={REDACTED}"),
        ('password="no closing quote', f"password={REDACTED} closing quote"),
        ('{"password": "x", "user": "y"}', f'{{"password": {REDACTED}, "user": "y"}}'),
        ("passwd: abc123", f"passwd: {REDACTED}"),
        ("API_KEY='abc'", f"API_KEY={REDACTED}"),
        ("client_secret=abc", f"client_secret={REDACTED}"),
        ("aws_secret_access_key = abc", f"aws_secret_access_key = {REDACTED}"),
        ("auth_token=abc", f"auth_token={REDACTED}"),
    ),
)
def test_pairs(text, expected):
    assert scrub(text) == expected
    assert scrub(expected) == expected


@pytest.mark.parametrize(
    "text",
    (
        "The password reset flow changed on Monday.",
        "max_tokens=4000 and input tokens: 12",
        "a task-scheduler-for-the-nightly-report job",
        "commit 30a2eb5f182c31aec84a2903b6b4847 is the head",
        "-----BEGIN CERTIFICATE-----\nabc\n-----END CERTIFICATE-----",
        "",
    ),
)
def test_ordinary_text_is_kept(text):
    assert scrub(text) == text


def test_every_write_is_scrubbed(tmp_path):
    store = MemoryStore(tmp_path / "memories")
    file = store.root / "a.txt"
    store.create("/memories/a.txt", "password=one\nnote\n")
    assert file.read_text() == f"password={REDACTED}\nnote\n"
    shown = store.str_replace("/memories/a.txt", "note", "password=two")
    assert "two" not in shown
    store.insert("/memories/a.txt", 0, "password=three\n")
    assert file.read_text() == f"password={REDACTED}\n" * 3


def test_a_secret_put_together_by_two_edits_is_scrubbed(tmp_path):
    store = MemoryStore(tmp_path / "memories")
    token = "ghp_" + BODY
    store.create("/memories/a.txt", "key: ghp_ REST\n")
    store.str_replace("/memories/a.txt", " REST", BODY)
    assert token not in (store.root / "a.txt").read_text()
