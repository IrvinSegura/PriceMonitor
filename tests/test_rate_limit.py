"""The limit on how often one person may add products."""

from price_monitor.services.rate_limit import RateLimit


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_each_key_gets_its_own_events_per_window() -> None:
    clock = _Clock()
    limit = RateLimit(2, 60.0, clock=clock)

    assert limit.allow(1)
    clock.now = 10.0
    assert limit.allow(1)
    assert not limit.allow(1)
    assert limit.allow(2)  # someone else is not held back

    clock.now = 59.9
    assert not limit.allow(1)
    clock.now = 60.0  # the first event left the window; refused ones never counted
    assert limit.allow(1)
    assert not limit.allow(1)  # the one at 10.0 is still in it
