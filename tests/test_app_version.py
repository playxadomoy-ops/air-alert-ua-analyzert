"""The version footer: one source of truth (pyproject.toml), read back from the installed APK on Android."""
import tomllib
from pathlib import Path
from types import SimpleNamespace

import flet as ft

from app.services import app_version as av
from app.services.android_notifier import AndroidNotifier

from .test_settings_navigation import _form

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def _text_values(control):
    found = []
    if isinstance(control, ft.Text):
        found.append(control.value)
    for child in (getattr(control, "controls", None) or []) + ([control.content] if getattr(control, "content", None) else []):
        found += _text_values(child)
    return found


def test_source_checkout_reads_the_real_pyproject_version_and_build():
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    expected_build = str(project["tool"]["flet"]["build_number"])
    version = av.current(None)
    assert version == av.AppVersion(project["project"]["version"], expected_build)
    assert version.label == f"Версія {project['project']['version']} · Build {expected_build}"


def test_the_installed_apk_wins_over_the_project_file():
    installed = SimpleNamespace(package_version=lambda: av.AppVersion("2.4.1", "87"))
    assert av.current(installed).label == "Версія 2.4.1 · Build 87"


def test_a_failing_android_read_falls_back_instead_of_breaking_settings():
    def boom():
        raise RuntimeError("no package manager")
    assert av.current(SimpleNamespace(package_version=boom)) == av.read_pyproject()
    assert av.current(SimpleNamespace(package_version=lambda: None)) == av.read_pyproject()


def test_missing_build_number_or_file(tmp_path):
    only_version = tmp_path / "a.toml"
    only_version.write_text('[project]\nversion = "3.0"\n', encoding="utf-8")
    assert av.read_pyproject(only_version).label == "Версія 3.0"
    assert av.read_pyproject(tmp_path / "missing.toml") is None
    (tmp_path / "bad.toml").write_text("not toml [", encoding="utf-8")
    assert av.read_pyproject(tmp_path / "bad.toml") is None


def test_package_info_needs_a_version_name():
    assert av.from_package_info("1.2.3", 45) == av.AppVersion("1.2.3", "45")
    assert av.from_package_info("", 45) is None and av.from_package_info(None, None) is None


def test_android_notifier_reads_name_and_code_from_the_installed_package():
    info = SimpleNamespace(versionName="1.0.0", versionCode=7, getLongVersionCode=lambda: 7)
    pm = SimpleNamespace(getPackageInfo=lambda name, flags: info)
    context = SimpleNamespace(getPackageManager=lambda: pm, getPackageName=lambda: "com.example.airalert")
    notifier = AndroidNotifier.__new__(AndroidNotifier)
    notifier._jnius, notifier._context, notifier._sdk, notifier._log = object(), lambda: context, lambda: 34, lambda m: None
    assert notifier.package_version() == av.AppVersion("1.0.0", "7")
    assert AndroidNotifier.__new__(AndroidNotifier).__class__ is AndroidNotifier
    desktop = AndroidNotifier.__new__(AndroidNotifier); desktop._jnius = None
    assert desktop.package_version() is None


def test_footer_is_the_last_thing_in_settings_after_every_section_and_shows_the_version():
    form = _form()
    last = form._content_scroller.controls[-1]
    assert last is form._version_footer                                    # after all sections, inside the scroller
    assert all(body in form._content_scroller.controls[:-1] for body in form._tab_bodies.values())
    assert _text_values(last) == [av.APP_NAME, av.UNAVAILABLE_LABEL]       # honest until a version is supplied
    form.set_app_version(av.AppVersion("9.8.7", "654"))
    assert _text_values(last) == [av.APP_NAME, "Версія 9.8.7 · Build 654"]
    form.set_app_version(None)
    assert _text_values(last)[1] == av.UNAVAILABLE_LABEL


def test_the_footer_is_not_a_settings_section():
    form = _form()
    assert form._version_footer not in form._tab_bodies.values()
