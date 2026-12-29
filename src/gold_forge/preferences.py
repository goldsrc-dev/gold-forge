"""Store GoldForge preferences independently of the project directory."""

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Self

import msgspec

from .i18n import is_language_tag

__all__ = ["Preferences"]


def _preferences_path() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
    elif sys.platform == "darwin":
        root = Path.home() / "Library/Application Support"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return root / "gold-forge/preferences.json"


class Preferences(msgspec.Struct, omit_defaults=True):
    """Keep explicit choices separate from the current environment defaults."""

    language: str | None = None
    theme: str = "flexoki"

    @classmethod
    def load(cls) -> Self:
        """Recover each valid field even when another preference is obsolete."""
        try:
            data = msgspec.json.decode(_preferences_path().read_bytes(), type=dict[str, object])
        except OSError, RecursionError, msgspec.DecodeError:
            return cls()
        prefs = cls()
        language = data.get("language")
        if isinstance(language, str) and is_language_tag(language):
            prefs.language = language
        theme = data.get("theme")
        if isinstance(theme, str):
            prefs.theme = theme
        return prefs

    def save(self) -> None:
        """Replace the file only after the complete document is written."""
        path = _preferences_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as directory:
            temporary = Path(directory) / path.name
            temporary.write_bytes(msgspec.json.encode(self))
            temporary.replace(path)
