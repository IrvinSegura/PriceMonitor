"""Telegram messages about a person's products besides price alerts: what they changed from the
dashboard (adding one, setting or clearing its target, pausing, resuming, switching how it is
read, removing it) and what the price checker found (it can't be read, it can again, it has
a lasting new price, or it was paused after failing for weeks).

Telegram is each person's notifier, so all of it lands in their chat next to the price alerts.
They are HTML in the current language (callers wrap them in i18n.use_language with
PM_BOT_LANGUAGE), with every value that came from a store's page escaped.
"""

from __future__ import annotations

from decimal import Decimal
from html import escape

from price_monitor.core.money import format_money
from price_monitor.i18n import gettext as _


def _title(icon: str, message: str, name: str) -> str:
    """`message` holds a {name} placeholder, so each language puts the name where it goes."""
    return f"{icon} " + _(message, name=f"<b>{escape(name)}</b>")


def _link(url: str) -> str:
    return f'<a href="{escape(url, quote=True)}">{_("Open product")}</a>'


def _already_met() -> str:
    return _("It is already at or below your target.")


def product_added(
    *,
    name: str,
    url: str,
    price: Decimal | None,
    currency: str | None,
    target: Decimal | None,
) -> str:
    lines = [_title("🆕", "Now tracking {name}", name)]
    if price is not None:
        lines.append(_("Current price: <b>{price}</b>", price=format_money(price, currency)))
    else:
        lines.append(_("The price is read on the next check."))
    if target is not None:
        lines.append(_("🎯 Target: {price}", price=format_money(target, currency)))
        if price is not None and price <= target:
            lines.append(_already_met())
    lines.append(_link(url))
    return "\n".join(lines)


def target_set(
    *, name: str, url: str, target: Decimal, price: Decimal | None, currency: str | None
) -> str:
    lines = [
        _title("🎯", "New target for {name}", name),
        _("Target: <b>{price}</b>", price=format_money(target, currency)),
    ]
    if price is not None:
        lines.append(_("Current price: {price}", price=format_money(price, currency)))
        if price <= target:
            lines.append(_already_met())
    lines.append(_link(url))
    return "\n".join(lines)


def target_cleared(*, name: str, url: str) -> str:
    return "\n".join(
        [
            _title("🎯", "Target cleared for {name}", name),
            _("You still get alerts for price drops and record lows."),
            _link(url),
        ]
    )


def paused(*, name: str, url: str) -> str:
    return "\n".join(
        [
            _title("⏸", "Paused {name}", name),
            _("No checks and no alerts until you resume it."),
            _link(url),
        ]
    )


def resumed(*, name: str, url: str) -> str:
    return "\n".join(
        [
            _title("▶️", "Resumed {name}", name),
            _("Its price is checked again on the schedule."),
            _link(url),
        ]
    )


def read_mode_changed(*, name: str, url: str, browser: bool) -> str:
    how = (
        _("It is read with a headless browser now.")
        if browser
        else _("It is read from the downloaded HTML now.")
    )
    return "\n".join([_title("⚙️", "Changed how we read {name}", name), how, _link(url)])


def cannot_read(*, name: str, url: str, error: str, checks: int) -> str:
    """Sent by the price checker, once per streak of failed checks."""
    return "\n".join(
        [
            _title("⚠️", "Can't read the price of {name}", name),
            _("The last {count} checks failed: {error}", count=checks, error=escape(error)),
            _(
                "No alerts until it works again. The store page may have changed: open it, and "
                "if the product is still there, check its address or selector in the dashboard."
            ),
            _link(url),
        ]
    )


def readable_again(*, name: str, url: str, price: Decimal, currency: str | None) -> str:
    return "\n".join(
        [
            _title("✅", "The price can be read again for {name}", name),
            _("Current price: <b>{price}</b>", price=format_money(price, currency)),
            _link(url),
        ]
    )


def new_usual_price(
    *, name: str, url: str, price: Decimal, currency: str | None, usual: Decimal | None
) -> str:
    """Sent by the price checker when a price far from the usual one held for a day."""
    return "\n".join(
        [
            _title("🔁", "New price for {name}", name),
            _(
                "It has been <b>{price}</b> for a day, far from its usual {usual}: too steady "
                "to be a misread, so alerts compare with this price from now on. If it looks "
                "wrong, open the page and check it.",
                price=format_money(price, currency),
                usual=format_money(usual or price, currency),
            ),
            _link(url),
        ]
    )


def paused_while_failing(*, name: str, url: str, days: int) -> str:
    """Sent by the price checker when a product could not be read for `days` days."""
    return "\n".join(
        [
            _title("⏸", "Paused {name}", name),
            _(
                "Its price could not be read for {days} days, so it is no longer checked. "
                "Once the page works again, resume it in the dashboard or with /resume.",
                days=days,
            ),
            _link(url),
        ]
    )


def removed(*, name: str, url: str) -> str:
    return "\n".join(
        [
            _title("🗑", "Stopped tracking {name}", name),
            _("You won't get alerts for it anymore."),
            _link(url),
        ]
    )
