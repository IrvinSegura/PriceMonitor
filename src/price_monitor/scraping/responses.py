"""Reading a downloaded body without letting a site fill the memory."""

from __future__ import annotations

import httpx

from price_monitor.scraping.errors import FetchError

# Larger answers are not product pages; reading them would only fill the memory.
MAX_RESPONSE_BYTES = 10 * 1024 * 1024


async def read_capped(response: httpx.Response, url: str) -> bytes:
    """The body of a streamed response, refusing more than MAX_RESPONSE_BYTES."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > MAX_RESPONSE_BYTES:
            raise FetchError(
                f"{url} is larger than {MAX_RESPONSE_BYTES // (1024 * 1024)} MB; not a product page"
            )
        chunks.append(chunk)
    return b"".join(chunks)
