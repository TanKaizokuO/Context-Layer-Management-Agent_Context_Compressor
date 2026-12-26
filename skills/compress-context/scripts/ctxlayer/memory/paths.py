"""Map a `/memories` path from the model to a real path, or refuse it.

The input is hostile: a model writes it. A refused path is never decoded or repaired (D-11).
No message holds the real root, the real path or the input.

Out of scope: a local process that swaps directories while a call is running.
"""

from __future__ import annotations

import os
import stat
import unicodedata
from pathlib import Path

from ctxlayer.errors import PathError

VIRTUAL_ROOT = "/memories"
MAX_PATH_CHARS = 512
MAX_NAME_BYTES = 255  # the usual limit of a filesystem

# Control characters, lone surrogates, and the two Unicode line and paragraph separators.
_REFUSED_CATEGORIES = frozenset({"Cc", "Cs", "Zl", "Zp"})


def _refuse(reason: str) -> PathError:
    return PathError(f"Error: Invalid memory path: {reason}")


def split(path: object) -> tuple[str, ...]:
    """The names below `/memories` in `path`; empty for the root. Looks at the text only."""
    if not isinstance(path, str):
        raise _refuse("it must be a string")
    if not path:
        raise _refuse("it is empty")
    if len(path) > MAX_PATH_CHARS:
        raise _refuse(f"it is longer than {MAX_PATH_CHARS} characters")
    if any(unicodedata.category(char) in _REFUSED_CATEGORIES for char in path):
        raise _refuse("it holds a control character")
    if "\\" in path:
        raise _refuse("it holds a backslash")
    if "%" in path:
        raise _refuse("it holds a percent sign; encoded paths are not decoded")
    parts = path.split("/")
    if parts[:2] != ["", VIRTUAL_ROOT[1:]]:
        raise _refuse(f"it must be {VIRTUAL_ROOT} or start with {VIRTUAL_ROOT}/")
    names = parts[2:]
    if names and names[-1] == "":
        names.pop()  # one trailing slash
    for name in names:
        if name in ("", ".", ".."):
            raise _refuse("it has an empty, '.' or '..' component")
        if len(name.encode("utf-8")) > MAX_NAME_BYTES:
            raise _refuse(f"a name in it is longer than {MAX_NAME_BYTES} bytes")
    return tuple(names)


def resolve(root: Path, path: object) -> Path:
    """The real path for `path` below `root`. It need not exist.

    `root` itself may be reached through a symlink: the owner chose it. Nothing below it may.
    """
    names = split(path)
    base = root.resolve()
    target = base
    for name in names:
        target = target / name
        try:
            mode = os.lstat(target).st_mode
        except (FileNotFoundError, NotADirectoryError):
            continue  # not there, so not a symlink
        except OSError:
            raise _refuse("it cannot be checked") from None
        if stat.S_ISLNK(mode):
            raise _refuse("it goes through a symbolic link")
    # The checks above should make this impossible. It holds if one of them is wrong.
    if not target.resolve().is_relative_to(base):
        raise _refuse(f"it leaves {VIRTUAL_ROOT}")
    return target
