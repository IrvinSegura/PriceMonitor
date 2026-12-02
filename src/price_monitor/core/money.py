"""Money handling: exact Decimal amounts, integer cents for storage, and display format."""

from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
_CENTS_PER_UNIT = Decimal(100)

# No real product costs more. Anything above is a scraping or typing mistake, and it would
# also overflow a 64-bit cents column (and abort the whole round with it).
MAX_PRICE = Decimal("1000000000000")  # 10^12 units


def is_plausible_price(amount: Decimal) -> bool:
    return amount.is_finite() and Decimal(0) < amount <= MAX_PRICE


def to_cents(amount: Decimal) -> int:
    if not is_plausible_price(amount):
        raise ValueError(f"{amount} is not a storable price")
    return int((amount * _CENTS_PER_UNIT).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def from_cents(cents: int) -> Decimal:
    return (Decimal(cents) / _CENTS_PER_UNIT).quantize(CENT)


def same_currency(a: str | None, b: str | None) -> bool:
    """Whether two prices can be compared. An unknown currency (None) matches any: most pages
    that omit it never change currency, and refusing to compare would disable every alert."""
    return a is None or b is None or a == b


def format_money(amount: Decimal, currency: str | None) -> str:
    # No currency symbol: "$" means different currencies, and many pages publish no currency at all.
    formatted = f"{amount:,.2f}"
    return f"{formatted} {currency}" if currency else formatted
