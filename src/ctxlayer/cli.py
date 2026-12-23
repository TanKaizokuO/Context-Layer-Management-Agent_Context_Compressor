"""Command line entry point. The only module that prints."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from ctxlayer import __version__
from ctxlayer.errors import CtxError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ctxlayer",
        description="Compress an agent transcript to a token budget and measure what survived.",
    )
    parser.add_argument("--version", action="version", version=f"ctxlayer {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 0
    try:
        return int(handler(args))
    except CtxError as error:
        print(f"ctxlayer: {' '.join(str(error).split())}", file=sys.stderr)
        return 2
