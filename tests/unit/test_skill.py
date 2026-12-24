"""The skill folder: its frontmatter, its links and its copy of the pack code."""

import importlib.util
import re
from pathlib import Path

from skills_ref import validate

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "compress-context"
LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)\s]*)?\)")


def _files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }


def test_bundled_code_is_what_the_build_script_makes_from_src(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("build_skill", ROOT / "scripts/build_skill.py")
    assert spec is not None and spec.loader is not None
    build_skill = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_skill)
    build_skill.build(tmp_path / "ctxlayer")

    bundled = _files(SKILL / "scripts" / "ctxlayer")
    assert bundled == _files(tmp_path / "ctxlayer"), "stale copy: run `make skill`"


def test_frontmatter_meets_the_open_specification() -> None:
    assert validate(SKILL) == []


def test_skill_file_stays_under_500_lines() -> None:
    assert len((SKILL / "SKILL.md").read_text(encoding="utf-8").splitlines()) < 500


def test_links_resolve_and_references_are_one_level_deep() -> None:
    main = SKILL / "SKILL.md"
    references = sorted((SKILL / "references").glob("*.md"))
    linked = {SKILL / target for target in LINK.findall(main.read_text(encoding="utf-8"))}

    assert linked == set(references)
    for reference in references:
        assert LINK.findall(reference.read_text(encoding="utf-8")) == [], reference.name
