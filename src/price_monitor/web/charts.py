"""The price charts, drawn on the server as SVG: no JavaScript needed, works on any phone, and
the browser's own tooltips show each check's price. app.js adds a crosshair and a richer
tooltip on top when it runs. Colors come from CSS (style.css), so the charts follow the light
or dark theme."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from html import escape

from markupsafe import Markup

from price_monitor.core.insights import PricePoint
from price_monitor.core.money import format_money
from price_monitor.services.reports import price_changes
from price_monitor.web.i18n import gettext as _
from price_monitor.web.i18n import short_date

WIDTH, HEIGHT = 800, 320
LEFT, RIGHT, TOP, BOTTOM = 64, 16, 20, 36
_Y_TICKS = 4
_X_TICKS = 4

SPARK_WIDTH, SPARK_HEIGHT = 120, 32


def price_chart(
    points: list[PricePoint],
    *,
    usual: Decimal | None,
    target: Decimal | None,
    currency: str | None,
) -> Markup:
    """A step line (a price holds until the next check finds a new one) over a soft area, with
    dashed lines at the usual price and the target."""
    if not points:
        return Markup("")
    points = _price_changes(points)
    times = [point.observed_at for point in points]
    prices = [float(point.price) for point in points]
    references = [float(value) for value in (usual, target) if value is not None]
    low, high = min(prices + references), max(prices + references)
    if low == high:  # one flat price: give the line some room
        low, high = low * 0.95, high * 1.05 or 1.0
    span = high - low
    low, high = low - span * 0.08, high + span * 0.08

    start, end = times[0], times[-1]
    seconds = max((end - start).total_seconds(), 1.0)
    plot_width, plot_height = WIDTH - LEFT - RIGHT, HEIGHT - TOP - BOTTOM
    bottom = TOP + plot_height

    def x(when: datetime) -> float:
        return LEFT + (when - start).total_seconds() / seconds * plot_width

    def y(price: float) -> float:
        return TOP + (high - price) / (high - low) * plot_height

    parts = [
        f'<svg class="chart" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
        f'aria-label="{escape(_("Price over time, {currency}", currency=currency or ""))}" '
        f'data-left="{LEFT}" data-right="{WIDTH - RIGHT}" data-top="{TOP}" '
        f'data-bottom="{bottom}">'
        '<defs><linearGradient id="pm-area" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" class="area-top"/><stop offset="1" class="area-bottom"/>'
        "</linearGradient></defs>"
    ]
    for step in range(_Y_TICKS + 1):
        value = low + (high - low) * step / _Y_TICKS
        top = y(value)
        parts.append(
            f'<line class="grid" x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{top:.1f}" y2="{top:.1f}"/>'
            f'<text class="axis" x="{LEFT - 10}" y="{top + 4:.1f}" text-anchor="end">'
            f"{value:,.0f}</text>"
        )
    same_day = start.date() == end.date()
    for step in range(_X_TICKS + 1):
        when = start + (end - start) * step / _X_TICKS
        if step not in (0, _X_TICKS) and same_day:
            continue
        anchor = "start" if step == 0 else "end" if step == _X_TICKS else "middle"
        label = f"{when:%H:%M}" if same_day else short_date(when)
        parts.append(
            f'<text class="axis" x="{x(when):.1f}" y="{HEIGHT - 10}" text-anchor="{anchor}">'
            f"{label}</text>"
        )

    steps = "".join(
        f"H{x(when):.1f}V{y(price):.1f}" for when, price in zip(times[1:], prices[1:], strict=True)
    )
    line = f"M{x(times[0]):.1f},{y(prices[0]):.1f}{steps}"
    parts.append(
        f'<path class="area" d="{line}H{x(end):.1f}V{bottom:.1f}H{x(start):.1f}Z"/>'
        f'<path class="price" d="{line}"/>'
    )

    for kind, reference in (("usual", usual), ("target", target)):
        if reference is None:
            continue
        top = y(float(reference))
        label = f"{_('Usual') if kind == 'usual' else _('Target')} {format_money(reference, None)}"
        parts.append(
            f'<line class="ref {kind}" x1="{LEFT}" x2="{WIDTH - RIGHT}" '
            f'y1="{top:.1f}" y2="{top:.1f}"/>'
            f'<text class="label {kind}" x="{WIDTH - RIGHT - 6}" y="{top - 7:.1f}" '
            f'text-anchor="end">{escape(label)}</text>'
        )

    for point, price in zip(points, prices, strict=True):
        checked = f"{point.observed_at:%Y-%m-%d %H:%M} UTC"
        amount = format_money(point.price, currency)
        parts.append(
            f'<circle class="dot" cx="{x(point.observed_at):.1f}" cy="{y(price):.1f}" r="5" '
            f'data-when="{escape(checked)}" data-price="{escape(amount)}">'
            f"<title>{escape(checked)}: {escape(amount)}</title></circle>"
        )
    parts.append(
        f'<circle class="last" cx="{x(end):.1f}" cy="{y(prices[-1]):.1f}" r="4.5"/>'
        f'<g class="cursor" aria-hidden="true"><line class="crosshair" y1="{TOP}" '
        f'y2="{bottom:.1f}"/><circle class="focus" r="6"/></g>'
    )
    parts.append("</svg>")
    # Every value in it is a number or escaped text.
    return Markup("".join(parts))  # noqa: S704


def sparkline(points: list[PricePoint]) -> Markup:
    """A tiny step line of recent prices for the product list. Colored by where it ended:
    lower than it started is good news."""
    if len(points) < 2:
        return Markup("")
    points = _price_changes(points)
    prices = [float(point.price) for point in points]
    start, end = points[0].observed_at, points[-1].observed_at
    seconds = max((end - start).total_seconds(), 1.0)
    low, high = min(prices), max(prices)
    span = (high - low) or 1.0
    pad = 3

    def x(when: datetime) -> float:
        return (when - start).total_seconds() / seconds * SPARK_WIDTH

    def y(price: float) -> float:
        if high == low:
            return SPARK_HEIGHT / 2
        return pad + (high - price) / span * (SPARK_HEIGHT - pad * 2)

    path = [f"M0,{y(prices[0]):.1f}"]
    for point, price in zip(points[1:], prices[1:], strict=True):
        path.append(f"H{x(point.observed_at):.1f}V{y(price):.1f}")
    trend = "down" if prices[-1] < prices[0] else "up" if prices[-1] > prices[0] else "flat"
    return Markup(  # noqa: S704 - only numbers
        f'<svg class="spark {trend}" viewBox="0 0 {SPARK_WIDTH} {SPARK_HEIGHT}" '
        f'preserveAspectRatio="none" aria-hidden="true">'
        f'<path d="{"".join(path)}"/></svg>'
    )


def _price_changes(points: list[PricePoint]) -> list[PricePoint]:
    """The checks that found a new price, and the latest one. The step line is the same as
    with every check, but a year of hourly checks is a few dozen dots instead of 8,760."""
    kept = price_changes(points)
    if kept[-1] is not points[-1]:
        kept.append(points[-1])
    return kept
