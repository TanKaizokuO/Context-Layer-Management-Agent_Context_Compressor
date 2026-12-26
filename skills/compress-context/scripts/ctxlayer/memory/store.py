"""The six commands of the `memory_20250818` tool over a directory.

The return and error strings are those of the official memory-tool page (see `docs/memory.md`).
Where the page gives none, the string is ours. Every path goes through `paths.resolve`.

A command returns its result text or raises a `CtxError` whose message is the error text.
`execute` takes the tool input as the model sends it and never raises for bad input.

Mutations hold an exclusive `flock` on the root, so cooperating processes do not lose writes.
`locked` holds it over several calls, and `read`, `write` and `entries` serve `sessions.py`.
Stored text is untrusted data.
"""

from __future__ import annotations

import fcntl
import os
import shutil
import stat
import tempfile
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from ctxlayer.errors import CtxError, PathError
from ctxlayer.memory import paths
from ctxlayer.memory.scrub import scrub

MAX_FILE_BYTES = 256 * 1024
MAX_FILES = 200
MAX_TOTAL_BYTES = 5 * 1024 * 1024
MAX_DIRS = 200  # the root not counted; without it, empty directories have no limit
MAX_VIEW_CHARS = 16_000
MAX_VIEW_LINES = 999_999
MAX_OCCURRENCES = 100  # searched for in `str_replace`; a hostile input could have 262,144

_SNIPPET_LINES = 4  # shown on each side of a replacement
_TEMP_PREFIX = ".ctxlayer-"
_TRUNCATED = (
    f"\n[Truncated at {MAX_VIEW_CHARS:,} characters. Use view_range to read further lines.]"
)

# Command -> (required parameters, optional parameters).
_COMMANDS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "view": (("path",), ("view_range",)),
    "create": (("path", "file_text"), ()),
    "str_replace": (("path", "old_str"), ("new_str",)),
    "insert": (("path", "insert_line", "insert_text"), ()),
    "delete": (("path",), ()),
    "rename": (("old_path", "new_path"), ()),
}


class MemoryToolError(CtxError):
    """A memory command failed. The message is the text for the `tool_result`."""


@dataclass(frozen=True)
class ToolResult:
    content: str
    is_error: bool = False


class MemoryStore:
    """A `/memories` tree kept in the directory `root`, which is created with mode 0700."""

    def __init__(self, root: str | Path) -> None:
        directory = Path(root)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)
        self.root = directory.resolve()
        self._lock = threading.local()  # `held` is True in the thread that holds the lock

    def execute(self, tool_input: object) -> ToolResult:
        """Run one `tool_use` input, such as `{"command": "view", "path": "/memories"}`."""
        try:
            if not isinstance(tool_input, Mapping):
                raise MemoryToolError("Error: The tool input must be an object")
            command = tool_input.get("command")
            if not isinstance(command, str) or command not in _COMMANDS:
                raise MemoryToolError(f"Error: Unknown command. Use one of: {', '.join(_COMMANDS)}")
            required, optional = _COMMANDS[command]
            for name in required:
                if name not in tool_input:
                    raise MemoryToolError(f"Error: Missing parameter `{name}` for {command}")
            arguments = {n: tool_input[n] for n in (*required, *optional) if n in tool_input}
            return ToolResult(getattr(self, command)(**arguments))
        except CtxError as error:
            return ToolResult(str(error), is_error=True)

    # Commands

    def view(self, path: str, view_range: list[int] | None = None) -> str:
        with self._io("view"):
            target = paths.resolve(self.root, path)
            mode = _mode(target)
            if mode is not None and stat.S_ISDIR(mode):
                return _truncate(self._listing(target, path))
            if mode is None or not stat.S_ISREG(mode):
                raise MemoryToolError(
                    f"The path {path} does not exist. Please provide a valid path."
                )
            lines = _lines(_read(target, path))
            if len(lines) > MAX_VIEW_LINES:
                raise MemoryToolError(f"File {path} exceeds maximum line limit of 999,999 lines.")
            first, last = _line_range(view_range, len(lines))
            header = f"Here's the content of {path} with line numbers:"
            return _truncate("\n".join([header, *_numbered(lines, first, last)]))

    def create(self, path: str, file_text: str) -> str:
        with self._mutation("create"):
            target = paths.resolve(self.root, path)
            _require_text("file_text", file_text)
            if _mode(target) is not None:
                raise MemoryToolError(f"Error: File {path} already exists")
            self._write(target, path, file_text)
            return f"File created successfully at: {path}"

    def str_replace(self, path: str, old_str: str, new_str: str = "") -> str:
        with self._mutation("str_replace"):
            target = paths.resolve(self.root, path)
            _require_text("old_str", old_str)
            _require_text("new_str", new_str)
            text = self._existing(
                target, path, f"Error: The path {path} does not exist. Please provide a valid path."
            )
            if not old_str:
                raise MemoryToolError("Error: `old_str` must not be empty")
            found = _positions(text, old_str)
            if not found:
                raise MemoryToolError(
                    f"No replacement was performed, old_str `{old_str}` did not appear verbatim "
                    f"in {path}."
                )
            if len(found) > 1:
                numbers = ", ".join(map(str, _line_numbers(text, found)))
                more = " and possibly more" if len(found) == MAX_OCCURRENCES else ""
                raise MemoryToolError(
                    f"No replacement was performed. Multiple occurrences of old_str `{old_str}` "
                    f"in lines: {numbers}{more}. Please ensure it is unique"
                )
            start = found[0]
            written = self._write(
                target, path, text[:start] + new_str + text[start + len(old_str) :]
            )
            lines = _lines(written)
            line = text.count("\n", 0, start) + 1
            first = max(1, line - _SNIPPET_LINES)
            last = min(len(lines), line + new_str.count("\n") + _SNIPPET_LINES)
            return "\n".join(["The memory file has been edited.", *_numbered(lines, first, last)])

    def insert(self, path: str, insert_line: int, insert_text: str) -> str:
        with self._mutation("insert"):
            target = paths.resolve(self.root, path)
            _require_text("insert_text", insert_text)
            text = self._existing(target, path, f"Error: The path {path} does not exist")
            lines = _lines(text)
            if type(insert_line) is not int or not 0 <= insert_line <= len(lines):
                raise MemoryToolError(
                    f"Error: Invalid `insert_line` parameter: {insert_line}. It should be within "
                    f"the range of lines of the file: [0, {len(lines)}]"
                )
            pieces = text.split("\n")
            head = "".join(f"{piece}\n" for piece in pieces[:insert_line])
            tail = "\n".join(pieces[insert_line:])
            if tail and insert_text and not insert_text.endswith("\n"):
                insert_text += "\n"
            self._write(target, path, head + insert_text + tail)
            return f"The file {path} has been edited."

    def delete(self, path: str) -> str:
        with self._mutation("delete"):
            target = paths.resolve(self.root, path)
            if target == self.root:
                raise MemoryToolError("Error: The /memories directory itself cannot be deleted")
            mode = _mode(target)
            if mode is None:
                raise MemoryToolError(f"Error: The path {path} does not exist")
            if stat.S_ISDIR(mode):
                shutil.rmtree(target)  # removes a link inside the tree, never what it points to
            else:
                target.unlink()
            return f"Successfully deleted {path}"

    def rename(self, old_path: str, new_path: str) -> str:
        with self._mutation("rename"):
            source = paths.resolve(self.root, old_path)
            destination = paths.resolve(self.root, new_path)
            if source == self.root:
                raise MemoryToolError("Error: The /memories directory itself cannot be renamed")
            mode = _mode(source)
            if mode is None:
                raise MemoryToolError(f"Error: The path {old_path} does not exist")
            if _mode(destination) is not None:
                raise MemoryToolError(f"Error: The destination {new_path} already exists")
            if destination.is_relative_to(source):
                raise MemoryToolError(f"Error: Cannot move {old_path} into itself")
            if stat.S_ISDIR(mode):
                self._check_moved_paths(source, destination)
            self._make_parents(destination, new_path)
            os.rename(source, destination)
            return f"Successfully renamed {old_path} to {new_path}"

    # For code in this package that keeps its own files in the store

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Hold the lock over several calls, so no other writer can act between them."""
        with self._mutation("lock"):
            yield

    def read(self, path: str) -> str | None:
        """The whole text of the file at `path`, or None when nothing is there."""
        with self._io("read"):
            target = paths.resolve(self.root, path)
            mode = _mode(target)
            if mode is None:
                return None
            if not stat.S_ISREG(mode):
                raise MemoryToolError(f"Error: {path} is not a file")
            with target.open("rb") as stream:
                data = stream.read(MAX_FILE_BYTES + 1)
            if len(data) > MAX_FILE_BYTES:
                raise MemoryToolError(f"Error: File {path} is larger than {MAX_FILE_BYTES:,} bytes")
            try:
                return data.decode("utf-8")
            except UnicodeDecodeError:
                raise MemoryToolError(f"Error: File {path} is not UTF-8 text") from None

    def write(self, path: str, text: str) -> str:
        """Create or replace the file at `path`, scrubbed. Returns what was written."""
        with self._mutation("write"):
            target = paths.resolve(self.root, path)
            _require_text("text", text)
            mode = _mode(target)
            if mode is not None and not stat.S_ISREG(mode):
                raise MemoryToolError(f"Error: {path} is not a file")
            return self._write(target, path, text)

    def entries(self, path: str) -> dict[str, bool]:
        """Name -> "is a folder" for what `path` holds, sorted; empty when nothing is there."""
        with self._io("list"):
            target = paths.resolve(self.root, path)
            mode = _mode(target)
            if mode is None:
                return {}
            if not stat.S_ISDIR(mode):
                raise MemoryToolError(f"Error: {path} is not a directory")
            with os.scandir(target) as found:
                listed = {item.name: item.is_dir(follow_symlinks=False) for item in found}
            return dict(sorted(listed.items()))

    # Helpers

    @contextmanager
    def _io(self, command: str) -> Iterator[None]:
        try:
            yield
        except OSError as error:
            # `str(error)` would hold the real path.
            reason = error.strerror or "input/output error"
            raise MemoryToolError(f"Error: Could not {command}: {reason}") from None

    @contextmanager
    def _mutation(self, command: str) -> Iterator[None]:
        with self._io(command):
            if getattr(self._lock, "held", False):  # this thread is inside `locked`
                yield
                return
            handle = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                fcntl.flock(handle, fcntl.LOCK_EX)
                self._lock.held = True
                yield
            finally:
                self._lock.held = False
                os.close(handle)  # also releases the lock

    def _usage(self) -> tuple[int, int, int]:
        """Files, their total bytes and directories below the root, hidden ones included."""
        files = total = directories = 0
        for folder, subfolders, names in os.walk(self.root):
            directories += len(subfolders)
            for name in names:
                info = os.lstat(os.path.join(folder, name))
                if stat.S_ISREG(info.st_mode):
                    files += 1
                    total += info.st_size
        return files, total, directories

    def _make_parents(self, target: Path, path: str) -> None:
        missing = []
        folder = target.parent
        while _mode(folder) is None:
            missing.append(folder)
            folder = folder.parent
        if not folder.is_dir():
            raise MemoryToolError(f"Error: Cannot create {path}: a parent is not a directory")
        if missing and self._usage()[2] + len(missing) > MAX_DIRS:
            raise MemoryToolError(f"Error: Memory is limited to {MAX_DIRS} directories")
        for folder in reversed(missing):
            folder.mkdir(mode=0o700)
            folder.chmod(0o700)  # whatever the umask is

    def _check_moved_paths(self, source: Path, destination: Path) -> None:
        """Keep every entry reachable: no virtual path may grow past the limit."""
        base = len(paths.VIRTUAL_ROOT) + 1 + len(str(destination.relative_to(self.root)))
        for folder, subfolders, names in os.walk(source):
            for name in (*subfolders, *names):
                below = os.path.relpath(os.path.join(folder, name), source)
                if base + 1 + len(below) > paths.MAX_PATH_CHARS:
                    raise MemoryToolError(
                        "Error: The rename would make a path longer than "
                        f"{paths.MAX_PATH_CHARS} characters"
                    )

    def _existing(self, target: Path, path: str, missing: str) -> str:
        mode = _mode(target)
        if mode is None or not stat.S_ISREG(mode):
            raise MemoryToolError(missing)
        return _read(target, path)

    def _write(self, target: Path, path: str, text: str) -> str:
        """Scrub `text`, check the limits, replace `target` in one step. Returns what it wrote."""
        text = scrub(text)
        data = text.encode("utf-8")
        if len(data) > MAX_FILE_BYTES:
            raise MemoryToolError(
                f"Error: File {path} would be larger than {MAX_FILE_BYTES:,} bytes"
            )
        files, total, _ = self._usage()
        if _mode(target) is None:
            if files >= MAX_FILES:
                raise MemoryToolError(f"Error: Memory is limited to {MAX_FILES} files")
        else:
            total -= target.stat().st_size
        if total + len(data) > MAX_TOTAL_BYTES:
            raise MemoryToolError(f"Error: Memory is limited to {MAX_TOTAL_BYTES:,} bytes in total")
        self._make_parents(target, path)
        handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=_TEMP_PREFIX, suffix=".tmp")
        try:
            with os.fdopen(handle, "wb") as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            Path(temporary).unlink(missing_ok=True)  # already gone after a replace
        return text

    def _listing(self, directory: Path, path: str) -> str:
        shown = path.rstrip("/")
        lines = [
            f"Here're the files and directories up to 2 levels deep in {path}, "
            "excluding hidden items and node_modules:",
            f"{_size(directory.stat().st_size)}\t{shown}",
        ]

        def add(folder: Path, prefix: str, depth: int) -> None:
            for entry in sorted(os.scandir(folder), key=lambda item: item.name):
                virtual = f"{prefix}/{entry.name}"
                if entry.name.startswith(".") or entry.name == "node_modules":
                    continue
                try:
                    paths.split(virtual)  # a name put there by hand could forge further lines
                    info = entry.stat(follow_symlinks=False)
                except (PathError, FileNotFoundError):
                    continue
                if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    continue
                lines.append(f"{_size(info.st_size)}\t{virtual}")
                if stat.S_ISDIR(info.st_mode) and depth < 2:
                    add(Path(entry.path), virtual, depth + 1)

        add(directory, shown, 1)
        return "\n".join(lines)


def _mode(target: Path) -> int | None:
    """The file type bits of `target` itself, or None when nothing is there."""
    try:
        return os.lstat(target).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None


def _read(target: Path, path: str) -> str:
    try:
        return target.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise MemoryToolError(f"Error: File {path} is not UTF-8 text") from None


def _require_text(name: str, value: object) -> None:
    if not isinstance(value, str):
        raise MemoryToolError(f"Error: `{name}` must be a string")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise MemoryToolError(f"Error: `{name}` is not valid Unicode text") from None


def _lines(text: str) -> list[str]:
    """Lines as `\\n` separates them. A final newline does not start another line."""
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


def _numbered(lines: list[str], first: int, last: int) -> list[str]:
    return [f"{number:6d}\t{lines[number - 1]}" for number in range(first, last + 1)]


def _line_range(view_range: object, count: int) -> tuple[int, int]:
    if view_range is None:
        return 1, count
    if (
        isinstance(view_range, list | tuple)
        and len(view_range) == 2
        and all(type(value) is int for value in view_range)
    ):
        first, last = view_range
        if 1 <= first <= count and (last == -1 or last >= first):
            return first, count if last == -1 else min(last, count)
    raise MemoryToolError(
        f"Error: Invalid `view_range` parameter: {view_range}. It should be [start, end] with "
        f"start in [1, {count}] and end either -1 or at least start"
    )


def _positions(text: str, part: str) -> list[int]:
    """Where `part` starts in `text`, overlaps included: the first `MAX_OCCURRENCES` places."""
    found: list[int] = []
    position = text.find(part)
    while position != -1 and len(found) < MAX_OCCURRENCES:
        found.append(position)
        position = text.find(part, position + 1)
    return found


def _line_numbers(text: str, positions: list[int]) -> list[int]:
    """The different line numbers of ascending `positions`, counted in one pass."""
    numbers: list[int] = []
    line, counted = 1, 0
    for position in positions:
        line += text.count("\n", counted, position)
        counted = position
        if not numbers or numbers[-1] != line:
            numbers.append(line)
    return numbers


def _size(size: int) -> str:
    if size < 1024:
        return f"{size}B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f}K"
    return f"{size / (1024 * 1024):.1f}M"


def _truncate(text: str) -> str:
    return text if len(text) <= MAX_VIEW_CHARS else text[:MAX_VIEW_CHARS] + _TRUNCATED
