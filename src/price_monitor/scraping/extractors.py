"""Finds the product price in an HTML page.

Strategies, in order: the product's own CSS selector, schema.org JSON-LD, Open Graph /
product meta tags, schema.org microdata, and the page layouts of a few big stores that publish
none of those (Amazon, Liverpool). Most large stores publish JSON-LD for search engines, so the
selector is only needed for sites that don't.
"""

import copy
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from decimal import Decimal
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag
from soupsieve import SelectorSyntaxError

from price_monitor.scraping.price_parser import parse_machine_price, parse_price

_PRODUCT_TYPES = frozenset({"Product", "IndividualProduct", "ProductModel"})
# "og:product:..." is not in the Open Graph spec, but Salesforce Commerce Cloud stores
# (El Palacio de Hierro and others) publish it.
_META_PRICE_PROPERTIES = ("product:price:amount", "og:price:amount", "og:product:price:amount")
_META_CURRENCY_PROPERTIES = (
    "product:price:currency",
    "og:price:currency",
    "og:product:price:currency",
)
# Store layouts without structured data, tried last. Each selector only exists on that store's
# product pages, and they are tried in order until one holds a price.
_STORE_LAYOUT_SELECTORS = (
    # Amazon: the buy box price. ".a-text-price" is the struck-through list price.
    "#corePrice_feature_div .a-price:not(.a-text-price) .a-offscreen",
    "#corePriceDisplay_desktop_feature_div .a-price:not(.a-text-price) .a-offscreen",
    "#corePrice_desktop .a-price:not(.a-text-price) .a-offscreen",
    "#tp_price_block_total_price_ww .a-offscreen",
    # Liverpool: the price next to the product's options ("<id>-configurator-price"); "min"
    # is the lowest of its variants. Carousels of other products use other attributes.
    '[data-testid$="-configurator-price"] [data-testid="min"]',
)
_MAX_TITLE_LENGTH = 200
# The product photo when the page has no structured data for it, tried in order.
_META_IMAGE_PROPERTIES = ("og:image:secure_url", "og:image")
_STORE_LAYOUT_IMAGES = (
    # Amazon: the main photo; data-old-hires is its large version.
    ("#landingImage", ("data-old-hires", "src")),
    ("#imgBlkFront", ("src",)),
)
_MAX_IMAGE_URL_LENGTH = 2000
# Struck-through old prices ("<del>$1,999</del> $1,499") are never the current price.
_STRUCK_TAGS = ("del", "s", "strike")


class PriceNotFoundError(Exception):
    pass


@dataclass(frozen=True)
class ExtractedPrice:
    price: Decimal
    currency: str | None
    source: str
    title: str | None = None
    # The product photo as the page writes it, which may be relative: see absolute_image_url.
    image: str | None = None


def extract_price(html: str, css_selector: str | None = None) -> ExtractedPrice:
    soup = BeautifulSoup(html, "html.parser")
    title = _extract_title(soup)
    image = _extract_image(soup)

    if css_selector:
        # An explicit selector is never silently replaced by a guess: if the site changed,
        # the user should know instead of tracking some other number on the page.
        found = _from_css_selector(soup, css_selector)
        if found is None:
            raise PriceNotFoundError(f"CSS selector {css_selector!r} matched no price")
        return replace(found, title=title, image=image)

    strategies: tuple[Callable[[BeautifulSoup], ExtractedPrice | None], ...] = (
        _from_json_ld,
        _from_meta_tags,
        _from_microdata,
        _from_store_layout,
    )
    for strategy in strategies:
        found = strategy(soup)
        if found is not None:
            return replace(found, title=found.title or title, image=found.image or image)
    raise PriceNotFoundError(
        "No price found in JSON-LD, meta tags or microdata; add the product with --selector"
    )


def _from_css_selector(soup: BeautifulSoup, selector: str) -> ExtractedPrice | None:
    try:
        element = soup.select_one(selector)
    except SelectorSyntaxError as exc:
        raise PriceNotFoundError(f"Invalid CSS selector {selector!r}") from exc
    if element is None:
        return None
    price = _element_price(element)
    if price is None:
        return None
    return ExtractedPrice(price=price, currency=None, source="css")


def _element_price(element: Tag) -> Decimal | None:
    content = element.get("content")
    if isinstance(content, str):
        return parse_machine_price(content)
    return parse_price(_current_price_text(element))


def _current_price_text(element: Tag) -> str:
    """The element's text without struck-through old prices, unless that is all there is."""
    if element.name in _STRUCK_TAGS:
        return element.get_text(" ", strip=True)
    trimmed = copy.copy(element)
    for struck in trimmed.find_all(_STRUCK_TAGS):
        struck.decompose()
    return trimmed.get_text(" ", strip=True) or element.get_text(" ", strip=True)


def _from_json_ld(soup: BeautifulSoup) -> ExtractedPrice | None:
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.get_text())
        except ValueError:
            continue
        for node in _iter_json_ld_nodes(data):
            if not _is_product(node):
                continue
            found = _first_priced_offer(node.get("offers"))
            if found is not None:
                name = node.get("name")
                return replace(
                    found,
                    title=_clean_title(name) if isinstance(name, str) else None,
                    image=_json_ld_image(node.get("image")),
                )
    return None


def _json_ld_image(value: object) -> str | None:
    """schema.org "image": a URL, an ImageObject, or a list of them (the first is the main one)."""
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, dict):
        value = value.get("url") or value.get("contentUrl")
    return _clean_image(value)


def _iter_json_ld_nodes(data: object) -> Iterator[dict]:
    # Only follows @graph and mainEntity: walking every nested object would also reach
    # "related products" blocks and report one of their prices instead.
    stack = [data]
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(reversed(item))
        elif isinstance(item, dict):
            yield item
            stack.extend(item[key] for key in ("@graph", "mainEntity") if key in item)


def _is_product(node: dict) -> bool:
    types = node.get("@type")
    type_list = types if isinstance(types, list) else [types]
    # Types may be written as "Product", "schema:Product" or "https://schema.org/Product".
    return any(
        isinstance(t, str) and t.rsplit("/", 1)[-1].rsplit(":", 1)[-1] in _PRODUCT_TYPES
        for t in type_list
    )


def _first_priced_offer(offers: object) -> ExtractedPrice | None:
    candidates = offers if isinstance(offers, list) else [offers]
    for offer in candidates:
        if not isinstance(offer, dict):
            continue
        specification = offer.get("priceSpecification")
        if isinstance(specification, list):
            specification = specification[0] if specification else None
        sources = [offer, specification] if isinstance(specification, dict) else [offer]
        for source in sources:
            # AggregateOffer (several sellers) exposes lowPrice; a plain Offer exposes price.
            price = parse_machine_price(source.get("price")) or parse_machine_price(
                source.get("lowPrice")
            )
            if price is not None:
                currency = source.get("priceCurrency") or offer.get("priceCurrency")
                return ExtractedPrice(
                    price=price, currency=_clean_currency(currency), source="json-ld"
                )
    return None


def _from_meta_tags(soup: BeautifulSoup) -> ExtractedPrice | None:
    for prop in _META_PRICE_PROPERTIES:
        price = parse_machine_price(_meta_content(soup, prop))
        if price is not None:
            return ExtractedPrice(price=price, currency=_meta_currency(soup), source="meta")
    return None


def _meta_currency(soup: BeautifulSoup) -> str | None:
    for prop in _META_CURRENCY_PROPERTIES:
        currency = _clean_currency(_meta_content(soup, prop))
        if currency:
            return currency
    return None


def _meta_content(soup: BeautifulSoup, prop: str) -> str | None:
    tag = soup.find("meta", attrs={"property": prop})
    content = tag.get("content") if isinstance(tag, Tag) else None
    return content if isinstance(content, str) else None


def _from_microdata(soup: BeautifulSoup) -> ExtractedPrice | None:
    """The price of the page's main Product item. Without Product items, a price is only
    trusted when every itemprop="price" on the page agrees: on most pages extra ones belong
    to related products, and guessing would track the wrong one."""
    # An AggregateOffer (several sellers or variants) has lowPrice instead of price.
    price_elements = soup.select('[itemprop="price"]') or soup.select('[itemprop="lowPrice"]')
    main = _main_product_scope(soup)
    if main is not None:
        owned = [e for e in price_elements if _product_scope_of(e) is main]
        prices = [p for p in map(_element_price, owned) if p is not None][:1]
    else:
        prices = list(dict.fromkeys(p for p in map(_element_price, price_elements) if p))
    if len(prices) != 1:
        return None
    currency_elements = [
        e
        for e in soup.select('[itemprop="priceCurrency"]')
        if main is None or _product_scope_of(e) is main
    ]
    currency = None
    if currency_elements:
        element = currency_elements[0]
        currency = _clean_currency(element.get("content") or element.get_text(strip=True))
    return ExtractedPrice(price=prices[0], currency=currency, source="microdata")


def _from_store_layout(soup: BeautifulSoup) -> ExtractedPrice | None:
    for selector in _STORE_LAYOUT_SELECTORS:
        for element in soup.select(selector):
            price = _element_price(element)
            if price is not None:
                return ExtractedPrice(price=price, currency=None, source="store-layout")
    return None


def _is_product_scope(element: Tag) -> bool:
    item_type = element.get("itemtype")
    return (
        element.has_attr("itemscope")
        and isinstance(item_type, str)
        and any(t.rstrip("/").rsplit("/", 1)[-1] in _PRODUCT_TYPES for t in item_type.split())
    )


def _product_scope_of(element: Tag) -> Tag | None:
    """The nearest enclosing Product item; nested ones are related or similar products."""
    for parent in element.parents:
        if _is_product_scope(parent):
            return parent
    return None


def _main_product_scope(soup: BeautifulSoup) -> Tag | None:
    for element in soup.select("[itemscope][itemtype]"):
        if _is_product_scope(element) and _product_scope_of(element) is None:
            return element
    return None


def _extract_title(soup: BeautifulSoup) -> str | None:
    og_title = _meta_content(soup, "og:title")
    if og_title:
        return _clean_title(og_title)
    for element in (soup.find("h1"), soup.title):
        if isinstance(element, Tag) and element.get_text(strip=True):
            return _clean_title(element.get_text(" ", strip=True))
    return None


def _extract_image(soup: BeautifulSoup) -> str | None:
    for prop in _META_IMAGE_PROPERTIES:
        image = _clean_image(_meta_content(soup, prop))
        if image:
            return image
    main = _main_product_scope(soup)
    for element in (main or soup).select('[itemprop="image"]'):
        if main is not None and _product_scope_of(element) is not main:
            continue  # the photo of a related product
        image = _clean_image(element.get("content") or element.get("src") or element.get("href"))
        if image:
            return image
    for selector, attributes in _STORE_LAYOUT_IMAGES:
        photo = soup.select_one(selector)
        if photo is None:
            continue
        for attribute in attributes:
            image = _clean_image(photo.get(attribute))
            if image:
                return image
    return None


def _clean_image(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    image = value.strip()
    # Inline "data:" placeholders are no photo anyone can open from a Telegram message.
    if not image or image.startswith("data:") or len(image) > _MAX_IMAGE_URL_LENGTH:
        return None
    return image


def absolute_image_url(page_url: str, image: str | None) -> str | None:
    """The photo's full http(s) address, resolved against the product page's URL."""
    if not image:
        return None
    absolute = urljoin(page_url, image)
    scheme = urlsplit(absolute).scheme
    if scheme not in ("http", "https") or len(absolute) > _MAX_IMAGE_URL_LENGTH:
        return None
    return absolute


def _clean_title(text: str) -> str | None:
    cleaned = " ".join(text.split())
    return cleaned[:_MAX_TITLE_LENGTH] or None


def _clean_currency(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    code = value.strip().upper()
    return code if len(code) == 3 and code.isalpha() else None
