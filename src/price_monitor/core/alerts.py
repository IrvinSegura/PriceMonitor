"""Decides when a new price deserves an alert, and how the alert reads."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from html import escape

from price_monitor.core.insights import PriceAssessment, PriceVerdict
from price_monitor.core.money import format_money
from price_monitor.i18n import gettext as _


class AlertReason(StrEnum):
    TARGET_REACHED = "target_reached"
    PRICE_DROP = "price_drop"
    LOWEST_EVER = "lowest_ever"
    FAKE_DISCOUNT = "fake_discount"


@dataclass(frozen=True)
class PriceHistoryContext:
    """What was known about the product before the new price was recorded."""

    previous_price: Decimal | None
    lowest_price: Decimal | None
    target_price: Decimal | None
    # The target alert was already sent for the current stretch below the target.
    target_notified: bool = False


def evaluate_alerts(
    new_price: Decimal,
    context: PriceHistoryContext,
    *,
    drop_threshold_percent: Decimal,
    assessment: PriceAssessment | None = None,
) -> list[AlertReason]:
    reasons: list[AlertReason] = []

    # Once per stretch at or below the target, not on every check while it stays there. A
    # target set when the price is already below it also alerts (once).
    if (
        context.target_price is not None
        and new_price <= context.target_price
        and not context.target_notified
    ):
        reasons.append(AlertReason.TARGET_REACHED)

    if (
        context.previous_price is not None
        and new_price < context.previous_price
        and drop_percent(context.previous_price, new_price) >= drop_threshold_percent
    ):
        reasons.append(AlertReason.PRICE_DROP)

    if context.lowest_price is not None and new_price < context.lowest_price:
        reasons.append(AlertReason.LOWEST_EVER)

    # With enough history, a drop only counts if it goes below the usual price. The target
    # alert stays untouched: the user asked for that price whatever the store's tricks.
    if assessment is not None and AlertReason.PRICE_DROP in reasons:
        if (
            assessment.verdict is PriceVerdict.FAKE_DISCOUNT
            and AlertReason.LOWEST_EVER not in reasons
        ):
            reasons[reasons.index(AlertReason.PRICE_DROP)] = AlertReason.FAKE_DISCOUNT
        elif assessment.verdict is PriceVerdict.NORMAL:
            reasons.remove(AlertReason.PRICE_DROP)

    return reasons


def drop_percent(old_price: Decimal, new_price: Decimal) -> Decimal:
    return ((old_price - new_price) / old_price * 100).quantize(Decimal("0.1"))


def format_alert_message(
    *,
    product_name: str,
    url: str,
    new_price: Decimal,
    currency: str | None,
    context: PriceHistoryContext,
    reasons: list[AlertReason],
    assessment: PriceAssessment | None = None,
) -> str:
    """Builds a Telegram HTML message in the current language (see i18n.use_language); every
    value coming from a web page is escaped."""
    price_line = _("Now: <b>{price}</b>", price=format_money(new_price, currency))
    if context.previous_price is not None and context.previous_price != new_price:
        change = drop_percent(context.previous_price, new_price)
        price_line += " " + _(
            "(was {price}, {change}%)",
            price=format_money(context.previous_price, currency),
            change=f"{-change:+}",
        )

    reason_lines = []
    for reason in reasons:
        match reason:
            case AlertReason.TARGET_REACHED:
                target = format_money(context.target_price or new_price, currency)
                reason_lines.append(_("🎯 Reached your target of {price}", price=target))
            case AlertReason.PRICE_DROP:
                reason_lines.append(_("📉 Price dropped since the last check"))
            case AlertReason.LOWEST_EVER:
                reason_lines.append(_("🏆 Lowest price seen so far"))
            case AlertReason.FAKE_DISCOUNT:
                reason_lines.append(_fake_discount_line(assessment, currency))

    if (
        assessment is not None
        and assessment.verdict is PriceVerdict.REAL_DISCOUNT
        and assessment.reference_price is not None
    ):
        reason_lines.append(
            _(
                "📊 {percent}% below its usual price of {price}",
                percent=assessment.percent_below_reference,
                price=format_money(assessment.reference_price, currency),
            )
        )

    return "\n".join(
        [
            f"<b>{escape(product_name)}</b>",
            price_line,
            *reason_lines,
            f'<a href="{escape(url, quote=True)}">{_("Open product")}</a>',
        ]
    )


def _fake_discount_line(assessment: PriceAssessment | None, currency: str | None) -> str:
    if assessment is None or assessment.recent_peak is None or assessment.reference_price is None:
        return _("⚠️ Not a real discount: the price is back to its usual level")
    return _(
        "⚠️ Not a real discount: it was raised to {peak} on {day} and is now back near its "
        "usual {usual}",
        peak=format_money(assessment.recent_peak, currency),
        day=f"{assessment.recent_peak_on:%Y-%m-%d}",
        usual=format_money(assessment.reference_price, currency),
    )
