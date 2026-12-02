"""Real products from the stores in the README's "Tested stores", to fill a new dashboard with
live prices.

Each page is read like `add` does, so the names and prices are the stores' own. A page that
fails today (a store changed it, or blocks the request) is reported and skipped; running the
seeder again only adds what is missing.
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from price_monitor.scraping.extractors import PriceNotFoundError
from price_monitor.scraping.fetcher import FetchError
from price_monitor.scraping.scraper import PageSource
from price_monitor.services.products import AddedProduct, add_product
from price_monitor.storage.repository import DuplicateProductError


@dataclass(frozen=True)
class RealProduct:
    store: str
    url: str


# Product pages checked on 2026-11-17, one per store that works (see "Tested stores").
REAL_PRODUCTS = (
    RealProduct("Amazon México", "https://www.amazon.com.mx/dp/B09B8V1LZ3"),
    RealProduct(
        "Cyberpuerta",
        "https://www.cyberpuerta.mx/Computo-Hardware/Monitores/Monitores/"
        "Monitor-Gamer-LG-27U411B-LCD-IPS-27-1920x1080-Full-HD-FreeSync-144Hz-HDMI-Negro.html",
    ),
    RealProduct(
        "El Palacio de Hierro",
        "https://www.elpalaciodehierro.com/"
        "amazon-bocina-amazon-smart-echo-dot-con-reloj-5ta-generacion-2022-blanca-42863892.html",
    ),
    RealProduct(
        "Home Depot México",
        "https://www.homedepot.com.mx/p/steren-bocina-bluetooth-tws-boom-box-300-w-pmpo-boom-140-215252",
    ),
    RealProduct("LG México", "https://www.lg.com/mx/monitores/monitores-full-hd-qhd/27u421a-b"),
    RealProduct(
        "Sears México",
        "https://www.sears.com.mx/producto/332699/bocina-bluetooth-boombox-tws-350-w-pmpo-roja-boom-130ro",
    ),
)


@dataclass(frozen=True)
class SeedResult:
    product: RealProduct
    added: AddedProduct | None = None
    already_tracked: bool = False
    problem: str | None = None


async def seed_real_products(
    sessions: sessionmaker[Session],
    source: PageSource,
    *,
    user_id: int,
    products: tuple[RealProduct, ...] = REAL_PRODUCTS,
) -> list[SeedResult]:
    """Tracks each product for the account, one page at a time to stay polite to the stores."""
    results = []
    for product in products:
        try:
            added = await add_product(sessions, source, user_id=user_id, url=product.url)
        except DuplicateProductError:
            results.append(SeedResult(product, already_tracked=True))
        except (FetchError, PriceNotFoundError) as exc:
            results.append(SeedResult(product, problem=str(exc) or type(exc).__name__))
        else:
            results.append(SeedResult(product, added=added))
    return results
