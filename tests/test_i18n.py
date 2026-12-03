"""Translations: every text the dashboard and the Telegram bot can show has a Spanish version."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import price_monitor
from price_monitor import i18n as core_i18n
from price_monitor.errors import UserFacingError
from price_monitor.locale_es import ES
from price_monitor.services import accounts
from price_monitor.services.products import ALREADY_MET, InvalidInputError, parse_target_price
from price_monitor.storage.repository import DuplicateProductError
from price_monitor.telegram import bot
from price_monitor.web import app as web_app
from price_monitor.web import i18n, views

WEB = Path(i18n.__file__).parent
_TEMPLATE_CALL = re.compile(r"""\b_\(\s*(["'])(.+?)\1""")
# ngettext itself, and macros that pass both forms on to it, like the admin sections' count().
_TEMPLATE_PLURAL = re.compile(
    r"""\b(?:ngettext|count)\(\s*\w*,?\s*(["'])(.+?)\1,\s*(["'])(.+?)\3"""
)


def _python_messages(path: Path) -> set[str]:
    messages: set[str] = set()

    def strings(node: ast.expr) -> list[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.IfExp):
            return strings(node.body) + strings(node.orelse)
        return []

    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_"
            and node.args
        ):
            messages.update(strings(node.args[0]))
    return messages


def _all_messages() -> set[str]:
    messages: set[str] = set()
    for template in (WEB / "templates").rglob("*.html"):
        text = template.read_text(encoding="utf-8")
        messages.update(found[1] for found in _TEMPLATE_CALL.findall(text))
        for _q1, singular, _q2, plural in _TEMPLATE_PLURAL.findall(text):
            messages.update((singular, plural))
    for module in WEB.rglob("*.py"):  # the pages and the downloadable reports
        messages.update(_python_messages(module))
    # Labels kept in tables and translated where they are shown.
    messages.update(view.label for view in views.VERDICTS.values())
    messages.update(label for label, _days in views.PERIODS.values())
    messages.update(views.REASON_LABELS.values())
    messages.update(section[2] for section in views.ADMIN_SECTIONS)
    messages.update(web_app._ERROR_TITLES.values())
    messages.add(ALREADY_MET)
    return messages


def test_every_message_has_a_spanish_translation() -> None:
    messages = _all_messages()
    assert len(messages) > 150  # the extraction found the pages' text

    missing = sorted(messages - ES.keys())
    assert not missing, missing


def test_translations_keep_their_placeholders() -> None:
    for english, spanish in ES.items():
        placeholders = set(re.findall(r"\{(\w+)\}", english))
        assert set(re.findall(r"\{(\w+)\}", spanish)) == placeholders, english


@pytest.mark.parametrize(
    ("cookie", "header", "expected"),
    [
        (None, None, "es"),  # Spanish unless the browser asks for English
        (None, "es-MX,es;q=0.9", "es"),
        (None, "fr-FR,es;q=0.5", "es"),
        (None, "de", "es"),
        (None, "en-US,en;q=0.9", "en"),
        (None, "es;q=0, en", "en"),
        (None, "en;q=0.4, es;q=0.8", "es"),
        ("en", "es", "en"),
        ("xx", "es", "es"),
    ],
)
def test_the_language_is_picked_from_the_cookie_then_the_browser(cookie, header, expected) -> None:
    assert i18n.pick_language(cookie, header) == expected


def _telegram_messages() -> set[str]:
    """What the bot, the price alerts and the product notices can write: every `_(...)`,
    both forms of each `ngettext(...)`, the titles of the notices and the bot's labels."""
    package = Path(price_monitor.__file__).parent
    modules = [package / "telegram" / "bot.py", package / "core" / "alerts.py"]
    modules.append(package / "services" / "activity.py")
    modules.append(package / "services" / "watchdog.py")
    messages: set[str] = set()
    for module in modules:
        messages |= _python_messages(module)
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                continue
            literals = [
                arg.value
                for arg in node.args
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
            ]
            if node.func.id == "ngettext":
                messages.update(literals[:2])
            elif node.func.id == "_title":
                messages.update(literals[1:2])
    messages.update(bot.COMMANDS.values())
    messages.update(bot.ADMIN_COMMANDS.values())
    messages.update(bot.VERDICT_LABELS.values())
    messages.update(bot.REASON_LABELS.values())
    messages.update((accounts.APPROVED_MESSAGE, accounts.REJECTED_MESSAGE))
    return messages


def test_every_telegram_message_has_a_spanish_translation() -> None:
    messages = _telegram_messages()
    assert len(messages) > 100  # the extraction found the bot's text

    missing = sorted(messages - ES.keys())
    assert not missing, missing


def test_the_bot_answers_in_its_language() -> None:
    with core_i18n.use_language("es"):
        assert core_i18n.gettext("Open product") == "Ver producto"
    with core_i18n.use_language("xx"):  # unknown: English
        assert core_i18n.gettext("Open product") == "Open product"
    assert core_i18n.gettext("Open product") == "Open product"  # and back afterwards


def _raised_messages() -> set[str]:
    """The literal templates every `raise SomeUserFacingError("...")` in the package uses."""
    names = {cls.__name__ for cls in _subclasses(UserFacingError)}
    messages: set[str] = set()
    package = Path(price_monitor.__file__).parent
    for module in package.rglob("*.py"):
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Raise)
                and isinstance(node.exc, ast.Call)
                and isinstance(node.exc.func, ast.Name)
                and node.exc.func.id in names
                and node.exc.args
                and isinstance(node.exc.args[0], ast.Constant)
            ):
                messages.add(node.exc.args[0].value)
    return messages


def _subclasses(cls: type) -> set[type]:
    found = set(cls.__subclasses__())
    return found.union(*(_subclasses(sub) for sub in found))


def test_every_error_people_read_has_a_spanish_translation() -> None:
    messages = _raised_messages()
    assert len(messages) > 10  # the extraction found the raises

    missing = sorted(messages - ES.keys())
    assert not missing, missing


def test_errors_from_the_services_are_translated() -> None:
    with core_i18n.use_language("es"):
        assert i18n.translate_error(
            DuplicateProductError("Already tracking {url}", url="https://a.example/1")
        ) == ("Ya sigues https://a.example/1")
        with pytest.raises(InvalidInputError) as raised:
            parse_target_price("abc")
        assert i18n.translate_error(raised.value) == (
            "'abc' no es una cantidad válida; usa un número simple como 1299.99"
        )
        # Anything else is looked up by its whole message, and kept when there is none.
        assert i18n.translate_error("HTTP 503 for https://a.example") == (
            "HTTP 503 for https://a.example"
        )


def test_errors_keep_their_english_text_for_the_cli_and_the_logs() -> None:
    error = DuplicateProductError("You already track #{id} {name}", id=3, name="Laptop")
    assert str(error) == "You already track #3 Laptop"
    assert str(UserFacingError("Braces {stay} without values")) == "Braces {stay} without values"
