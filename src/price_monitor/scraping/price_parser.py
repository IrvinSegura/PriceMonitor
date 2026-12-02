"""Turns price text ("$1,299.00", "1.299,00 EUR", 1299) into Decimal amounts."""

import re
from decimal import Decimal, InvalidOperation

from price_monitor.core.money import CENT, is_plausible_price

# Either a number with thousand groups (1,299 / 1.299 / 1 299) or a plain run of digits, both
# optionally followed by a 1-2 digit decimal part. The (?!\d) guards stop "1299.000" from being
# read as "1299.00" and force the longest sensible number. Thousands may also be separated by a
# no-break space (U+00A0) or a narrow no-break space (U+202F), as French and Spanish locales do.
_PRICE_TOKEN = re.compile(
    r"\d{1,3}(?:[ \u00a0\u202f.,']\d{3})+(?:[.,]\d{1,2})?(?!\d)"
    r"|\d+(?:[.,]\d{1,2})?(?!\d)"
)
_DECIMAL_SUFFIX = re.compile(r"[.,](\d{1,2})$")
# "-25%" next to a price is the discount, not the price.
_PERCENT_AFTER = re.compile(r"\s*%")
# "Antes $1,999 Ahora $1,499": the price after the last of these words is the current one.
_CURRENT_PRICE_MARKER = re.compile(
    r"\b(?:ahora|now|hoy|oferta|precio final|sale price|our price)\b", re.IGNORECASE
)


def parse_price(text: str) -> Decimal | None:
    """Reads the current price in human-formatted text, guessing the decimal separator.

    A separator followed by exactly three digits is treated as a thousands separator, so
    "1,299" and "1.299" are both 1299 while "12,50" is 12.50. Percentages are skipped, and
    after words like "ahora" / "now" the number that follows them wins over earlier ones.
    """
    markers = list(_CURRENT_PRICE_MARKER.finditer(text))
    if markers:
        after_marker = _first_price(text, markers[-1].end())
        if after_marker is not None:
            return after_marker
    return _first_price(text, 0)


def parse_amount(text: str) -> Decimal | None:
    """Reads an amount someone typed ("1299.99", "1,299.99", "1.299,99", "$150.000") with the
    same separator rules as `parse_price`, or None when the text is not exactly one amount.
    Not checked for plausibility: the caller explains what is wrong with it."""
    cleaned = text.strip().removeprefix("$").strip()
    if not _PRICE_TOKEN.fullmatch(cleaned):
        return None
    decimal_suffix = _DECIMAL_SUFFIX.search(cleaned)
    if decimal_suffix:
        integer_digits = re.sub(r"\D", "", cleaned[: decimal_suffix.start()])
        fraction = decimal_suffix.group(1)
    else:
        integer_digits, fraction = re.sub(r"\D", "", cleaned), "0"
    return Decimal(f"{integer_digits}.{fraction}").quantize(CENT)


def _first_price(text: str, start: int) -> Decimal | None:
    for match in _PRICE_TOKEN.finditer(text, start):
        if _PERCENT_AFTER.match(text, match.end()):
            continue
        price = _token_to_decimal(match.group())
        if price is not None:
            return price
    return None


def _token_to_decimal(token: str) -> Decimal | None:
    amount = parse_amount(token)
    return None if amount is None else _positive(amount)


def parse_machine_price(value: object) -> Decimal | None:
    """Reads a price from structured data (JSON-LD, meta tags), where "." is the decimal point."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return _positive(Decimal(str(value)))
    if isinstance(value, str):
        try:
            return _positive(Decimal(value.strip()))
        except InvalidOperation:
            # Some sites put formatted text ("$1,299") where a number belongs.
            return parse_price(value)
    return None


def _positive(amount: Decimal) -> Decimal | None:
    # Zero is usually a placeholder ("price on request"), never a real price to track; absurd
    # amounts (a product ID or a phone number read as a price) are not prices either.
    if not is_plausible_price(amount):
        return None
    return amount.quantize(CENT)
