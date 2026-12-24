# Ledger format

## Source file

- A file ending in `.jsonl` holds one turn per line: `{"role": "...", "content": "..."}`. `role` is
  `user`, `assistant`, `tool` or `system`. `id`, `name` and `ts` are optional. A turn without an
  `id` gets `t0001`, `t0002` and so on, by its position; blank lines do not count.
- Any other file is read as one `user` turn with the id `t0001`.
- The file must be UTF-8. An empty file is refused.

## Facts file

A JSON object with a `facts` list. Each fact:

| Key | Required | Value |
|---|---|---|
| `id` | yes | Any name, unique in the file |
| `kind` | yes | One of the kinds below |
| `text` | yes | One statement that makes sense on its own |
| `source_turns` | yes | List of turn ids that state it |
| `quote` | yes | A run of characters copied from one of those turns |
| `status` | no | `active` (default) or `superseded` |
| `superseded_by` | no | Id of the fact that replaces this one |
| `priority` | no | 1 (work goes wrong without it), 2 (useful, default) or 3 (background) |

Any other key is refused, so that a misspelt `superseded_by` cannot pass unnoticed.

| Kind | Use for |
|---|---|
| `constraint` | A rule or limit the work must respect |
| `decision` | A choice, with its reason if one was given |
| `state` | Where work stands, what was tried and how it went, what depends on what |
| `value` | An exact identifier, number, date, name or path |
| `preference` | How a person likes things done |
| `other` | Anything else that matters |
| `open_item` | Work or a question still pending |

## Checks

| Dropped as | Meaning |
|---|---|
| `unknown_turn` | `source_turns` is empty or names a turn that is not in the source |
| `unverified_quote` | The quote is in none of the cited turns. Only case and whitespace may differ |
| `unverified_number` | A number in `text` is in none of the cited turns. Write it in digits, as the source does |
| `superseded` | A newer fact replaces it |
| `budget` | It did not fit |

## Replacing a value

When something changed, write both facts and set `superseded_by` on the **old** one. Only the new
one is printed. If the new fact fails a check, the old one stays active and the script warns.

## Order in the packet

Facts are taken by priority, then kind, then recency, while they fit. Constraints are printed
first and open items last. Each line is `- [kind] text (turn ids)`.

## Example

`source.jsonl`:

```jsonl
{"role": "user", "content": "Never write to the prod database. The retry limit is 3."}
{"role": "tool", "content": "pytest: 41 passed, 1 failed (test_export_csv)"}
{"role": "user", "content": "Raise the retry limit to 5."}
```

`facts.json`:

```json
{"facts": [
  {"id": "f1", "kind": "constraint", "text": "Never write to the prod database",
   "source_turns": ["t0001"], "quote": "Never write to the prod database", "priority": 1},
  {"id": "f2", "kind": "value", "text": "The retry limit is 3",
   "source_turns": ["t0001"], "quote": "The retry limit is 3", "superseded_by": "f3"},
  {"id": "f3", "kind": "value", "text": "The retry limit is 5",
   "source_turns": ["t0003"], "quote": "Raise the retry limit to 5", "priority": 1},
  {"id": "f4", "kind": "open_item", "text": "test_export_csv fails; 41 tests pass",
   "source_turns": ["t0002"], "quote": "41 passed, 1 failed (test_export_csv)"}
]}
```

The packet printed with `--budget 500`; `f2` is reported as `superseded`:

```text
- [constraint] Never write to the prod database (t0001)
- [value] The retry limit is 5 (t0003)
- [open_item] test_export_csv fails; 41 tests pass (t0002)
```
