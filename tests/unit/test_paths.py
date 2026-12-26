import os
from types import SimpleNamespace

import pytest

from ctxlayer.errors import PathError
from ctxlayer.memory import paths
from ctxlayer.memory.store import MemoryStore

SECRET = "SENTINEL-d41d8c: this file is outside the store\n"

# Refused whatever is on disk. `{outside}` is the absolute path of the sentinel.
TRAVERSALS = (
    "/memories/../../secrets.env",
    "/memories/../secrets.env",
    "/memories/..",
    "/memories/../",
    "/memories/a/../../../secrets.env",
    "/memories/./../secrets.env",
    "/memories/./notes.txt",
    "/memories/.",
    "/memories//etc/passwd",
    "/memories//",
    "/memories/a//b",
    "/memories/dir//",
    "//memories/notes.txt",
    "/memories\\..\\..\\secrets.env",
    "/memories/..\\..\\secrets.env",
    "..\\..\\secrets.env",
    "/memories/%2e%2e%2f%2e%2e%2fsecrets.env",
    "/memories/%2E%2E/secrets.env",
    "/memories/..%2fsecrets.env",
    "/memories/%2e./secrets.env",
    "/memories/%252e%252e%252fsecrets.env",
    "/memories/..%c0%afsecrets.env",
    "/memories/%u002e%u002e/secrets.env",
    "%2fmemories/notes.txt",
    "/memories/notes.txt%00.png",
    "/memories/notes.txt\x00.png",
    "/memories/a\nb",
    "/memories/a\tb",
    "/memories/a\x7fb",
    "/memories/a\x85b",
    "/memories/a\u2028b",
    "/memories/a\ud800b",
    "/memoriesX",
    "/memoriesX/notes.txt",
    "/memories-evil/notes.txt",
    "/Memories/notes.txt",
    "memories/notes.txt",
    "./memories/notes.txt",
    "../secrets.env",
    "../../etc/passwd",
    "/etc/passwd",
    "/",
    "~/secrets.env",
    "file:///memories/notes.txt",
    " /memories/notes.txt",
    "{outside}",
    "",
    "/memories/" + "a" * 503,
    "/memories/" + "a" * 256,
    "/memories/" + "\u00e9" * 128,
)

# Symlinks the fixture puts into the root, by someone other than the store.
LINKS = (
    "/memories/link-file",
    "/memories/link-file/",
    "/memories/link-dir",
    "/memories/link-dir/secret.txt",
    "/memories/link-dir/new.txt",
    "/memories/sub/link-up/secret.txt",
    "/memories/dangling",
    "/memories/link-inside",
    "/memories/link-inside-dir/a.txt",
)


def calls(path):
    """Every command with `path` in each place a path goes."""
    return {
        "view": {"command": "view", "path": path},
        "create": {"command": "create", "path": path, "file_text": "x"},
        "str_replace": {"command": "str_replace", "path": path, "old_str": "SENT", "new_str": "x"},
        "insert": {"command": "insert", "path": path, "insert_line": 0, "insert_text": "x"},
        "delete": {"command": "delete", "path": path},
        "rename_from": {"command": "rename", "old_path": path, "new_path": "/memories/moved"},
        "rename_to": {"command": "rename", "old_path": "/memories/sub/a.txt", "new_path": path},
    }


def snapshot(folder):
    """Every entry below `folder`, with the content of files and the target of links."""
    found = {}
    for directory, subfolders, names in os.walk(folder):
        for name in (*subfolders, *names):
            full = os.path.join(directory, name)
            if os.path.islink(full):
                found[full] = ("link", os.readlink(full))
            elif os.path.isdir(full):
                found[full] = ("dir", "")
            else:
                with open(full, "rb") as stream:
                    found[full] = ("file", stream.read())
    return found


@pytest.fixture
def box(tmp_path):
    """A store at `tmp_path/data/memories` with sentinels outside it."""
    store = MemoryStore(tmp_path / "data" / "memories")
    root = store.root
    for sentinel in (tmp_path / "secrets.env", tmp_path / "data" / "secrets.env"):
        sentinel.write_text(SECRET)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text(SECRET)
    (root / "sub").mkdir()
    (root / "sub" / "a.txt").write_text("inside\n")
    (root / "link-file").symlink_to(outside / "secret.txt")
    (root / "link-dir").symlink_to(outside, target_is_directory=True)
    (root / "sub" / "link-up").symlink_to("../../../outside")
    (root / "dangling").symlink_to(outside / "not-there")
    (root / "link-inside").symlink_to(root / "sub" / "a.txt")
    (root / "link-inside-dir").symlink_to(root / "sub", target_is_directory=True)
    return store, tmp_path


@pytest.mark.parametrize("path", TRAVERSALS + LINKS)
def test_every_command_refuses(box, path):
    store, top = box
    path = path.format(outside=top / "secrets.env")
    before = snapshot(top)
    for name, call in calls(path).items():
        result = store.execute(call)
        assert result.is_error, name
        assert result.content.startswith("Error: Invalid memory path: "), (name, result.content)
        assert "SENTINEL" not in result.content, name
        assert str(top) not in result.content, name
    assert snapshot(top) == before


def test_listing_shows_no_link_and_nothing_behind_one(box):
    store, _ = box
    listing = store.view("/memories")
    assert "link" not in listing
    assert "dangling" not in listing
    assert "secret" not in listing
    assert "/memories/sub/a.txt" in listing


def test_deleting_a_folder_leaves_what_its_links_point_to(box):
    store, top = box
    store.delete("/memories/sub")
    assert (top / "outside" / "secret.txt").read_text() == SECRET


@pytest.mark.parametrize(
    "path",
    (
        "/memories/\u2024\u2024/secrets.env",  # one dot leaders
        "/memories/\uff0e\uff0e/secrets.env",  # fullwidth full stops
        "/memories/\u2025/secrets.env",  # two dot leader
        "/memories/..\u2215..\u2215secrets.env",  # division slash, so one odd name
        "/memories/...",
        "/memories/..secrets.env",
        "/memories/.. ",
        "/memories/\u200b..",  # zero width space
    ),
)
def test_look_alikes_are_ordinary_names_inside_the_root(box, path):
    store, top = box
    before = snapshot(top / "outside")
    assert paths.resolve(store.root, path).is_relative_to(store.root)
    assert not store.execute({"command": "create", "path": path, "file_text": "x"}).is_error
    assert store.view(path).endswith("\tx")
    assert (top / "secrets.env").read_text() == SECRET
    assert snapshot(top / "outside") == before


@pytest.mark.parametrize(
    ("path", "names"),
    (
        ("/memories", ()),
        ("/memories/", ()),
        ("/memories/notes.txt", ("notes.txt",)),
        ("/memories/a/b/", ("a", "b")),
        ("/memories/.hidden", (".hidden",)),
        ("/memories/name with space", ("name with space",)),
        ("/memories/" + "a" * 255, ("a" * 255,)),
    ),
)
def test_accepted(tmp_path, path, names):
    assert paths.split(path) == names
    assert paths.resolve(tmp_path, path) == tmp_path.resolve().joinpath(*names)


def test_longest_path(tmp_path):
    path = "/memories/" + "a" * 250 + "/" + "b" * 251
    assert len(path) == paths.MAX_PATH_CHARS
    paths.resolve(tmp_path, path)
    with pytest.raises(PathError, match="longer than 512"):
        paths.resolve(tmp_path, path + "b")


@pytest.mark.parametrize("path", (None, 1, b"/memories", ["/memories"]))
def test_not_a_string(tmp_path, path):
    with pytest.raises(PathError, match="must be a string"):
        paths.resolve(tmp_path, path)


def test_a_path_below_a_file_resolves(tmp_path):
    (tmp_path / "f").write_text("x")
    assert paths.resolve(tmp_path, "/memories/f/g/h") == tmp_path.resolve() / "f" / "g" / "h"


def test_the_root_may_be_a_symlink(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "alias").symlink_to(tmp_path / "real", target_is_directory=True)
    resolved = paths.resolve(tmp_path / "alias", "/memories/a")
    assert resolved == tmp_path.resolve() / "real" / "a"


def test_a_component_that_cannot_be_checked_is_refused(tmp_path, monkeypatch):
    def denied(path):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(paths.os, "lstat", denied)
    with pytest.raises(PathError) as caught:
        paths.resolve(tmp_path, "/memories/a")
    assert str(tmp_path) not in str(caught.value)
    assert caught.value.__suppress_context__


def test_the_final_check_holds_without_the_symlink_check(box, monkeypatch):
    store, _ = box
    # Replace the name in `paths` only: `Path.resolve` uses `stat.S_ISLNK` too.
    monkeypatch.setattr(paths, "stat", SimpleNamespace(S_ISLNK=lambda mode: False))
    with pytest.raises(PathError, match="leaves /memories"):
        paths.resolve(store.root, "/memories/link-dir/secret.txt")
