from decimal import Decimal

import pytest

from price_monitor.scraping.price_parser import parse_machine_price, parse_price
from price_monitor.services.products import InvalidInputError, parse_target_price


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("$1,299.00", "1299.00"),
        ("1.299,00 €", "1299.00"),
        ("1 299,50", "1299.50"),
        ("1\u00a0299,50", "1299.50"),  # no-break space
        ("$1,299", "1299.00"),
        ("1.299", "1299.00"),
        ("12,50", "12.50"),
        ("$0.99", "0.99"),
        ("MXN 15999", "15999.00"),
        ("1299.000", "1299.00"),
        ("$12,345,678.9", "12345678.90"),
        ("Ahora $999 o 12 MSI", "999.00"),
        ("Antes $1,999.00 Ahora $1,499.00", "1499.00"),
        ("Was $80 Now $60", "60.00"),
        ("-25% $1,499", "1499.00"),
        ("Oferta 30 % $2,100.00", "2100.00"),
    ],
)
def test_parse_price_reads_common_formats(text: str, expected: str) -> None:
    assert parse_price(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["", "Agotado", "$0.00", "Free"])
def test_parse_price_returns_none_without_a_positive_price(text: str) -> None:
    assert parse_price(text) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1299, "1299.00"),
        (1299.5, "1299.50"),
        ("1299.000", "1299.00"),  # "." is always decimal in structured data
        (" 49.9 ", "49.90"),
        ("$1,299.00", "1299.00"),  # formatted text where a number belongs
    ],
)
def test_parse_machine_price(value: object, expected: str) -> None:
    assert parse_machine_price(value) == Decimal(expected)


@pytest.mark.parametrize("value", [None, True, 0, -5, "0", "abc", {}, float("nan")])
def test_parse_machine_price_rejects_invalid_values(value: object) -> None:
    assert parse_machine_price(value) is None


@pytest.mark.parametrize(
    ("typed", "amount"),
    [
        ("1299.99", "1299.99"),
        ("1,299.99", "1299.99"),
        ("1.299,50", "1299.50"),
        ("12,50", "12.50"),
        ("150.000", "150000.00"),
        ("$ 99", "99.00"),
        ("1299.5", "1299.50"),
    ],
)
def test_typed_target_prices_follow_the_store_rules(typed, amount) -> None:
    assert parse_target_price(typed) == Decimal(amount)


@pytest.mark.parametrize("typed", ["1299.999", "abc", "1e5", "-5", "12,5,0"])
def test_ambiguous_or_odd_target_prices_are_refused(typed) -> None:
    with pytest.raises(InvalidInputError):
        parse_target_price(typed)
