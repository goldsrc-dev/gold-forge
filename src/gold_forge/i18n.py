"""Look up every message in the active GoldForge catalog."""

import ctypes
import os
import re
import sys
from collections.abc import Callable
from functools import cache
from gettext import NullTranslations, translation
from pathlib import Path
from typing import override

from langcodes import Language, tag_is_valid
from langcodes.registry_parser import parse_registry

__all__ = [
    "current_language",
    "gettext",
    "is_language_tag",
    "ngettext",
    "retranslate",
    "set_language",
]

_LOCALE = Path(__file__).with_name("locale")
_catalog = NullTranslations()
_language = "en"


@cache
def _extended_languages() -> set[tuple[str, str]]:
    # langcodes validates the primary language but skips extended language prefixes.
    return {
        (prefix, entry["Subtag"])
        for entry in parse_registry()  # type: ignore[no-untyped-call]
        if entry["Type"] == "extlang"
        for prefix in entry["Prefix"]
    }


def is_language_tag(tag: str) -> bool:
    """Validate BCP 47 tags without accepting underscore aliases."""
    if not tag.isascii() or "_" in tag or not tag_is_valid(tag):
        return False
    parsed = Language.get(tag, normalize=False)
    if not parsed.extlangs:
        return True
    return (
        len(parsed.extlangs) == 1 and (parsed.language, parsed.extlangs[0]) in _extended_languages()
    )


def current_language() -> str:
    """Return the full language tag, including subtags absent from UI catalogs."""
    return _language


def _user_locale() -> str:
    if sys.platform != "win32":
        return os.getenv("LC_ALL") or os.getenv("LC_MESSAGES") or os.getenv("LANG") or ""

    # The regional format can differ from the Windows display language.
    name = ctypes.create_unicode_buffer(85)  # LOCALE_NAME_MAX_LENGTH
    try:
        length = ctypes.windll.kernel32.GetUserDefaultLocaleName(name, len(name))
    except OSError:
        return ""
    return name.value if length else ""


def _default_language() -> str:
    primary = re.split(r"[-_.@]", _user_locale(), maxsplit=1)[0].lower()
    return "ru" if primary in ("uk", "ru") else "en"


def set_language(language: str | None) -> None:
    """Use the user's regional settings until a language is explicitly selected."""
    global _catalog, _language
    _language = language or _default_language()
    primary = _language.partition("-")[0].lower()
    ui_language = "ru" if primary == "ru" else "en"
    _catalog = translation("goldforge", _LOCALE, languages=[ui_language], fallback=True)


class _Message(str):
    """A string snapshot that can render again for live statuses and errors."""

    __slots__ = ("render",)

    render: Callable[[], str]

    def __new__(cls, render: Callable[[], str]) -> _Message:
        message = super().__new__(cls, render())
        message.render = render
        return message

    @override
    def format(self, /, *args: object, **kwargs: object) -> str:
        def render() -> str:
            values = {
                key: retranslate(value) if isinstance(value, str | Exception) else value
                for key, value in kwargs.items()
            }
            return self.render().format(*args, **values)

        return _Message(render)


def gettext(message: str) -> str:
    return _Message(lambda: _catalog.gettext(message))


def ngettext(singular: str, plural: str, n: int) -> str:
    return _Message(lambda: _catalog.ngettext(singular, plural, n))


def retranslate(message: str | Exception) -> str:
    """Refresh GoldForge messages while leaving external diagnostics intact."""
    if isinstance(message, Exception):
        if len(message.args) == 1 and isinstance(message.args[0], _Message):
            return _Message(message.args[0].render)
        return str(message)
    return _Message(message.render) if isinstance(message, _Message) else message
