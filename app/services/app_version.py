"""The version and build number shown at the bottom of Settings.

ONE source of truth: ``pyproject.toml`` (``[project] version`` and ``[tool.flet] build_number``). ``flet build`` writes
both into the APK (Android ``versionName`` / ``versionCode``), and an installed app reads them back from Android itself,
so what is displayed is what is installed. Only when running from source (no Android) the same ``pyproject.toml`` is read.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

APP_NAME = "Air Alert Analyzer"
PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


@dataclass(frozen=True)
class AppVersion:
    version: str
    build: Optional[str] = None

    @property
    def label(self) -> str:
        return f"Версія {self.version}" + (f" · Build {self.build}" if self.build else "")


UNAVAILABLE_LABEL = "Версія недоступна"


def _clean(value: Any) -> Optional[str]:
    text = str(value).strip() if value is not None else ""
    return text or None


def from_package_info(version_name: Any, version_code: Any) -> Optional[AppVersion]:
    """What Android reports for the installed package; ``None`` without a version name."""
    name = _clean(version_name)
    return AppVersion(name, _clean(version_code)) if name else None


def read_pyproject(path: Path = PYPROJECT) -> Optional[AppVersion]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    name = _clean((data.get("project") or {}).get("version"))
    if not name:
        return None
    return AppVersion(name, _clean(((data.get("tool") or {}).get("flet") or {}).get("build_number")))


def current(notifier: Any = None, pyproject: Path = PYPROJECT) -> Optional[AppVersion]:
    """The installed build's version (Android), else the project's own (running from source)."""
    reader = getattr(notifier, "package_version", None)
    if callable(reader):
        try:
            installed = reader()
        except Exception:  # noqa: BLE001 - a footer must never break the screen
            installed = None
        if installed is not None:
            return installed
    return read_pyproject(pyproject)
