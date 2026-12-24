"""Section 3.6 item 3: no leak path from the benchmark into what compresses.

`compressors/`, `ledger/` and `prompts/` import nothing from `eval/`, directly or through another
module, and no prompt holds a scenario name or a gold alias. Every file under `prompts/` is a
prompt; so is every string in the Python of the three packages, docstrings aside.
"""

import ast
from pathlib import Path

import pytest

from ctxlayer.eval import answer, dataset

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src/ctxlayer"
GUARDED = ("compressors", "ledger", "prompts")
FORBIDDEN = "ctxlayer.eval"


def module_file(package: Path, module: str) -> Path | None:
    path = package.joinpath(*module.split(".")[1:])
    for candidate in (path.with_suffix(".py"), path / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def imports(package: Path, path: Path) -> set[str]:
    """Every `ctxlayer` name `path` imports, absolute or relative, anywhere in the file."""
    parts = ("ctxlayer", *path.relative_to(package).parts[:-1])
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = list(parts[: len(parts) - node.level + 1]) if node.level else []
            module = ".".join(base + ([node.module] if node.module else []))
            found |= {module} | {f"{module}.{alias.name}" for alias in node.names}
        elif (
            # importlib.import_module("ctxlayer.eval...") and the like
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and (node.value == FORBIDDEN or node.value.startswith(FORBIDDEN + "."))
        ):
            found.add(node.value)
    return {name for name in found if name.split(".")[0] == "ctxlayer"}


def leaking_imports(package: Path) -> list[str]:
    """`file -> name` for every way from a guarded file into `eval`."""
    queue = [path for name in GUARDED for path in sorted((package / name).rglob("*.py"))]
    seen = set(queue)
    leaks = []
    while queue:
        path = queue.pop()
        for name in sorted(imports(package, path)):
            if name == FORBIDDEN or name.startswith(FORBIDDEN + "."):
                leaks.append(f"{path.relative_to(package)} -> {name}")
                continue
            parts = name.split(".")
            # Importing a module also runs every package above it.
            for end in range(1, len(parts) + 1):
                target = module_file(package, ".".join(parts[:end]))
                if target is not None and target not in seen:
                    seen.add(target)
                    queue.append(target)
    return leaks


def prompt_texts(package: Path) -> list[tuple[str, str]]:
    texts = []
    for name in GUARDED:
        for path in sorted((package / name).rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            where = str(path.relative_to(package))
            source = path.read_text(encoding="utf-8")
            if path.suffix != ".py":
                texts.append((where, source))
                continue
            tree = ast.parse(source)
            # A string that is a whole statement is a docstring: nothing can send it anywhere.
            docstrings = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
            texts += [
                (where, node.value)
                for node in ast.walk(tree)
                if isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstrings
            ]
    return texts


def leaking_text(texts: list[tuple[str, str]]) -> list[str]:
    """Where a scenario name or gold alias appears. The alias itself is not repeated, so a
    failure does not show test-split gold to someone who must not see it."""
    scenarios = [scenario for _, scenario in dataset.load_dataset(ROOT / "bench")]
    leaks = []
    for where, text in texts:
        for scenario in scenarios:
            if dataset.contains(text, scenario.id):
                leaks.append(f"{where}: a scenario name")
            for probe in scenario.probes:
                if any(dataset.contains(text, alias) for alias in probe.aliases()):
                    leaks.append(f"{where}: a gold alias of {scenario.id} {probe.id}")
    return leaks


def test_nothing_that_compresses_can_reach_eval() -> None:
    assert (PACKAGE / "compressors").is_dir()
    assert leaking_imports(PACKAGE) == []


def test_no_prompt_holds_a_scenario_name_or_gold_alias() -> None:
    assert prompt_texts(PACKAGE)
    assert leaking_text(prompt_texts(PACKAGE)) == []


def test_the_answerer_prompt_holds_none_either() -> None:
    assert leaking_text([("answer.SYSTEM", answer.SYSTEM)]) == []


def tree(tmp_path: Path, files: dict[str, str]) -> Path:
    package = tmp_path / "ctxlayer"
    for name, content in {"__init__.py": "", "eval/__init__.py": "", **files}.items():
        path = package / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return package


@pytest.mark.parametrize(
    "files",
    [
        {"compressors/a.py": "import ctxlayer.eval.score"},
        {"compressors/a.py": "from ctxlayer.eval import dataset"},
        {"compressors/a.py": "from ctxlayer import eval"},
        {"compressors/a.py": "from ..eval.stats import recall"},
        {"ledger/a.py": "def f():\n    from .. import eval"},
        {"prompts/a.py": "import importlib\nimportlib.import_module('ctxlayer.eval.score')"},
        {"compressors/a.py": "from ctxlayer import helper", "helper.py": "import ctxlayer.eval"},
        {
            "ledger/a.py": "import ctxlayer.other.x",
            "other/__init__.py": "from .. import eval",
            "other/x.py": "",
        },
    ],
)
def test_the_import_check_catches(tmp_path: Path, files: dict[str, str]) -> None:
    assert leaking_imports(tree(tmp_path, files))


def test_the_import_check_allows_the_rest(tmp_path: Path) -> None:
    files = {"compressors/a.py": "import random\nfrom ctxlayer import types", "types.py": ""}
    assert leaking_imports(tree(tmp_path, files)) == []


def test_the_prompt_check_catches_names_and_aliases(tmp_path: Path) -> None:
    scenario = dataset.load_scenario(ROOT / "bench/scenarios/dev/dev-crm-postgres-move.json")
    alias = scenario.probes[0].aliases()[0]
    for files in (
        {"prompts/summary.md": f"Keep {alias} in the summary."},
        {"compressors/a.py": f"PROMPT = {f'Keep {alias}.'!r}"},
        {"ledger/a.py": f"def f(x):\n    return f'{{x}} {scenario.id}'"},
    ):
        package = tree(tmp_path / str(len(list(tmp_path.iterdir()))), files)
        assert leaking_text(prompt_texts(package))
    quiet = tree(tmp_path / "quiet", {"compressors/a.py": f'"""About {alias}."""'})
    assert leaking_text(prompt_texts(quiet)) == []
