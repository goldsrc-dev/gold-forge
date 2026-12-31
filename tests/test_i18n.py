"""Check regional defaults, explicit preferences and fresh-process startup."""

import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

import gold_forge
from gold_forge import cli
from gold_forge.i18n import gettext, set_language
from gold_forge.preferences import Preferences
from gold_forge.tui import GoldForgeApp


def preferences_file() -> Path:
    root = Path(os.environ["XDG_CONFIG_HOME"])
    if sys.platform == "darwin":
        root /= "Library/Application Support"
    path = root / "gold-forge/preferences.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@pytest.mark.tui
@pytest.mark.parametrize(
    ("data", "language", "catalog", "expected", "english_help"),
    [
        ('{"language":"ru"}', "en", True, "Ошибка: Не удалось прочитать каталог проектов", None),  # noqa: RUF001
        ('{"language":"ru"}', "en", False, "Error: Cannot read blueprints directory", None),
        ('{"language":"en"}', "ru", True, "Error: Cannot read blueprints directory", True),
        ('{"language":"ru","theme":"unknown"}', "en", True, "Ошибка", False),
    ],
    ids=["saved-russian", "missing-catalog", "english-override", "unknown-theme"],
)
def test_cli_language(
    tmp_path: Path,
    data: str,
    language: str,
    catalog: bool,
    expected: str,
    english_help: bool | None,
) -> None:
    preferences_file().write_text(data)
    env = {**os.environ, "LANGUAGE": language, "LC_ALL": language, "PYTHONUTF8": "1"}
    if not catalog:
        shutil.copytree(
            Path(gold_forge.__file__).parent,
            tmp_path / "gold_forge",
            ignore=shutil.ignore_patterns("locale", "__pycache__"),
        )
    result = subprocess.run(
        [sys.executable, "-m", "gold_forge", "-b", "missing-projects"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=15,
    )
    assert result.returncode == 1
    assert expected in result.stderr
    assert "missing-projects" in result.stderr

    if english_help is None:
        return
    help_result = subprocess.run(
        [sys.executable, "-m", "gold_forge", "--help"],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
        timeout=15,
    )
    assert help_result.returncode == 0
    assert "--license" in help_result.stdout
    assert ("Automated build system" in help_result.stdout) == english_help


@pytest.mark.tui
def test_cli_license(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    expected = (Path(__file__).parents[1] / "LICENSE").read_text(encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert cli.main(["--license"]) == 0
    output = capsys.readouterr()
    assert output.out == expected
    assert output.err == ""


@pytest.mark.tui
def test_launcher_reports_external_blueprints_error(tmp_path: Path) -> None:
    launcher = Path(__file__).parents[1] / "scripts" / "launcher.py"
    result = subprocess.run(  # noqa: S603 - fixed repository entry point
        [sys.executable, launcher, "-b", "missing-projects"],
        cwd=tmp_path,
        capture_output=True,
        timeout=15,
    )
    assert result.returncode == 1
    assert b"missing-projects" in result.stderr


@pytest.mark.tui
def test_russian_wizard_at_startup() -> None:
    preferences_file().write_text('{"language":"ru"}')
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import asyncio
from gold_forge.tui import GoldForgeApp

async def show():
    app = GoldForgeApp([])
    async with app.run_test():
        print(app.screen.title)
        print(app.screen.query_one("#empty-state").content)
        print(app.screen.query_one("#quit-btn").label)

asyncio.run(show())
""",
        ],
        env={**os.environ, "LANGUAGE": "en", "PYTHONUTF8": "1"},
        capture_output=True,
        encoding="utf-8",
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["Выбор проекта", "Проекты не найдены.", "Выход"]


@pytest.mark.tui
async def test_unwritable_preferences_keep_session_usable() -> None:
    preferences_file().mkdir()
    app = GoldForgeApp([])
    async with app.run_test(notifications=True) as pilot:
        app.theme = "textual-light"
        await pilot.pause()
        assert app.theme == "textual-light"
        assert app.screen.query("Toast")


@pytest.mark.parametrize(
    "data",
    [
        '{"language":"auto"}',
        '{"language":[]}',
        "{",
        pytest.param('{"x":' + "[" * 20000, id="deep-json"),
    ],
)
def test_invalid_preferences_leave_language_unset(data: str) -> None:
    preferences_file().write_text(data)
    assert Preferences.load().language is None
    assert cli.main(["-b", "missing-projects"]) == 1
    assert gettext("Quit") == "Quit"


@pytest.mark.parametrize(
    ("lc_all", "messages", "lang", "expected"),
    [
        ("uk_UA.UTF-8", "de", "en", "Выход"),
        ("", "RU-ru", "de", "Выход"),
        ("", "", "uk@latin", "Выход"),
        ("C", "uk", "ru", "Quit"),
        ("", "en_US", "ru", "Quit"),
        ("", "", "ruin", "Quit"),
        ("", "", "", "Quit"),
    ],
)
def test_posix_language(
    monkeypatch: pytest.MonkeyPatch, lc_all: str, messages: str, lang: str, expected: str
) -> None:
    monkeypatch.setenv("LANGUAGE", "ru" if expected == "Quit" else "en")
    monkeypatch.setenv("LC_ALL", lc_all)
    monkeypatch.setenv("LC_MESSAGES", messages)
    monkeypatch.setenv("LANG", lang)
    with patch.object(sys, "platform", "linux"):
        set_language(None)
    assert gettext("Quit") == expected


@pytest.mark.parametrize(
    ("locale", "expected"),
    [("uk-UA", "Выход"), ("ru-RU", "Выход"), ("en-UA", "Quit"), ("", "Quit")],
)
def test_windows_region(monkeypatch: pytest.MonkeyPatch, locale: str, expected: str) -> None:
    monkeypatch.setenv("LANGUAGE", "ru" if expected == "Quit" else "en")
    monkeypatch.setenv("LC_ALL", "ru" if expected == "Quit" else "en")

    def read_locale(buffer: ctypes.Array[ctypes.c_wchar], size: int) -> int:
        if not locale:
            return 0
        buffer.value = locale
        return len(locale) + 1

    with patch.object(sys, "platform", "win32"), patch("ctypes.windll", create=True) as dll:
        dll.kernel32.GetUserDefaultLocaleName.side_effect = read_locale
        set_language(None)
    assert gettext("Quit") == expected
