"""Errors shared by the downloader and the browser renderer."""


class FetchError(Exception):
    """The page could not be downloaded or rendered."""
