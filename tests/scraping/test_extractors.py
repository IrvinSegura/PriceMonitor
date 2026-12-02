import json
from decimal import Decimal

import pytest

from price_monitor.scraping.extractors import (
    PriceNotFoundError,
    absolute_image_url,
    extract_price,
)


def page(head: str = "", body: str = "") -> str:
    return f"<html><head><title>Store page</title>{head}</head><body>{body}</body></html>"


def json_ld(data: object) -> str:
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def test_reads_json_ld_product_offer() -> None:
    html = page(
        json_ld(
            {
                "@context": "https://schema.org",
                "@type": "Product",
                "name": "Audífonos X100",
                "offers": {"@type": "Offer", "price": "1299.00", "priceCurrency": "mxn"},
            }
        )
    )

    result = extract_price(html)

    assert result.price == Decimal("1299.00")
    assert result.currency == "MXN"
    assert result.source == "json-ld"
    assert result.title == "Audífonos X100"


def test_reads_product_inside_graph_and_aggregate_offer() -> None:
    html = page(
        json_ld(
            {
                "@graph": [
                    {"@type": "BreadcrumbList", "itemListElement": []},
                    {
                        "@type": ["schema:Product"],
                        "offers": {
                            "@type": "AggregateOffer",
                            "lowPrice": 899,
                            "priceCurrency": "USD",
                        },
                    },
                ]
            }
        )
    )

    result = extract_price(html)

    assert result.price == Decimal("899.00")
    assert result.currency == "USD"


def test_reads_price_from_price_specification() -> None:
    html = page(
        json_ld(
            {
                "@type": "Product",
                "offers": [
                    {"@type": "Offer", "priceSpecification": {"price": 450, "priceCurrency": "EUR"}}
                ],
            }
        )
    )

    assert extract_price(html).price == Decimal("450.00")


def test_skips_broken_json_ld_and_ignores_related_products() -> None:
    html = page(
        '<script type="application/ld+json">{not json</script>'
        + json_ld(
            {
                "@type": "WebPage",
                "relatedLink": {"@type": "Product", "offers": {"price": 1}},
            }
        ),
        '<meta property="product:price:amount" content="250.00">',
    )

    result = extract_price(html)

    assert result.price == Decimal("250.00")
    assert result.source == "meta"


def test_reads_meta_tags_with_currency() -> None:
    html = page(
        '<meta property="og:title" content="Silla gamer">'
        '<meta property="product:price:amount" content="3499.90">'
        '<meta property="product:price:currency" content="MXN">'
    )

    result = extract_price(html)

    assert (result.price, result.currency, result.title) == (
        Decimal("3499.90"),
        "MXN",
        "Silla gamer",
    )


def test_reads_microdata_text() -> None:
    html = page(
        body='<div itemscope><span itemprop="price">$1,050.00</span>'
        '<meta itemprop="priceCurrency" content="MXN"></div>'
    )

    result = extract_price(html)

    assert (result.price, result.currency, result.source) == (
        Decimal("1050.00"),
        "MXN",
        "microdata",
    )


def test_microdata_reads_the_main_product_not_related_ones() -> None:
    html = page(
        body='<div itemscope itemtype="https://schema.org/Product"><h1>Phone</h1>'
        '<div itemprop="isRelatedTo" itemscope itemtype="https://schema.org/Product">'
        '<span itemprop="price" content="49.00"></span>'
        '<meta itemprop="priceCurrency" content="USD"></div>'
        '<div itemprop="offers" itemscope itemtype="https://schema.org/Offer">'
        '<span itemprop="price" content="8999.00"></span>'
        '<meta itemprop="priceCurrency" content="MXN"></div></div>'
    )

    result = extract_price(html)

    assert (result.price, result.currency) == (Decimal("8999.00"), "MXN")


def test_microdata_prices_that_disagree_are_not_guessed() -> None:
    html = page(
        body='<div class="related"><span itemprop="price" content="49.00"></span></div>'
        '<div><span itemprop="price" content="8999.00"></span></div>'
    )

    with pytest.raises(PriceNotFoundError):
        extract_price(html)


def test_struck_through_old_price_is_skipped() -> None:
    html = page(body='<div class="price"><del>$1,999.00</del> <b>$1,499.00</b></div>')

    assert extract_price(html, "div.price").price == Decimal("1499.00")
    assert extract_price(html, "div.price del").price == Decimal("1999.00")


def test_css_selector_wins_over_structured_data() -> None:
    html = page(
        json_ld({"@type": "Product", "offers": {"price": 999}}),
        '<h1>Monitor 27"</h1><span class="price-now">$1,234.56</span>',
    )

    result = extract_price(html, "span.price-now")

    assert (result.price, result.source, result.title) == (Decimal("1234.56"), "css", 'Monitor 27"')


def test_css_selector_that_no_longer_matches_is_an_error() -> None:
    html = page(json_ld({"@type": "Product", "offers": {"price": 999}}))

    with pytest.raises(PriceNotFoundError, match="matched no price"):
        extract_price(html, "span.price-now")


def test_invalid_css_selector_is_an_error() -> None:
    with pytest.raises(PriceNotFoundError, match="Invalid CSS selector"):
        extract_price(page(), "span[[")


def test_reads_og_product_meta_tags() -> None:
    # El Palacio de Hierro (Salesforce Commerce Cloud) uses these non-standard names.
    html = page(
        '<meta property="og:product:price:amount" content="1549.00">'
        '<meta property="og:product:price:currency" content="MXN">'
    )

    result = extract_price(html)

    assert result.price == Decimal("1549.00")
    assert result.currency == "MXN"
    assert result.source == "meta"


def test_microdata_aggregate_offer_uses_low_price() -> None:
    html = page(
        body='<div itemscope itemtype="https://schema.org/Product"><h1 itemprop="name">Bocina</h1>'
        '<div itemprop="offers" itemscope itemtype="http://schema.org/AggregateOffer">'
        '<meta itemprop="priceCurrency" content="MXN">'
        '<meta itemprop="lowPrice" content="1549.00">'
        '<meta itemprop="highPrice" content="1899.00"></div></div>'
    )

    result = extract_price(html)

    assert result.price == Decimal("1549.00")
    assert result.currency == "MXN"
    assert result.source == "microdata"


def test_reads_amazon_buy_box_not_the_list_price() -> None:
    html = page(
        body='<div id="corePriceDisplay_desktop_feature_div">'
        '<span class="a-price priceToPay"><span class="a-offscreen"></span>'
        '<span aria-hidden="true">$899</span></span>'
        '<span class="a-price a-text-price"><span class="a-offscreen">$1,699.00</span></span>'
        "</div>"
        '<div id="corePrice_feature_div"><span class="a-price">'
        '<span class="a-offscreen">$899.00</span></span></div>'
    )

    result = extract_price(html)

    assert result.price == Decimal("899.00")
    assert result.source == "store-layout"


def test_reads_liverpools_price_not_the_carousels() -> None:
    # Trimmed from a real product page, which has no structured data for its price.
    html = page(
        body='<div data-carousel-product-discount-price="7499.00-8100.00">'
        "<span>$<!-- -->7,499</span></div>"
        '<div class="flex-row items-center" data-testid="1209801538-configurator-price">'
        '<span class="text-heading-2xl"><span data-testid="min"> <span>$<!-- -->5,499</span>'
        '<span class="align-super text-caption">.00</span></span></span></div>'
    )

    result = extract_price(html)

    assert result.price == Decimal("5499.00")
    assert result.source == "store-layout"


def test_store_layout_skips_empty_and_list_prices() -> None:
    html = page(
        body='<div id="corePriceDisplay_desktop_feature_div">'
        '<span class="a-price"><span class="a-offscreen"></span></span>'
        '<span class="a-price a-text-price"><span class="a-offscreen">$1,699.00</span></span>'
        '<span class="a-price"><span class="a-offscreen">$949.00</span></span></div>'
    )

    assert extract_price(html).price == Decimal("949.00")


def test_page_without_price_is_an_error() -> None:
    with pytest.raises(PriceNotFoundError):
        extract_price(page(body="<p>Out of stock</p>"))


# The product photo


@pytest.mark.parametrize(
    "image",
    [
        "https://cdn.store.example/x100.jpg",
        ["https://cdn.store.example/x100.jpg", "https://cdn.store.example/x100-back.jpg"],
        {"@type": "ImageObject", "url": "https://cdn.store.example/x100.jpg"},
    ],
)
def test_reads_the_photo_from_json_ld(image: object) -> None:
    html = page(
        '<meta property="og:image" content="https://cdn.store.example/banner.jpg">'
        + json_ld({"@type": "Product", "image": image, "offers": {"price": "10"}})
    )

    assert extract_price(html).image == "https://cdn.store.example/x100.jpg"


def test_falls_back_to_the_open_graph_photo() -> None:
    html = page(
        '<meta property="og:image" content="https://cdn.store.example/x100.jpg">'
        '<meta property="product:price:amount" content="10">'
    )

    assert extract_price(html).image == "https://cdn.store.example/x100.jpg"


def test_microdata_photo_is_the_main_products_not_a_related_ones() -> None:
    html = page(
        body='<div itemscope itemtype="https://schema.org/Product">'
        '<span itemprop="price" content="10"></span>'
        '<div itemscope itemtype="https://schema.org/Product">'
        '<img itemprop="image" src="/related.jpg"></div>'
        '<img itemprop="image" src="/main.jpg"></div>'
    )

    assert extract_price(html).image == "/main.jpg"


def test_reads_amazons_large_photo() -> None:
    html = page(
        body='<img id="landingImage" src="https://m.media-amazon.com/small.jpg" '
        'data-old-hires="https://m.media-amazon.com/large.jpg">'
        '<div id="corePrice_feature_div"><span class="a-price">'
        '<span class="a-offscreen">$899.00</span></span></div>'
    )

    assert extract_price(html).image == "https://m.media-amazon.com/large.jpg"


def test_inline_placeholders_are_no_photo() -> None:
    html = page(
        '<meta property="og:image" content="data:image/gif;base64,R0lGODlhAQABAAAAACw=">'
        + json_ld({"@type": "Product", "offers": {"price": "10"}})
    )

    assert extract_price(html).image is None


def test_photos_are_resolved_against_the_page() -> None:
    page_url = "https://store.example/p/1"

    assert absolute_image_url(page_url, "/img/1.jpg") == "https://store.example/img/1.jpg"
    assert absolute_image_url(page_url, "//cdn.example/1.jpg") == "https://cdn.example/1.jpg"
    assert absolute_image_url(page_url, "javascript:alert(1)") is None
    assert absolute_image_url(page_url, None) is None
