"""Product photos for the reports: fetched from the stores and shrunk to small thumbnails.

A photo that cannot be fetched or read is left out; it never stops a report."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from io import BytesIO
from typing import NamedTuple

import httpx
from PIL import Image, ImageOps

from price_monitor.config import Settings
from price_monitor.scraping.addresses import PublicAddressGuard, pinned_transport
from price_monitor.web.exports.data import ProductLine

logger = logging.getLogger(__name__)

# Longest side of a thumbnail, in pixels: sharp at the size the reports print it.
THUMBNAIL_PIXELS = 160
_MAX_BYTES = 5_000_000
_MAX_REDIRECTS = 5
_AT_ONCE = 6
_FORMATS = ("JPEG", "PNG", "WEBP", "AVIF", "GIF", "BMP")
# What a browser asks for when it loads a picture: some stores refuse anything else.
_ACCEPT = "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"


class PhotoSource(NamedTuple):
    url: str
    # The product page that shows it: some stores only serve photos to their own pages.
    page: str


# Photos by product id -> JPEG thumbnails by product id.
FetchPhotos = Callable[[Mapping[int, PhotoSource]], Awaitable[dict[int, bytes]]]


def photo_sources(products: Iterable[ProductLine]) -> dict[int, PhotoSource]:
    """Each product's photo by product id, for the products that have one."""
    return {
        line.product_id: PhotoSource(line.image_url, line.url)
        for line in products
        if line.image_url
    }


def photo_fetcher(
    settings: Settings,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    address_guard: PublicAddressGuard | None = None,
) -> FetchPhotos:
    guard = (
        (address_guard or PublicAddressGuard()) if not settings.allow_private_addresses else None
    )

    async def check_request(request: httpx.Request) -> None:
        if guard is not None:
            await guard.check_url(str(request.url))

    async def fetch(sources: Mapping[int, PhotoSource]) -> dict[int, bytes]:
        if not sources:
            return {}
        limit = asyncio.Semaphore(_AT_ONCE)
        # Connections go only to the addresses just checked (no DNS rebinding).
        connections = transport
        if connections is None and guard is not None:
            connections = pinned_transport(guard)
        async with httpx.AsyncClient(
            headers={
                "User-Agent": settings.user_agent,
                "Accept": _ACCEPT,
                "Accept-Language": "es-MX,es;q=0.9,en;q=0.8",
            },
            timeout=min(settings.request_timeout_seconds, 10.0),
            follow_redirects=True,
            max_redirects=_MAX_REDIRECTS,
            transport=connections,
            # Runs before every request, each redirect hop included.
            event_hooks={"request": [check_request]},
        ) as client:

            async def one(product_id: int, source: PhotoSource) -> tuple[int, bytes | None]:
                async with limit:
                    try:
                        data = await _download(client, source)
                    except Exception as exc:  # any failure only drops the photo
                        logger.info("No photo for product #%d: %s", product_id, exc)
                        return product_id, None
                if data is None:
                    return product_id, None
                return product_id, await asyncio.to_thread(thumbnail, data)

            results = await asyncio.gather(*(one(key, source) for key, source in sources.items()))
        return {key: data for key, data in results if data is not None}

    return fetch


async def _download(client: httpx.AsyncClient, source: PhotoSource) -> bytes | None:
    # Only the store's address, never the full page URL.
    referer = str(httpx.URL(source.page).copy_with(path="/", query=None, fragment=None))
    async with client.stream("GET", source.url, headers={"Referer": referer}) as response:
        if response.status_code != 200:
            return None
        chunks: list[bytes] = []
        size = 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > _MAX_BYTES:
                return None
            chunks.append(chunk)
        return b"".join(chunks)


def thumbnail(data: bytes) -> bytes | None:
    """A small JPEG of the photo on white, or None when it is not a picture we can read."""
    try:
        with Image.open(BytesIO(data), formats=_FORMATS) as image:
            image.draft("RGB", (THUMBNAIL_PIXELS * 2, THUMBNAIL_PIXELS * 2))
            picture = ImageOps.exif_transpose(image)
            picture.thumbnail((THUMBNAIL_PIXELS, THUMBNAIL_PIXELS))
            picture = picture.convert("RGBA")
            flat = Image.new("RGB", picture.size, "white")
            flat.paste(picture, mask=picture.getchannel("A"))
            out = BytesIO()
            flat.save(out, "JPEG", quality=85, optimize=True)
            return out.getvalue()
    except Exception:  # broken, huge (decompression bomb) or not an image
        return None
