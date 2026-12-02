"""How products, prices and verdicts read on the dashboard's pages."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import NamedTuple
from urllib.parse import urlsplit

from price_monitor.core.insights import InsightRules, PriceAssessment, PriceVerdict
from price_monitor.core.money import format_money
from price_monitor.services.reports import AlertView, ProductReport
from price_monitor.web.i18n import gettext as _

PERIODS = {
    "30": ("30 days", 30),
    "90": ("90 days", 90),
    "365": ("1 year", 365),
    "all": ("All", None),
}
DEFAULT_PERIOD = "90"

REASON_LABELS = {
    "target_reached": "Target reached",
    "price_drop": "Price drop",
    "lowest_ever": "Lowest ever",
    "fake_discount": "Fake discount",
}


class AdminSection(NamedTuple):
    """A sub-tab under "Admin" in the sidebar."""

    slug: str  # the dashboard's page: /admin/<slug>
    sqladmin: str  # the same records in SQLAdmin: its model's name in kebab case
    label: str
    icon: str


ADMIN_SECTIONS = (
    AdminSection("users", "user", "Users", "users"),
    AdminSection("products", "product", "All products", "package"),
    AdminSection("subscriptions", "subscription", "Subscriptions", "bell"),
    AdminSection("alerts", "alert", "Alerts", "send"),
    AdminSection("invites", "invite", "Invites", "ticket"),
)


def is_sqladmin_path(path: str) -> bool:
    """SQLAdmin's pages under /admin, as opposed to the dashboard's own admin sections."""
    if path != "/admin" and not path.startswith("/admin/"):
        return False
    own = (f"/admin/{section.slug}" for section in ADMIN_SECTIONS)
    return not any(path == page or path.startswith(page + "/") for page in own)


@dataclass(frozen=True)
class VerdictView:
    kind: str  # success | warning | info | error
    icon: str
    label: str


VERDICTS = {
    PriceVerdict.REAL_DISCOUNT: VerdictView("success", "✅", "Real discount"),
    PriceVerdict.FAKE_DISCOUNT: VerdictView("warning", "⚠️", "Fake discount"),
    PriceVerdict.NORMAL: VerdictView("info", "\N{HEAVY MINUS SIGN}", "Usual price"),
    PriceVerdict.INSUFFICIENT_HISTORY: VerdictView("info", "⏳", "Learning prices"),
    PriceVerdict.SUSPICIOUS: VerdictView("error", "❗", "Suspicious price"),
}


def money(amount: Decimal | None, currency: str | None = None) -> str:
    return "-" if amount is None else format_money(amount, currency)


def versus_usual(assessment: PriceAssessment | None) -> str:
    if assessment is None or assessment.percent_below_reference is None:
        return "-"
    change = -assessment.percent_below_reference
    return f"{change:+}%" if change else "0.0%"


def verdict_label(assessment: PriceAssessment | None) -> str:
    if assessment is None:
        return "-"
    view = VERDICTS[assessment.verdict]
    return f"{view.icon} {_(view.label)}"


def verdict_text(assessment: PriceAssessment, currency: str | None, rules: InsightRules) -> str:
    usual = money(assessment.reference_price, currency)
    match assessment.verdict:
        case PriceVerdict.REAL_DISCOUNT:
            return _(
                "{percent}% below its usual price of {usual}.",
                percent=assessment.percent_below_reference,
                usual=usual,
            )
        case PriceVerdict.FAKE_DISCOUNT:
            peak = money(assessment.recent_peak, currency)
            when = f"{assessment.recent_peak_on:%Y-%m-%d}" if assessment.recent_peak_on else "-"
            return _(
                "The store raised it to {peak} on {when} and it is now back near its usual "
                '{usual}. The "discount" only undoes that increase.',
                peak=peak,
                when=when,
                usual=usual,
            )
        case PriceVerdict.NORMAL:
            return _(
                "Around its usual price of {usual} ({change}).",
                usual=usual,
                change=versus_usual(assessment),
            )
        case PriceVerdict.INSUFFICIENT_HISTORY:
            return _(
                "It takes {days} days of history to learn the usual price. Until then, alerts "
                "compare only with the previous check.",
                days=rules.min_history_days,
            )
        case PriceVerdict.SUSPICIOUS:
            if (assessment.percent_below_reference or 0) > 0:
                return _("Far below its usual {usual}; probably a scraping error.", usual=usual)
            return _("Far above its usual {usual}; probably a scraping error.", usual=usual)
    return ""


def status(report: ProductReport) -> str:
    if not report.is_active:
        return _("Paused")
    return _("Failing") if report.last_error else _("OK")


def delivery(alert: AlertView) -> str:
    if alert.delivered:
        return "yes"
    return "gave up" if alert.gave_up else "pending"


def reasons(alert: AlertView) -> str:
    return ", ".join(_(REASON_LABELS.get(reason, reason)) for reason in alert.reasons)


# How each verdict and status looks as a badge: success | warning | info | error | neutral.
VERDICT_BADGES = {
    PriceVerdict.REAL_DISCOUNT: "success",
    PriceVerdict.FAKE_DISCOUNT: "warning",
    PriceVerdict.NORMAL: "neutral",
    PriceVerdict.INSUFFICIENT_HISTORY: "info",
    PriceVerdict.SUSPICIOUS: "error",
}


def verdict_badge(assessment: PriceAssessment | None) -> str:
    return "neutral" if assessment is None else VERDICT_BADGES[assessment.verdict]


def status_badge(report: ProductReport) -> str:
    if not report.is_active:
        return "neutral"
    return "error" if report.last_error else "success"


def change_kind(assessment: PriceAssessment | None) -> str:
    """Cheaper than usual is good news (`down`), dearer is `up`."""
    if assessment is None or not assessment.percent_below_reference:
        return "flat"
    return "down" if assessment.percent_below_reference > 0 else "up"


def host(url: str) -> str:
    """The store's address without the scheme or www, e.g. store.example."""
    netloc = urlsplit(url).netloc
    return netloc.removeprefix("www.") or url


@dataclass(frozen=True)
class StoreShortcut:
    name: str  # store.example
    url: str  # https://www.store.example/


def store_shortcuts(urls: Iterable[str], *, limit: int = 8) -> list[StoreShortcut]:
    """The home page of each store the person already tracks a product in, most used first,
    to open in the add page's store window."""
    homes: Counter[str] = Counter()
    for url in urls:
        parts = urlsplit(url)
        if parts.scheme in ("http", "https") and parts.netloc:
            homes[f"{parts.scheme}://{parts.netloc}/"] += 1
    return [StoreShortcut(name=host(home), url=home) for home, _ in homes.most_common(limit)]


# The name the add page gives the store tab it opens (STORE_TAB in app.js).
STORE_TAB = "price-monitor-store"
# What the add page tells the store tab once a waiting store window took its link (TAKEN in app.js).
TAKEN = "price-monitor-taken"


def bookmarklet(origin: str) -> str:
    """A bookmark that, clicked on a store's product page, opens the add form with that page's
    address filled in. It only opens a page here, so no store's security policy can stop it.

    The form page hands the link to an add page waiting in its store window, if there is one.
    In the store tab that window opened, the bookmark goes to the form in that same tab;
    anywhere else it opens a new one, and closes the store's tab only once the link was taken
    (browsers ignore that for tabs a person opened with history behind them)."""
    o = json.dumps(origin)
    tab = json.dumps(STORE_TAB)
    taken = json.dumps(TAKEN)
    return (
        f'javascript:(function(){{var o={o},u=o+"/add?url="+encodeURIComponent(location.href);'
        f"if(window.name==={tab}){{location.href=u;return}}"
        f'addEventListener("message",function(e){{if(e.origin===o&&e.data==={taken})close()}});'
        f"window.open(u)}})()"
    )


@dataclass(frozen=True)
class OverviewStats:
    tracked: int
    real_discounts: int
    at_target: int
    failing: int


def overview_stats(reports: list[ProductReport]) -> OverviewStats:
    return OverviewStats(
        tracked=len(reports),
        real_discounts=sum(
            1
            for r in reports
            if r.assessment and r.assessment.verdict is PriceVerdict.REAL_DISCOUNT
        ),
        at_target=sum(
            1
            for r in reports
            if r.target_price is not None
            and r.current_price is not None
            and r.current_price <= r.target_price
        ),
        failing=sum(1 for r in reports if r.is_active and r.last_error),
    )


def initials(name: str) -> str:
    words = [word for word in name.replace(".", " ").split() if word[:1].isalnum()]
    return "".join(word[0] for word in words[:2]).upper() or "?"
