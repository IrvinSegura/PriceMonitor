from decimal import Decimal

from price_monitor.core.alerts import (
    AlertReason,
    PriceHistoryContext,
    evaluate_alerts,
    format_alert_message,
)

THRESHOLD = Decimal("5")


def evaluate(
    new: str,
    previous: str | None,
    lowest: str | None,
    target: str | None = None,
    *,
    notified: bool = False,
):
    context = PriceHistoryContext(
        previous_price=None if previous is None else Decimal(previous),
        lowest_price=None if lowest is None else Decimal(lowest),
        target_price=None if target is None else Decimal(target),
        target_notified=notified,
    )
    return evaluate_alerts(Decimal(new), context, drop_threshold_percent=THRESHOLD)


def test_first_price_does_not_alert_without_target() -> None:
    assert evaluate("1000", None, None) == []


def test_first_price_already_below_target_alerts() -> None:
    assert evaluate("900", None, None, target="1000") == [AlertReason.TARGET_REACHED]


def test_small_drop_is_ignored() -> None:
    assert evaluate("980", "1000", "950") == []


def test_drop_over_threshold_alerts() -> None:
    assert evaluate("950", "1000", "900") == [AlertReason.PRICE_DROP]


def test_new_lowest_price_alerts_even_on_small_drop() -> None:
    assert evaluate("990", "1000", "995") == [AlertReason.LOWEST_EVER]


def test_target_alerts_once_while_the_price_stays_below() -> None:
    assert AlertReason.TARGET_REACHED in evaluate("890", "1000", "1000", target="900")
    assert evaluate("880", "890", "890", target="900", notified=True) == [AlertReason.LOWEST_EVER]


def test_target_set_above_the_current_price_still_alerts() -> None:
    # The price never "crosses" a target set above it; it must alert anyway.
    assert evaluate("1000", "1000", "1000", target="1200") == [AlertReason.TARGET_REACHED]


def test_price_increase_never_alerts() -> None:
    assert evaluate("1100", "1000", "1000", target="900") == []


def test_message_escapes_page_content() -> None:
    context = PriceHistoryContext(Decimal("1000"), Decimal("1000"), None)

    message = format_alert_message(
        product_name="<script>Tele & radio</script>",
        url='https://store.example/p?a=1&b="2"',
        new_price=Decimal("850"),
        currency="MXN",
        context=context,
        reasons=[AlertReason.PRICE_DROP],
    )

    assert "&lt;script&gt;Tele &amp; radio&lt;/script&gt;" in message
    assert "a=1&amp;b=&quot;2&quot;" in message
    assert "850.00 MXN" in message
    assert "was 1,000.00 MXN, -15.0%" in message
