"""How the reports word and format things, in the reader's language. Both formats use these,
so a product reads the same in the workbook and in the PDF."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from price_monitor.config import PROVIDER_LABELS
from price_monitor.core.insights import PriceVerdict
from price_monitor.core.money import format_money
from price_monitor.services.reports import AlertView
from price_monitor.web.exports.data import Person, ProductLine
from price_monitor.web.i18n import gettext as _
from price_monitor.web.views import REASON_LABELS, VERDICTS


def verdict(value: PriceVerdict | None) -> str:
    return "-" if value is None else _(VERDICTS[value].label)


def tracking(line: ProductLine) -> str:
    return _("Active") if line.is_active else _("Paused")


def account_status(person: Person) -> str:
    if person.is_blocked:
        return _("Blocked account")
    if person.is_pending:
        return _("Waiting for approval")
    return _("Active account")


def role(person: Person) -> str:
    return _("Administrator") if person.is_admin else _("Regular user")


def sign_in(person: Person) -> str:
    if person.provider:
        return PROVIDER_LABELS.get(person.provider, person.provider)
    return _("Telegram link")


def yes_no(value: bool) -> str:
    return _("Yes") if value else _("No")


def reasons(alert: AlertView) -> str:
    return ", ".join(_(REASON_LABELS.get(reason, reason)) for reason in alert.reasons if reason)


def delivery(alert: AlertView) -> str:
    if alert.delivered:
        return _("Delivered")
    return _("Gave up") if alert.gave_up else _("Pending")


def money(amount: Decimal | None, currency: str | None = None) -> str:
    return "-" if amount is None else format_money(amount, currency)


def percent(change: Decimal | None) -> str:
    """A change against the usual price, like "-12.5%"."""
    if change is None:
        return "-"
    return f"{change:+.1f}%" if change else "0.0%"


def when(moment: datetime | None) -> str:
    return "-" if moment is None else f"{moment:%Y-%m-%d %H:%M}"


def day(moment: datetime | None) -> str:
    return "-" if moment is None else f"{moment:%Y-%m-%d}"


def generated(moment: datetime) -> str:
    return _("Generated {when} UTC", when=when(moment))


def file_stamp(moment: datetime) -> str:
    return f"{moment:%Y%m%d-%H%M}"
