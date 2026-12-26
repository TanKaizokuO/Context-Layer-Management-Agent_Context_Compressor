"""Check a facts file against its source and print the packet. No model, nothing to install.

    python3 ctx.py pack --facts facts.json --source source.jsonl --budget 500
    python3 ctx.py session save my-task --facts facts.json --source source.jsonl
    python3 ctx.py session load my-task --budget 500

`session` keeps the facts for later sessions, in $CTXLAYER_HOME. It needs a POSIX system.

Needs Python 3.11 or newer and the `ctxlayer/` directory beside this file, which is a generated
copy of the modules in the `ctxlayer` project.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

# `python3 -I` leaves the script's own directory off the import path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ctxlayer.errors import BudgetError, CtxError, TranscriptError  # noqa: E402
from ctxlayer.ledger.model import load_facts  # noqa: E402
from ctxlayer.ledger.pack import pack  # noqa: E402
from ctxlayer.tokens import HeuristicCounter  # noqa: E402
from ctxlayer.types import Budget, Transcript  # noqa: E402


def _pack(args: argparse.Namespace) -> None:
    counter = HeuristicCounter()
    budget = Budget(args.budget)
    header = "\n".join(args.pin)

    def join(body: str) -> str:
        return "\n".join(part for part in (header, body) if part)

    def fits(body: str) -> bool:
        return counter.count(join(body)) <= budget.max_tokens

    if not fits(""):
        raise BudgetError(
            f"pins take {counter.count(header)} tokens; the budget is {budget.max_tokens}"
        )
    source = Transcript.load(args.source)
    if not source.turns:
        raise TranscriptError(f"{args.source} has no text to check the facts against")
    packet = pack(load_facts(args.facts), source, fits)
    text = join(packet.text)
    if text:
        sys.stdout.write(text if text.endswith("\n") else f"{text}\n")
    for item in packet.dropped:
        sys.stderr.write(f"dropped {item.id} ({item.reason}): {' '.join(item.text.split())}\n")
    for warning in packet.warnings:
        sys.stderr.write(f"warning: {warning}\n")
    sys.stderr.write(
        f"{counter.count(text)} tokens in the packet, facts dropped: {len(packet.dropped)}; "
        "facts that were never extracted cannot be listed\n"
    )


# `memory` needs a POSIX system, so it is imported only when a session command runs.


def _save(args: argparse.Namespace) -> None:
    from ctxlayer.memory import sessions

    facts, supersedes = sessions.read_save_file(args.facts)
    saved = sessions.open_sessions().save(
        args.name, facts, Transcript.load(args.source), supersedes
    )
    sys.stderr.write("".join(f"{line}\n" for line in saved.lines()))


def _load(args: argparse.Namespace) -> None:
    from ctxlayer.memory import sessions

    loaded = sessions.open_sessions().load(args.name, Budget(args.budget), ids=args.ids)
    sys.stdout.write(f"{loaded.text}\n")
    sys.stderr.write("".join(f"{line}\n" for line in loaded.lines()))


def _list(args: argparse.Namespace) -> None:
    from ctxlayer.memory import sessions

    for summary in sessions.open_sessions().summaries():
        sys.stdout.write(f"{summary.line()}\n")


def _delete(args: argparse.Namespace) -> None:
    from ctxlayer.memory import sessions

    sessions.open_sessions().delete(args.name)
    sys.stdout.write(f"deleted session {args.name}\n")


def _add_session(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    session = commands.add_parser("session", help="keep verified facts across sessions")
    verbs = session.add_subparsers(metavar="ACTION", required=True)
    save = verbs.add_parser("save", help="check a facts file and merge it into a session")
    save.add_argument("name", help="a-z, 0-9 and '-', up to 64 characters")
    save.add_argument("--facts", type=Path, required=True, help='a {"facts": [...]} JSON file')
    save.add_argument("--source", type=Path, required=True, help="the file the facts cite")
    save.set_defaults(handler=_save)
    load = verbs.add_parser("load", help="print a session's facts as stored data")
    load.add_argument("name")
    load.add_argument("--budget", type=int, required=True, help="tokens, as UTF-8 bytes / 4")
    load.add_argument("--ids", action="store_true", help="end each line with its fact ids")
    load.set_defaults(handler=_load)
    verbs.add_parser("list", help="show the saved sessions").set_defaults(handler=_list)
    delete = verbs.add_parser("delete", help="delete a saved session")
    delete.add_argument("name")
    delete.set_defaults(handler=_delete)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ctx.py", description="Pack and keep verified facts.")
    commands = parser.add_subparsers(metavar="COMMAND", required=True)
    packer = commands.add_parser("pack", help="check a facts file and pack it, with no model")
    packer.add_argument("--facts", type=Path, required=True, help='a {"facts": [...]} JSON file')
    packer.add_argument("--source", type=Path, required=True, help="the file the facts cite")
    packer.add_argument("--budget", type=int, required=True, help="tokens, as UTF-8 bytes / 4")
    packer.add_argument(
        "--pin", action="append", default=[], help="text kept word for word; repeatable"
    )
    packer.set_defaults(handler=_pack)
    _add_session(commands)
    args = parser.parse_args(argv)
    try:
        args.handler(args)
    except CtxError as error:
        sys.stderr.write(f"ctx.py: {' '.join(str(error).split())}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
