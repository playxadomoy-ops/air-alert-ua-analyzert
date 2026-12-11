"""Regression guard for the Android startup crash ``No module named 'app.ui.theme'``.

``flet build`` copies the app directory (excluding only ``build`` plus ``tool.flet.app.exclude``) and imports ``main``
from the copy. This test reproduces that: every ``app.*`` import in the project must resolve to a real file inside the
tree, every package directory must be importable, and the key UI modules must import from a *copied* tree.
"""
from __future__ import annotations

import ast
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Generated per customer by the CI build step and imported inside try/except ImportError (app/provisioning.py).
OPTIONAL_GENERATED = {"app.provisioning_data"}


def _py_files():
    for base in (ROOT / "main.py", ROOT / "app"):
        if base.is_file():
            yield base
        else:
            yield from (p for p in base.rglob("*.py") if "__pycache__" not in p.parts)


def _resolves(module: str) -> bool:
    rel = Path(*module.split("."))
    if module in OPTIONAL_GENERATED:
        return True
    return (ROOT / rel).with_suffix(".py").is_file() or (ROOT / rel / "__init__.py").is_file()


def test_every_app_import_resolves_to_a_file_in_the_tree():
    missing = []
    for path in _py_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and (node.module or "").startswith("app"):
                if not _resolves(node.module):
                    missing.append((path.relative_to(ROOT).as_posix(), node.module))
                for alias in node.names:  # `from app.ui.theme import colors` may name a submodule
                    sub = f"{node.module}.{alias.name}"
                    if (ROOT / Path(*node.module.split("."))).is_dir() and not _resolves(sub):
                        # a name defined in __init__ is fine; only flag if __init__ lacks it
                        init = (ROOT / Path(*node.module.split(".")) / "__init__.py").read_text(encoding="utf-8")
                        if alias.name not in init:
                            missing.append((path.relative_to(ROOT).as_posix(), sub))
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("app") and not _resolves(alias.name):
                        missing.append((path.relative_to(ROOT).as_posix(), alias.name))
    assert not missing, f"unresolvable app imports: {missing}"


def test_every_package_directory_has_init():
    bad = [
        d.relative_to(ROOT).as_posix()
        for d in (ROOT / "app").rglob("*")
        if d.is_dir() and "__pycache__" not in d.parts and any(d.glob("*.py")) and not (d / "__init__.py").is_file()
    ]
    assert not bad, f"directories with .py files but no __init__.py: {bad}"


def test_theme_package_and_colors_exist():
    assert (ROOT / "app/ui/theme/__init__.py").is_file()
    assert (ROOT / "app/ui/theme/colors.py").is_file()


def test_pyproject_does_not_exclude_app_code():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    flet = cfg.get("tool", {}).get("flet", {})
    excludes = list(flet.get("app", {}).get("exclude", [])) + list(flet.get("android", {}).get("app", {}).get("exclude", []))
    for pattern in excludes:
        assert not any(part in pattern for part in ("app", "theme", "ui")), f"packaging exclude hides app code: {pattern}"


def test_imports_work_from_a_packaged_copy(tmp_path):
    """Copy the tree the way flet does (drop only ``build``) and import the modules named in the crash traceback."""
    dst = tmp_path / "pkg"
    shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns("build", "__pycache__", ".pytest_cache", "tests"))
    code = (
        "import sys; sys.path.insert(0, '.');"
        "from app.ui.theme import colors;"
        "from app.ui.components.primary_region_dialog import build_primary_region_dialog;"
        "from app.ui.components import movement_map, ukraine_map;"
        "from app.ui.views import settings_view, movement_view, overview_view;"
        "from app.services import critical_alerts, alert_service;"
        "print('ok')"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=dst, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and "ok" in out.stdout, out.stderr[-800:]
