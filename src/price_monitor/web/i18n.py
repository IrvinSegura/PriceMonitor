"""The dashboard's languages: English (the source text) and Spanish.

Text is looked up by its English wording, so anything without a translation still reads in
English. The language comes from the "pm_lang" cookie (set by the switcher in the sidebar),
else from the browser's Accept-Language, else Spanish. It is kept in a context variable for the
request, so templates, view helpers and route handlers all translate without passing it around.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

# The lookup itself lives in price_monitor.i18n, shared with the bot; re-exported here so
# the dashboard's modules import everything about languages from one place.
from price_monitor.i18n import (
    DEFAULT_LANGUAGE,
    LANGUAGES,
    current_language,
    gettext,
    ngettext,
    translate_error,
    use_language,
)

__all__ = [
    "DASHBOARD_LANGUAGE",
    "DEFAULT_LANGUAGE",
    "LANGUAGES",
    "LANGUAGE_COOKIE",
    "LanguageMiddleware",
    "current_language",
    "gettext",
    "ngettext",
    "pick_language",
    "short_date",
    "translate_error",
    "use_language",
]

LANGUAGE_COOKIE = "pm_lang"
# What the dashboard shows when neither the cookie nor the browser names a language it has.
# The CLI keeps the English of DEFAULT_LANGUAGE.
DASHBOARD_LANGUAGE = "es"


def short_date(when: datetime) -> str:
    """A day and month for chart axes: "Nov 17" in English, "17 nov" in Spanish."""
    if current_language() == "es":
        return f"{when.day} {_ES_MONTHS[when.month - 1]}"
    return f"{when:%b %d}"


def pick_language(cookie: str | None, accept_language: str | None) -> str:
    if cookie in LANGUAGES:
        return cookie
    # Accept-Language: "es-MX,es;q=0.9,en;q=0.8". The highest weight wins; q=0 means "not this".
    best, best_weight = DASHBOARD_LANGUAGE, 0.0
    for part in (accept_language or "").split(","):
        code, *params = (piece.strip() for piece in part.split(";"))
        weight = 1.0
        for param in params:
            name, _, value = param.partition("=")
            if name.strip().lower() == "q":
                try:
                    weight = float(value)
                except ValueError:
                    weight = 0.0
        language = code.lower()[:2]
        # Strictly greater, so earlier entries win ties: browsers list them by preference.
        if language in LANGUAGES and weight > best_weight:
            best, best_weight = language, weight
    return best


class LanguageMiddleware:
    """Picks each request's language before anything else runs (pure ASGI, so the context
    variable reaches the route handlers and the threads sync handlers run in)."""

    def __init__(self, app: Callable[..., Any]) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        language = pick_language(_cookie(headers.get("cookie", "")), headers.get("accept-language"))
        with use_language(language):
            await self.app(scope, receive, send)


def _cookie(header: str) -> str | None:
    for pair in header.split(";"):
        name, _, value = pair.strip().partition("=")
        if name == LANGUAGE_COOKIE:
            return value.strip('"')
    return None


_ES_MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
