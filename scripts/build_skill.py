"""Copy the modules `ctx.py` needs from `src/ctxlayer` into the skill.

Run `make skill` after changing one of them. A test fails while the copy differs from `src/`.
"""

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "ctxlayer"
COPY = ROOT / "skills" / "compress-context" / "scripts" / "ctxlayer"

# Standard library only: `ledger/extract.py`, the compressors, the providers and the SDK
# adapter stay out.
MODULES = (
    "__init__.py",
    "errors.py",
    "types.py",
    "tokens.py",
    "ledger/__init__.py",
    "ledger/model.py",
    "ledger/verify.py",
    "ledger/pack.py",
    "memory/__init__.py",
    "memory/paths.py",
    "memory/scrub.py",
    "memory/store.py",
    "memory/sessions.py",
)


def build(destination: Path = COPY) -> None:
    """Replace `destination` with a fresh copy, so a module no longer listed cannot linger."""
    if destination.exists():
        shutil.rmtree(destination)
    for name in MODULES:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE / name, target)


if __name__ == "__main__":
    build()
