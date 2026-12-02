"""The reports' product photos: fetched safely from the stores and shrunk to thumbnails."""

from __future__ import annotations

from io import BytesIO

import httpx
from PIL import Image

from price_monitor.config import Settings
from price_monitor.scraping.addresses import PublicAddressGuard
from price_monitor.web.exports.photos import (
    THUMBNAIL_PIXELS,
    PhotoSource,
    photo_fetcher,
    thumbnail,
)

PAGE = "https://www.store.example/p/1?ref=ads"


def picture(size: tuple[int, int], mode: str = "RGB", kind: str = "PNG") -> bytes:
    out = BytesIO()
    Image.new(mode, size, "teal" if mode == "RGB" else (0, 128, 128, 0)).save(out, kind)
    return out.getvalue()


async def resolve(host: str, _port: int) -> list[str]:
    return ["10.0.0.5"] if host == "intranet.example" else ["93.184.215.14"]


def fetcher(handler, **settings):
    return photo_fetcher(
        Settings(**settings),
        transport=httpx.MockTransport(handler),
        address_guard=PublicAddressGuard(resolve=resolve),
    )


def test_photos_shrink_to_small_jpegs() -> None:
    small = Image.open(BytesIO(thumbnail(picture((1200, 600))) or b""))

    assert small.format == "JPEG"
    assert small.size == (THUMBNAIL_PIXELS, THUMBNAIL_PIXELS // 2)


def test_see_through_photos_get_a_white_background() -> None:
    small = Image.open(BytesIO(thumbnail(picture((50, 50), mode="RGBA")) or b""))

    red, green, blue = small.convert("RGB").getpixel((25, 25))
    assert min(red, green, blue) > 240


def test_anything_but_a_picture_is_no_photo() -> None:
    assert thumbnail(b"<html>not a picture</html>") is None
    assert thumbnail(picture((10, 10))[:40]) is None


async def test_fetches_each_photo_and_skips_the_ones_that_fail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/gone.jpg":
            return httpx.Response(404)
        if request.url.path == "/page.jpg":
            return httpx.Response(200, text="<html></html>")
        return httpx.Response(200, content=picture((300, 300), kind="JPEG"))

    photos = await fetcher(handler)(
        {
            1: PhotoSource("https://cdn.store.example/1.jpg", PAGE),
            2: PhotoSource("https://cdn.store.example/gone.jpg", PAGE),
            3: PhotoSource("https://cdn.store.example/page.jpg", PAGE),
        }
    )

    assert list(photos) == [1]
    assert Image.open(BytesIO(photos[1])).size == (THUMBNAIL_PIXELS, THUMBNAIL_PIXELS)


async def test_private_addresses_are_never_fetched() -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if request.url.host == "cdn.store.example":
            return httpx.Response(302, headers={"Location": "http://intranet.example/x.jpg"})
        return httpx.Response(200, content=picture((10, 10)))

    photos = await fetcher(handler)(
        {
            1: PhotoSource("http://intranet.example/a.jpg", PAGE),
            2: PhotoSource("https://cdn.store.example/b.jpg", PAGE),
        }
    )

    assert photos == {}
    assert asked == ["https://cdn.store.example/b.jpg"]


async def test_asks_like_a_browser_on_the_store_page() -> None:
    # Some stores refuse photo requests that do not come from one of their own pages.
    seen: list[httpx.Headers] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers)
        return httpx.Response(200, content=picture((10, 10)))

    await fetcher(handler)({1: PhotoSource("https://cdn.store.example/1.jpg", PAGE)})

    assert seen[0]["Referer"] == "https://www.store.example/"
    assert seen[0]["Accept"].startswith("image/avif")


async def test_no_photos_means_no_requests() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("nothing should be fetched")

    assert await fetcher(handler)({}) == {}
