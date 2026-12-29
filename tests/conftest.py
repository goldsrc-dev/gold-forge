"""Keep tests independent of the developer's locale and preferences."""

import ctypes
import sys
from pathlib import Path

import pytest

from gold_forge.i18n import set_language


@pytest.fixture(autouse=True)
def isolated_preferences(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    set_language("en")
    if sys.platform == "win32":
        monkeypatch.setattr(ctypes.windll.kernel32, "GetUserDefaultLocaleName", lambda *_: 0)
    else:
        monkeypatch.setenv("LC_ALL", "C")
    config = str(tmp_path / "config")
    monkeypatch.setenv("APPDATA", config)
    monkeypatch.setenv("XDG_CONFIG_HOME", config)
    if sys.platform == "darwin":
        monkeypatch.setenv("HOME", config)
