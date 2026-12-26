# The `/memories` store and saved sessions

`ctxlayer.memory` runs the file operations of Anthropic's memory tool, `memory_20250818`, over a
directory. On that store it keeps [fact ledgers across sessions](#saved-sessions), and it can be
handed to the Python SDK as [its memory tool](#sdk-adapter). None of it calls a model.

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
text. `execute` takes the `input` of a `tool_use` block and returns both. `read`, `write`,
`entries` and `locked` are not memory-tool commands; the saved sessions use them.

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

## Saved sessions

```sh
ctxlayer session save my-task --facts facts.json --source session.jsonl
ctxlayer session load my-task --budget 500          # --ids shows the stored fact ids
ctxlayer session list
ctxlayer session delete my-task
```

The store is `$CTXLAYER_HOME`, or `~/.local/share/ctxlayer`. It stands for `/memories`, so a
session is in `<store>/sessions/<name>/`: `ledger.json` holds the facts and `packet.md` a readable
copy. The name is 1 to 64 characters of `a-z`, `0-9` and `-`. All access goes through the store,
with its path checks, limits and scrubbing; at two files a session, the store holds at most 100
sessions, fewer if they are large. The skill's `ctx.py` has the same commands;
[its reference](../skills/compress-context/references/memory.md) describes the facts file.

### Saving and merging

- `save` runs the checks of `pack` against the source given. Only facts that pass are stored.
- Each stored id is `<first 12 characters of the source's SHA-256>.<id in the file>`, so facts of
  two sources cannot collide. The hash covers turn ids, roles and contents, not the file name. A
  source that has grown is a new source.
- A known id is updated, a new fact is appended and nothing is removed. Saving the same file and
  source again leaves both files as they were.
- A supersede link comes from `superseded_by` within one file, or from `supersedes` across
  sessions. It goes from the newest value of the old fact's chain to the new fact, so no cycle can
  form. Links are only added: an older source saved again brings no stale value back.
- When two sources state different things and no link says which replaced which, both are kept.
- A later source counts as more recent, in the order sources were first saved.

### Saving from two processes

The lock of the store is held from reading the ledger to writing it, so two processes, or two
threads, that save to one session do not lose each other's facts. It is the same `flock` that
every memory command takes, so a memory tool call cannot land in the middle either.

### Loading stored text

A model with the memory tool can write any file in the store, a ledger included. So a ledger is
read as untrusted input:

- the schema version, every key, type and length, the ids, the sources they belong to, the links
  and the absence of cycles are checked. A file that fails, or has a newer version, gives an error
  that quotes nothing from it, and `save` leaves it as it is. `delete` still removes it.
- the output says it is stored data and puts it between `<stored_memory>` and `</stored_memory>`.
  Each fact is one line. `<`, and characters that normalise to it, become `&lt;`; control and
  format characters become spaces.
- the text of a fact that does not fit is not printed anywhere.

Two limits. The sources are not stored, so **a fact is not checked again on load**: a ledger
written by hand with invented facts loads like any other. And only the output of `load` is framed:
a model that opens `ledger.json` or `packet.md` with the memory tool sees the file as it is.

`packet.md` is written after the ledger and is never read by `load`. If it cannot be written, for
lack of room in the store, `save` says so and the ledger stays saved.

### Updating from a new session

`extract` takes the stored facts as `known` (`Sessions.active` returns them), shows them to the
model and returns which of them its new facts supersede. `save` takes that map. The
`session` command line does not call a model, so there the map is the `supersedes` object of the
facts file. [The cross-session evaluation](benchmark.md#cross-session-evaluation) runs this path.

A known limit: a new fact whose text also quotes the replaced value, as in "75 days, replacing 60",
is dropped unless its cited turns hold both numbers. The supersede link goes with it and the old
fact stays active. This happened 3 times in that evaluation.

## SDK adapter

```python
from anthropic import Anthropic
from ctxlayer.memory.sdk_adapter import memory_tool
from ctxlayer.memory.store import MemoryStore

tool = memory_tool(MemoryStore("some/directory"))
Anthropic().beta.messages.tool_runner(model=..., max_tokens=..., messages=..., tools=[tool])
```

`memory_tool` returns a `BetaAbstractMemoryTool` and needs the `anthropic` extra. The SDK already
ships a local filesystem tool, `BetaLocalFilesystemMemoryTool`; what the store adds is its path
rules, size and count limits and the scrubbing of secrets, and on top of it the verified ledgers
and their merging. The adapter was tested with version 2.25.0 of the SDK against a mock HTTP
transport, **not against the live API**.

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

`tests/unit/test_sessions.py` covers saving, merging, hostile and corrupt ledgers;
`tests/integration/test_two_sessions.py` runs two sessions as processes, and two processes that
save at once. `tests/unit/test_sdk_adapter.py` is skipped without the `anthropic` extra, apart
from the test of the error that names it.
