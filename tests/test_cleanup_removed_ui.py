"""Cleanup regression guards: the temporary Settings diagnostic is gone and the map button is dark."""
from __future__ import annotations

import importlib
from pathlib import Path

import flet as ft
import pytest

from app.ui.theme import colors as theme
from app.ui.views.movement_view import MovementView
from app.ui.views.settings_view import SettingsView

ROOT = Path(__file__).resolve().parents[1]


def test_the_temporary_settings_diagnostic_module_is_gone():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("app.diagnostics")


def test_no_source_file_mentions_the_debug_banner_or_the_diagnostic_hooks():
    for path in [ROOT / "main.py", *(ROOT / "app").rglob("*.py")]:
        text = path.read_text(encoding="utf-8")
        for needle in ("SETTINGS DEBUG", "settings_diag", "SettingsDiagnostics", "set_server_status",
                       "set_server_details", "set_source_status"):
            assert needle not in text, (path.name, needle)


def test_settings_view_has_no_banner_and_exactly_two_root_children():
    form = SettingsView(on_save=lambda s: None, on_reset=lambda: None)
    assert len(form.controls) == 2 and form.controls[1] is form._nav_bar


def test_the_choose_regions_button_is_dark_and_otherwise_unchanged():
    button = MovementView()._choose_regions_button
    assert button.bgcolor == theme.SURFACE != theme.ACCENT_BLUE
    assert (button.text, button.icon, button.height, button.color, button.expand) == (
        "Вибрати області", ft.Icons.MAP_ROUNDED, 48, ft.Colors.WHITE, True)
