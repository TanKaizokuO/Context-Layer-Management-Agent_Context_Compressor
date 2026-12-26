# The `/memories` store

`ctxlayer.memory` runs the file operations of Anthropic's memory tool, `memory_20250818`, over a
directory. It makes no model call. It is a library only: there is no CLI command, no saving of
ledgers across sessions and no SDK adapter yet (BUILD_PLAN.md, P14).

Source for the commands and their strings:
<https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool>, read on 2026-12-26.

```python
from ctxlayer.memory.store import MemoryStore

store = MemoryStore("some/directory")  # created, or made private, with mode 0700
store.create("/memories/notes.txt", "hello\n")
result = store.execute({"command": "view", "path": "/memories/notes.txt"})
result.content, result.is_error
```

Each command is also a method that returns the result text and raises `CtxError` with the error
text. `execute` takes the `input` of a `tool_use` block and returns both.

## Path rules

Every command, and both paths of `rename`, go through `paths.resolve`. A refused path gets
`Error: Invalid memory path: <reason>`. It is never decoded or repaired.

Refused:

- anything but a non-empty string of at most 512 characters;
- control characters (NUL included), lone surrogates, the Unicode line and paragraph separators,
  and backslashes;
- **any** `%`, so a real name such as `100%.md` cannot be used (D-11);
- anything that is not `/memories` or below `/memories/`; `/memoriesX` is refused;
- an empty, `.` or `..` component, other than one trailing slash;
- a name over 255 bytes of UTF-8;
- any existing component below the root that is a symbolic link, wherever it points;
- a resolved path outside the resolved root (a second check behind the link check).

Characters that only look like dots or slashes are ordinary characters: the path stays inside the
root under an odd name. The store's own directory may be reached through a symbolic link, because
the owner chooses it.

No error message holds the real directory.

## Commands and strings

"Page" means the string is the page's. "Ours" means the page gives none.

| Command | Result or error | From |
|---|---|---|
| `view` folder | `Here're the files and directories up to 2 levels deep in {path}, excluding hidden items and node_modules:`, then `{size}<tab>{path}` lines | page |
| `view` file | `Here's the content of {path} with line numbers:`, then 6-wide numbers, a tab and the line | page |
| `view` missing | `The path {path} does not exist. Please provide a valid path.` | page |
| `view` too many lines | `File {path} exceeds maximum line limit of 999,999 lines.` | page |
| `view` bad range | ``Error: Invalid `view_range` parameter: ...`` | ours |
| `view` not UTF-8 | `Error: File {path} is not UTF-8 text` | ours |
| `create` | `File created successfully at: {path}` | page |
| `create` on an existing path | `Error: File {path} already exists` | page |
| `str_replace` | `The memory file has been edited.` and a numbered snippet (4 lines each side) | page; the snippet size is ours |
| `str_replace` missing or folder | `Error: The path {path} does not exist. Please provide a valid path.` | page |
| `str_replace` no match | ``No replacement was performed, old_str `{old_str}` did not appear verbatim in {path}.`` | page |
| `str_replace` several matches | ``No replacement was performed. Multiple occurrences of old_str `{old_str}` in lines: {line_numbers}. Please ensure it is unique`` | page; after the first 100 matches the search stops and `and possibly more` follows the numbers |
| `insert` | `The file {path} has been edited.` | page |
| `insert` missing or folder | `Error: The path {path} does not exist` | page |
| `insert` bad line | ``Error: Invalid `insert_line` parameter: {insert_line}. It should be within the range of lines of the file: [0, {n_lines}]`` | page |
| `delete` | `Successfully deleted {path}` | page |
| `delete` missing | `Error: The path {path} does not exist` | page |
| `rename` | `Successfully renamed {old_path} to {new_path}` | page |
| `rename` missing source | `Error: The path {old_path} does not exist` | page |
| `rename` onto something | `Error: The destination {new_path} already exists` | page |
| `delete` or `rename` of the root | refused, as the page asks | ours |
| limits, bad input, system errors | a line starting `Error:` | ours |

Where the store differs from the page:

- The page says Claude may `view` image files (`.jpg`, `.jpeg`, `.png`). The store holds text
  only and answers such a file with the not-UTF-8 error.
- The tool's own description tells Claude that `create` overwrites. The store returns the page's
  "already exists" error, which the page names as the reference behaviour.
- A directory size in a listing is what the filesystem reports. Sizes below 1 KB are shown as
  bytes (`2B`).

## Files and limits

| Limit | Value |
|---|---|
| One file | 262,144 bytes |
| Files | 200, hidden ones included |
| All files together | 5,242,880 bytes |
| Folders below the root | 200 |
| `view` output | 16,000 characters, then a line that says it was cut |

`rename` of a folder is refused when it would give anything inside a path over 512 characters.

Files are written with mode 0600 and folders with 0700. A write goes to a temporary file in the
same folder, then `os.replace`, so a reader sees the old or the new content. Every change holds an
exclusive `flock` on the root, so two processes that use this store do not lose each other's
writes. It needs a POSIX system.

`view_range` can only choose whole lines, so the part of one line past 16,000 characters cannot be
read. A process that is killed during a write can leave a hidden `.ctxlayer-*.tmp` file, which
counts toward the limits until it is deleted by hand.

## Secrets

`scrub.py` replaces likely secrets with `[REDACTED]` in the whole file before each write:
private-key blocks, some token prefixes (`sk-`, `ghp_`, `AKIA` and others), JSON web tokens and
`password=`, `token:`, `api_key=` style pairs.

**Best effort, not a guarantee.** A secret in any other shape is stored as written. Ordinary text
of one of these shapes is replaced (`the password: we rotate it` loses `we`). File and folder
names are not scrubbed. Do not rely on it to keep secrets out.

## Threat model

The input is hostile: a model writes it, and text in a conversation can steer the model.

Out of scope:

- a local process that swaps folders or adds links while a call is running;
- hard links made in the store by someone else;
- what the stored text says. It is untrusted data, and a reader of it must treat it so.

## Tests

`tests/unit/test_paths.py` runs 50 refused paths and 9 symbolic-link paths against every command,
and checks that nothing on disk changes and that no outside content comes back.
`make coverage-paths` checks that every line and branch of `paths.py` runs under these tests.
