"""The add page's store window: shortcuts to the stores already tracked, and the bookmark that
sends a product's link back to the dashboard."""

from __future__ import annotations

from price_monitor.web.views import STORE_TAB, TAKEN, bookmarklet, store_shortcuts


def test_store_shortcuts_are_each_store_home_most_used_first() -> None:
    shortcuts = store_shortcuts(
        [
            "https://www.store.example/p/1",
            "https://shop.example/a",
            "https://shop.example/b",
            "ftp://files.example/x",
        ]
    )
    assert [(s.name, s.url) for s in shortcuts] == [
        ("shop.example", "https://shop.example/"),
        ("store.example", "https://www.store.example/"),
    ]


def test_the_bookmarklet_opens_the_add_form_with_the_page_address() -> None:
    code = bookmarklet("https://monitor.example")
    assert code.startswith("javascript:")
    assert 'var o="https://monitor.example",u=o+"/add?url="' in code
    assert "encodeURIComponent(location.href)" in code
    # The store tab the add page opened goes there itself; anywhere else, a new tab opens.
    assert f'window.name==="{STORE_TAB}"' in code and "location.href=u" in code
    assert "window.open(u)" in code
    # It closes its tab only when this dashboard says a store window took the link.
    assert f'if(e.origin===o&&e.data==="{TAKEN}")close()' in code
