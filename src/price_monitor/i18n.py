"""Languages for everything people read: the dashboard, the Telegram bot and its alerts.

Text is looked up by its English wording in a catalog (locale_es.py), so anything without a
translation still reads in English. The language lives in a context variable: the dashboard
sets it per request from the visitor's browser (web/i18n.py), and the bot, the price checker
and the dashboard's Telegram notices set it to PM_BOT_LANGUAGE with `use_language` while they
write a message. This module needs nothing beyond the standard library, so the monitor and the
bot use it without the dashboard's extra packages.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from price_monitor.errors import UserFacingError
from price_monitor.locale_es import ES

LANGUAGES = {"en": "English", "es": "Español"}
DEFAULT_LANGUAGE = "en"

_language: ContextVar[str] = ContextVar("pm_language", default=DEFAULT_LANGUAGE)
_CATALOGS: dict[str, dict[str, str]] = {"es": ES}


def current_language() -> str:
    return _language.get()


@contextmanager
def use_language(code: str) -> Iterator[None]:
    """Messages written inside the block are in `code` (English when it is unknown)."""
    token = _language.set(code if code in LANGUAGES else DEFAULT_LANGUAGE)
    try:
        yield
    finally:
        _language.reset(token)


def gettext(message: str, /, **values: Any) -> str:
    """The message in the current language, with `{name}` placeholders filled from `values`.

    Values go in as given: HTML messages escape them before passing them in. When one of them
    is markup (the dashboard's `Markup`, like a <code> tag), the result is markup too, with
    every other value escaped; recognised by its `__html__`, so this needs no markupsafe."""
    text = _CATALOGS.get(_language.get(), {}).get(message, message)
    if not values:
        return text
    markup = next((type(v) for v in values.values() if hasattr(v, "__html__")), None)
    if markup is not None:
        return markup.escape(text).format(**values)
    return text.format(**values)


def ngettext(singular: str, plural: str, count: int, /, **values: Any) -> str:
    return gettext(singular if count == 1 else plural, count=count, **values)


def translate_error(error: Exception | str) -> str:
    """An error in the reader's language: errors raised for people (`UserFacingError`) are
    looked up by their English template; anything else by its whole message."""
    if isinstance(error, UserFacingError):
        return gettext(error.template, **error.values)
    return gettext(str(error))
