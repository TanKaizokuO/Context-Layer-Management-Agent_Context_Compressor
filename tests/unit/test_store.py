import os
import stat
import subprocess
import sys

import pytest

from ctxlayer.errors import CtxError, PathError
from ctxlayer.memory import store as store_module
from ctxlayer.memory.store import MemoryStore, MemoryToolError

FILE = "/memories/notes.txt"
HEADER = (
    "Here're the files and directories up to 2 levels deep in /memories, "
    "excluding hidden items and node_modules:"
)


@pytest.fixture
def store(tmp_path):
    return MemoryStore(tmp_path / "memories")


def error(store, command, **arguments):
    result = store.execute({"command": command, **arguments})
    assert result.is_error, result.content
    return result.content


def ok(store, command, **arguments):
    result = store.execute({"command": command, **arguments})
    assert not result.is_error, result.content
    return result.content


def size_of(folder):
    """The listing's size column for a directory, which the filesystem decides."""
    return store_module._size(folder.stat().st_size)


# view


def test_view_of_an_empty_store(store):
    assert ok(store, "view", path="/memories") == f"{HEADER}\n{size_of(store.root)}\t/memories"


def test_listing_two_levels_without_hidden_items(store):
    store.create("/memories/b.txt", "x" * 1536)
    store.create("/memories/a/inner.txt", "hi")
    store.create("/memories/a/deep/too-deep.txt", "no")
    store.create("/memories/.hidden", "no")
    store.create("/memories/node_modules/x.js", "no")
    store.create("/memories/a/.env", "no")
    (store.root / "forged\n1.0K\tline").write_text("no")
    os.mkfifo(store.root / "pipe")
    assert ok(store, "view", path="/memories/").split("\n") == [
        HEADER.replace("/memories,", "/memories/,"),
        f"{size_of(store.root)}\t/memories",
        f"{size_of(store.root / 'a')}\t/memories/a",
        f"{size_of(store.root / 'a' / 'deep')}\t/memories/a/deep",
        "2B\t/memories/a/inner.txt",
        "1.5K\t/memories/b.txt",
    ]


def test_listing_of_a_subfolder(store):
    store.create("/memories/a/inner.txt", "hi")
    assert ok(store, "view", path="/memories/a").endswith(
        "\t/memories/a\n2B\t/memories/a/inner.txt"
    )


@pytest.mark.parametrize(
    ("size", "shown"),
    ((0, "0B"), (1023, "1023B"), (4096, "4.0K"), (5632, "5.5K"), (1_258_291, "1.2M")),
)
def test_sizes(size, shown):
    assert store_module._size(size) == shown


def test_view_file(store):
    store.create(FILE, "Hello World\nThis is line two\n")
    assert ok(store, "view", path=FILE) == (
        f"Here's the content of {FILE} with line numbers:\n"
        "     1\tHello World\n     2\tThis is line two"
    )


def test_view_empty_file(store):
    store.create(FILE, "")
    assert ok(store, "view", path=FILE) == f"Here's the content of {FILE} with line numbers:"


@pytest.mark.parametrize(
    ("view_range", "lines"),
    (([2, 3], [2, 3]), ([3, -1], [3, 4, 5]), ([4, 99], [4, 5]), ([1, 1], [1])),
)
def test_view_range(store, view_range, lines):
    store.create(FILE, "".join(f"line{n}\n" for n in range(1, 6)))
    shown = ok(store, "view", path=FILE, view_range=view_range).split("\n")[1:]
    assert shown == [f"     {n}\tline{n}" for n in lines]


@pytest.mark.parametrize(
    "view_range", ([0, 1], [6, -1], [3, 2], [1], [1, 2, 3], "1,2", [1.0, 2], [True, 2], [1, -2])
)
def test_bad_view_range(store, view_range):
    store.create(FILE, "a\nb\nc\nd\ne\n")
    assert error(store, "view", path=FILE, view_range=view_range).startswith(
        f"Error: Invalid `view_range` parameter: {view_range}."
    )


def test_view_truncates_and_says_so(store):
    store.create(FILE, "".join(f"{n:09d}\n" for n in range(2000)))
    shown = ok(store, "view", path=FILE)
    body, notice = shown.rsplit("\n", 1)
    assert len(body) == 16_000
    assert notice == "[Truncated at 16,000 characters. Use view_range to read further lines.]"
    assert ok(store, "view", path=FILE, view_range=[1500, 1500]).endswith("  1500\t000001499")


def test_view_listing_truncates_too(store, monkeypatch):
    monkeypatch.setattr(store_module, "MAX_VIEW_CHARS", 50)
    assert "[Truncated at" in ok(store, "view", path="/memories")


def test_view_line_limit(store, monkeypatch):
    monkeypatch.setattr(store_module, "MAX_VIEW_LINES", 2)
    store.create(FILE, "a\nb\nc\n")
    assert error(store, "view", path=FILE) == (
        f"File {FILE} exceeds maximum line limit of 999,999 lines."
    )


@pytest.mark.parametrize("path", (FILE, "/memories/no/such", "/memories/pipe"))
def test_view_missing(store, path):
    os.mkfifo(store.root / "pipe")
    assert error(store, "view", path=path) == (
        f"The path {path} does not exist. Please provide a valid path."
    )


def test_view_of_a_file_that_is_not_text(store):
    (store.root / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\xff")
    path = "/memories/image.png"
    assert error(store, "view", path=path) == f"Error: File {path} is not UTF-8 text"


# create


def test_create(store):
    assert ok(store, "create", path=FILE, file_text="a\r\nb") == (
        f"File created successfully at: {FILE}"
    )
    assert (store.root / "notes.txt").read_bytes() == b"a\r\nb"


@pytest.mark.parametrize("path", (FILE, "/memories", "/memories/a"))
def test_create_does_not_overwrite(store, path):
    store.create(FILE, "first")
    store.create("/memories/a/b", "first")
    assert error(store, "create", path=path, file_text="second") == (
        f"Error: File {path} already exists"
    )
    assert (store.root / "notes.txt").read_text() == "first"


def test_create_below_a_file(store):
    store.create(FILE, "a")
    path = f"{FILE}/x"
    assert error(store, "create", path=path, file_text="b") == (
        f"Error: Cannot create {path}: a parent is not a directory"
    )


def test_modes(store):
    previous = os.umask(0o277)
    try:
        store.create("/memories/a/b/c.txt", "x")
    finally:
        os.umask(previous)
    for folder in (store.root, store.root / "a", store.root / "a" / "b"):
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE((store.root / "a" / "b" / "c.txt").stat().st_mode) == 0o600
    store.str_replace("/memories/a/b/c.txt", "x", "y")
    assert stat.S_IMODE((store.root / "a" / "b" / "c.txt").stat().st_mode) == 0o600


def test_an_existing_root_is_made_private(tmp_path):
    root = tmp_path / "memories"
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    MemoryStore(str(root))
    assert stat.S_IMODE(root.stat().st_mode) == 0o700


# str_replace


def test_str_replace(store):
    store.create(FILE, "".join(f"line{n}\n" for n in range(1, 13)))
    assert ok(store, "str_replace", path=FILE, old_str="line7", new_str="seven\nmore") == (
        "The memory file has been edited.\n"
        + "\n".join(
            f"{number:6d}\t{text}"
            for number, text in enumerate(
                ["line3", "line4", "line5", "line6", "seven", "more"]
                + ["line8", "line9", "line10", "line11"],
                start=3,
            )
            if number <= 12
        )
    )
    assert (store.root / "notes.txt").read_text().split("\n")[6:8] == ["seven", "more"]


def test_str_replace_without_new_str_deletes(store):
    store.create(FILE, "keep drop keep")
    ok(store, "str_replace", path=FILE, old_str=" drop")
    assert (store.root / "notes.txt").read_text() == "keep keep"


def test_str_replace_not_found(store):
    store.create(FILE, "abc")
    assert error(store, "str_replace", path=FILE, old_str="xyz", new_str="1") == (
        f"No replacement was performed, old_str `xyz` did not appear verbatim in {FILE}."
    )


@pytest.mark.parametrize(
    ("text", "old", "lines"),
    (("ab\nx\nab\nab ab\n", "ab", "1, 3, 4"), ("aaa", "aa", "1")),
)
def test_str_replace_multiple(store, text, old, lines):
    store.create(FILE, text)
    assert error(store, "str_replace", path=FILE, old_str=old, new_str="1") == (
        f"No replacement was performed. Multiple occurrences of old_str `{old}` in lines: "
        f"{lines}. Please ensure it is unique"
    )
    assert (store.root / "notes.txt").read_text() == text


@pytest.mark.parametrize("path", (FILE, "/memories", "/memories/a"))
def test_str_replace_missing_or_directory(store, path):
    (store.root / "a").mkdir()
    assert error(store, "str_replace", path=path, old_str="a", new_str="b") == (
        f"Error: The path {path} does not exist. Please provide a valid path."
    )


def test_str_replace_stops_at_the_occurrence_limit(store):
    # Without the limit, one call on a file like this held the lock for seconds.
    store.create("/memories/a.txt", "a\n" * (store_module.MAX_OCCURRENCES + 50))
    with pytest.raises(MemoryToolError) as raised:
        store.str_replace("/memories/a.txt", "a", "b")
    lines = ", ".join(str(n) for n in range(1, store_module.MAX_OCCURRENCES + 1))
    assert f"in lines: {lines} and possibly more. Please" in str(raised.value)
    assert store.view("/memories/a.txt").count("a\n") >= store_module.MAX_OCCURRENCES


def test_str_replace_empty_old_str(store):
    store.create(FILE, "a")
    assert error(store, "str_replace", path=FILE, old_str="") == (
        "Error: `old_str` must not be empty"
    )


# insert


@pytest.mark.parametrize(
    ("before", "line", "text", "after"),
    (
        ("a\nb\n", 0, "x\n", "x\na\nb\n"),
        ("a\nb\n", 1, "x", "a\nx\nb\n"),
        ("a\nb\n", 2, "x\n", "a\nb\nx\n"),
        ("a\nb", 2, "x", "a\nb\nx"),
        ("a\nb", 1, "x", "a\nx\nb"),
        ("", 0, "x", "x"),
        ("a\nb", 1, "", "a\nb"),
    ),
)
def test_insert(store, before, line, text, after):
    store.create(FILE, before)
    assert ok(store, "insert", path=FILE, insert_line=line, insert_text=text) == (
        f"The file {FILE} has been edited."
    )
    assert (store.root / "notes.txt").read_text() == after


@pytest.mark.parametrize("line", (-1, 3, "1", 1.0, True, None))
def test_insert_bad_line(store, line):
    store.create(FILE, "a\nb\n")
    assert error(store, "insert", path=FILE, insert_line=line, insert_text="x") == (
        f"Error: Invalid `insert_line` parameter: {line}. It should be within the range of lines "
        "of the file: [0, 2]"
    )


@pytest.mark.parametrize("path", (FILE, "/memories"))
def test_insert_missing_or_directory(store, path):
    assert error(store, "insert", path=path, insert_line=0, insert_text="x") == (
        f"Error: The path {path} does not exist"
    )


# delete


def test_delete_file_and_folder(store):
    store.create(FILE, "a")
    store.create("/memories/a/b/c", "a")
    assert ok(store, "delete", path=FILE) == f"Successfully deleted {FILE}"
    assert ok(store, "delete", path="/memories/a") == "Successfully deleted /memories/a"
    assert list(store.root.iterdir()) == []


def test_delete_missing(store):
    assert error(store, "delete", path=FILE) == f"Error: The path {FILE} does not exist"


@pytest.mark.parametrize("path", ("/memories", "/memories/"))
def test_the_root_cannot_be_deleted_or_renamed(store, path):
    store.create(FILE, "a")
    assert error(store, "delete", path=path) == (
        "Error: The /memories directory itself cannot be deleted"
    )
    assert error(store, "rename", old_path=path, new_path="/memories/x") == (
        "Error: The /memories directory itself cannot be renamed"
    )
    assert (store.root / "notes.txt").read_text() == "a"


# rename


def test_rename_file_and_folder(store):
    store.create(FILE, "a")
    new = "/memories/x/y.txt"
    assert ok(store, "rename", old_path=FILE, new_path=new) == (
        f"Successfully renamed {FILE} to {new}"
    )
    ok(store, "rename", old_path="/memories/x", new_path="/memories/z")
    assert (store.root / "z" / "y.txt").read_text() == "a"
    assert not (store.root / "x").exists()


def test_rename_errors(store):
    store.create(FILE, "a")
    store.create("/memories/other", "b")
    assert error(store, "rename", old_path="/memories/no", new_path="/memories/x") == (
        "Error: The path /memories/no does not exist"
    )
    for taken in ("/memories/other", "/memories", FILE):
        assert error(store, "rename", old_path=FILE, new_path=taken) == (
            f"Error: The destination {taken} already exists"
        )
    assert error(store, "rename", old_path=FILE, new_path="/memories/other/x") == (
        "Error: Cannot create /memories/other/x: a parent is not a directory"
    )
    assert (store.root / "notes.txt").read_text() == "a"
    assert (store.root / "other").read_text() == "b"


def test_rename_into_itself(store):
    store.create("/memories/a/b", "x")
    assert error(store, "rename", old_path="/memories/a", new_path="/memories/a/c/d") == (
        "Error: Cannot move /memories/a into itself"
    )
    assert not (store.root / "a" / "c").exists()


def test_rename_cannot_make_a_path_too_long(store):
    store.create("/memories/a/" + "f" * 250, "x")
    long = "/memories/" + "d" * 252
    assert error(store, "rename", old_path="/memories/a", new_path=long) == (
        "Error: The rename would make a path longer than 512 characters"
    )
    just = "/memories/" + "d" * 251
    ok(store, "rename", old_path="/memories/a", new_path=just)
    assert len(f"{just}/{'f' * 250}") == 512
    ok(store, "view", path=f"{just}/{'f' * 250}")


# limits


def test_file_size_limit(store):
    ok(store, "create", path=FILE, file_text="a" * (256 * 1024))
    assert error(store, "insert", path=FILE, insert_line=0, insert_text="b") == (
        f"Error: File {FILE} would be larger than 262,144 bytes"
    )
    assert error(store, "create", path="/memories/b", file_text="\u00e9" * (128 * 1024 + 1)) == (
        "Error: File /memories/b would be larger than 262,144 bytes"
    )
    assert (store.root / "notes.txt").stat().st_size == 256 * 1024
    assert not (store.root / "b").exists()


def test_file_count_limit(store):
    for number in range(200):
        (store.root / f".{number}").write_text("x")  # hidden files count too
    assert error(store, "create", path=FILE, file_text="x") == (
        "Error: Memory is limited to 200 files"
    )
    ok(store, "str_replace", path="/memories/.0", old_str="x", new_str="y")


def test_total_size_limit(store):
    for number in range(20):
        store.create(f"/memories/{number}", "a" * (256 * 1024))
    assert error(store, "create", path=FILE, file_text="a") == (
        "Error: Memory is limited to 5,242,880 bytes in total"
    )
    # A rewrite counts the new size in place of the old one.
    ok(store, "str_replace", path="/memories/0", old_str="a" * (256 * 1024), new_str="b")
    ok(store, "create", path=FILE, file_text="a")


def test_directory_limit(store):
    ok(store, "create", path="/memories/" + "d/" * 200 + "f", file_text="x")
    for command, arguments in (
        ("create", {"path": "/memories/e/f", "file_text": "x"}),
        ("rename", {"old_path": "/memories/d/" + "d/" * 199 + "f", "new_path": "/memories/e/f"}),
    ):
        assert error(store, command, **arguments) == ("Error: Memory is limited to 200 directories")
    ok(store, "create", path=FILE, file_text="x")


# tool input and errors


@pytest.mark.parametrize(
    ("tool_input", "content"),
    (
        (None, "Error: The tool input must be an object"),
        (
            {},
            "Error: Unknown command. Use one of: view, create, str_replace, insert, delete, rename",
        ),
        (
            {"command": "execute"},
            "Error: Unknown command. Use one of: view, create, str_replace, insert, delete, rename",
        ),
        (
            {"command": ["view"]},
            "Error: Unknown command. Use one of: view, create, str_replace, insert, delete, rename",
        ),
        ({"command": "view"}, "Error: Missing parameter `path` for view"),
        ({"command": "create", "path": FILE}, "Error: Missing parameter `file_text` for create"),
    ),
)
def test_bad_input(store, tool_input, content):
    result = store.execute(tool_input)
    assert (result.content, result.is_error) == (content, True)


def test_extra_keys_are_ignored(store):
    assert not store.execute({"command": "view", "path": "/memories", "x": 1}).is_error


def test_text_must_be_text(store):
    assert error(store, "create", path=FILE, file_text=None) == (
        "Error: `file_text` must be a string"
    )
    assert error(store, "create", path=FILE, file_text="a\ud800") == (
        "Error: `file_text` is not valid Unicode text"
    )
    assert list(store.root.iterdir()) == []


def test_methods_raise(store):
    with pytest.raises(MemoryToolError):
        store.view(FILE)
    with pytest.raises(PathError):
        store.view("/etc")
    assert issubclass(MemoryToolError, CtxError)


def test_a_failed_write_changes_nothing_and_hides_the_real_path(store, monkeypatch):
    store.create(FILE, "old")

    def full(source, target):
        raise OSError(28, "No space left on device", str(target))

    monkeypatch.setattr(store_module.os, "replace", full)
    assert error(store, "str_replace", path=FILE, old_str="old", new_str="new") == (
        "Error: Could not str_replace: No space left on device"
    )
    assert [entry.name for entry in store.root.iterdir()] == ["notes.txt"]
    assert (store.root / "notes.txt").read_text() == "old"


def test_an_os_error_without_a_reason(store, monkeypatch):
    def broken(*arguments):
        raise OSError(str(store.root))

    monkeypatch.setattr(store_module.os, "open", broken)
    assert error(store, "delete", path=FILE) == "Error: Could not delete: input/output error"


# two processes

_WRITER = """
import sys
from ctxlayer.memory.store import MemoryStore

root, name, count = sys.argv[1], sys.argv[2], int(sys.argv[3])
store = MemoryStore(root)
print("ready", flush=True)
sys.stdin.readline()
for number in range(count):
    store.insert("/memories/shared.txt", 0, f"{name}-{number}\\n")
"""


def test_two_processes_writing_at_once(store):
    count = 150
    store.create("/memories/shared.txt", "")
    writers = [
        subprocess.Popen(
            [sys.executable, "-c", _WRITER, str(store.root), name, str(count)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        for name in ("a", "b")
    ]
    for writer in writers:
        assert writer.stdout.readline() == "ready\n"
    for writer in writers:
        writer.stdin.write("go\n")
        writer.stdin.flush()
    for writer in writers:
        writer.communicate(timeout=60)
        assert writer.returncode == 0
    lines = (store.root / "shared.txt").read_text().split("\n")[:-1]
    assert sorted(lines) == sorted(f"{name}-{n}" for name in "ab" for n in range(count))
    assert [entry.name for entry in store.root.iterdir()] == ["shared.txt"]
