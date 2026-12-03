"""Errors shared by the downloader and the browser renderer."""


class FetchError(Exception):
    """The page could not be downloaded or rendered."""


class BrowserBusyError(FetchError):
    """robots.txt, the store's turn and a free browser page took longer than the render could
    wait for them."""
