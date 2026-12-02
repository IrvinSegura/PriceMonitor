"""Errors whose message is meant for people, not just logs."""

from __future__ import annotations

from typing import Any


class UserFacingError(Exception):
    """An error people read. It keeps its message as a template plus the values that fill it,
    so the dashboard can show it in the reader's language; `str()` is the English text that
    the CLI, the bot and the logs show.

        raise InvalidInputError("{url} is not a valid URL", url=repr(url))
    """

    def __init__(self, template: str, /, **values: Any) -> None:
        self.template = template
        self.values = values
        super().__init__(template.format(**values) if values else template)
