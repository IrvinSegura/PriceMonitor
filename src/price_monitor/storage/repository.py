"""Data access for products, who tracks them (subscriptions), their price history and the
alerts sent."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, joinedload
from sqlalchemy.orm.attributes import set_committed_value

from price_monitor.core.insights import PricePoint
from price_monitor.core.money import from_cents, same_currency, to_cents
from price_monitor.errors import UserFacingError
from price_monitor.storage.models import (
    Alert,
    PriceObservation,
    Product,
    Subscription,
    User,
)

_MAX_ERROR_LENGTH = 500


class DuplicateProductError(UserFacingError):
    pass


class ProductNotFoundError(UserFacingError):
    pass


@dataclass(frozen=True)
class PriceSummary:
    last_price: Decimal
    last_currency: str | None
    lowest_price: Decimal
    highest_price: Decimal
    observation_count: int


@dataclass(frozen=True)
class _CurrencyStats:
    currency: str | None
    lowest: int
    highest: int
    count: int
    last_id: int


_POINT_COLUMNS = (
    PriceObservation.product_id,
    PriceObservation.observed_at,
    PriceObservation.price_cents,
    PriceObservation.currency,
)


def _point(row: Any) -> PricePoint:
    return PricePoint(row.observed_at, from_cents(row.price_cents), row.currency)


def _rowcount(result: Any) -> int:
    """Rows an UPDATE or DELETE changed. (An INSERT ... ON CONFLICT reports -1 with psycopg:
    use RETURNING there, as StatusRepository.claim does.)"""
    return max(getattr(result, "rowcount", 0) or 0, 0)


def _by_product(rows: Any) -> dict[int, list[PricePoint]]:
    points: dict[int, list[PricePoint]] = {}
    for row in rows:
        points.setdefault(row.product_id, []).append(_point(row))
    return points


class ProductRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    # Products

    def add(
        self,
        *,
        name: str,
        url: str,
        css_selector: str | None = None,
        needs_browser: bool = False,
    ) -> Product:
        if self.find_by_url(url) is not None:
            raise DuplicateProductError("Already tracking {url}", url=url)
        product = Product(
            name=name, url=url, css_selector=css_selector, needs_browser=needs_browser
        )
        self._session.add(product)
        try:
            self._session.flush()
        except IntegrityError:
            # Another process added the same URL between the check above and this insert.
            raise DuplicateProductError("Already tracking {url}", url=url) from None
        return product

    def find(self, product_id: int) -> Product | None:
        return self._session.get(Product, product_id)

    def get(self, product_id: int) -> Product:
        product = self.find(product_id)
        if product is None:
            raise ProductNotFoundError("No product with id {id}", id=product_id)
        return product

    def find_by_url(self, url: str) -> Product | None:
        return self._session.scalar(select(Product).where(Product.url == url))

    def product_ids(self) -> list[int]:
        return list(self._session.scalars(select(Product.id).order_by(Product.id)))

    def list_products(self, *, active_only: bool = False) -> Sequence[Product]:
        """All products; with `active_only`, those someone (not blocked) is still checking."""
        query = select(Product).order_by(Product.id)
        if active_only:
            query = query.where(
                exists(
                    select(Subscription.id)
                    .join(User)
                    .where(
                        Subscription.product_id == Product.id,
                        Subscription.is_active.is_(True),
                        User.is_blocked.is_(False),
                    )
                )
            )
        return self._session.scalars(query).all()

    def remove(self, product_id: int) -> None:
        self._session.delete(self.get(product_id))

    # Subscriptions: who tracks what, with their own target and pause

    def subscribe(
        self, user_id: int, product: Product, *, target_price: Decimal | None = None
    ) -> Subscription:
        if self.find_subscription(user_id, product.id) is not None:
            raise DuplicateProductError(
                "You already track #{id} {name}", id=product.id, name=product.name
            )
        # Read now: after a failed insert the session can't load them for the message.
        product_id, name = product.id, product.name
        subscription = Subscription(
            user_id=user_id,
            product=product,
            target_price_cents=None if target_price is None else to_cents(target_price),
        )
        self._session.add(subscription)
        try:
            self._session.flush()
        except IntegrityError:
            # The same add from the bot and the dashboard at once, or a double click: the
            # other one won, and this one is answered like any duplicate.
            raise DuplicateProductError(
                "You already track #{id} {name}", id=product_id, name=name
            ) from None
        return subscription

    def find_subscription(self, user_id: int, product_id: int) -> Subscription | None:
        return self._session.scalar(
            select(Subscription)
            .options(joinedload(Subscription.product))
            .where(Subscription.user_id == user_id, Subscription.product_id == product_id)
        )

    def get_subscription(self, user_id: int, product_id: int) -> Subscription:
        """The user's subscription to a product. Other users' products look like products
        that do not exist, so their IDs reveal nothing."""
        subscription = self.find_subscription(user_id, product_id)
        if subscription is None:
            raise ProductNotFoundError("No product with id {id}", id=product_id)
        return subscription

    def subscriptions_of(self, user_id: int) -> Sequence[Subscription]:
        return self._session.scalars(
            select(Subscription)
            .options(joinedload(Subscription.product))
            .where(Subscription.user_id == user_id)
            .order_by(Subscription.product_id)
        ).all()

    def lock_user(self, user_id: int) -> None:
        """Holds the user's row until the transaction ends, so two adds of theirs at once
        count their products one after the other. A no-op UPDATE rather than SELECT ... FOR
        UPDATE: SQLite has no row locks, and its first write takes the database's lock."""
        self._session.execute(
            update(User)
            .where(User.id == user_id)
            .values(is_admin=User.is_admin)
            .execution_options(synchronize_session=False)
        )

    def count_subscriptions(self, user_id: int) -> int:
        count = self._session.scalar(
            select(func.count()).select_from(Subscription).where(Subscription.user_id == user_id)
        )
        return count or 0

    def active_subscriptions(self, product_id: int) -> Sequence[Subscription]:
        """Who gets alerts about this product: active subscriptions of users not blocked."""
        return self._session.scalars(
            select(Subscription)
            .join(User)
            .options(joinedload(Subscription.user))
            .where(
                Subscription.product_id == product_id,
                Subscription.is_active.is_(True),
                User.is_blocked.is_(False),
            )
            .order_by(Subscription.user_id)
        ).all()

    def unsubscribe(self, subscription: Subscription) -> bool:
        """Stops tracking for this user. The product and its history go too once nobody
        tracks it; returns whether that happened."""
        product_id, user_id = subscription.product_id, subscription.user_id
        # The product's row first, as the checker and set_active take them: the other order
        # could deadlock with a check saving this product's price on PostgreSQL.
        self._session.execute(select(Product.id).where(Product.id == product_id).with_for_update())
        self._session.delete(subscription)
        # Their alerts about it go too, as /remove promises; others keep theirs.
        self._session.execute(
            delete(Alert)
            .where(Alert.product_id == product_id, Alert.user_id == user_id)
            .execution_options(synchronize_session=False)
        )
        self._session.flush()
        # In one statement: someone subscribing at this very moment keeps the product.
        removed = self._session.execute(
            delete(Product)
            .where(
                Product.id == product_id,
                ~select(Subscription.id).where(Subscription.product_id == product_id).exists(),
            )
            .execution_options(synchronize_session=False)
        )
        if _rowcount(removed) != 1:
            return False
        stale = self._session.get(Product, product_id)
        if stale is not None:
            self._session.expunge(stale)
        return True

    def set_active(self, subscription: Subscription, active: bool) -> None:
        """Pauses or resumes, with an UPDATE that always runs (and takes the row's lock)."""
        self._session.execute(
            update(Subscription)
            .where(Subscription.id == subscription.id)
            .values(is_active=active)
            .execution_options(synchronize_session=False)
        )
        set_committed_value(subscription, "is_active", active)

    def restart_failing_clock(self, product: Product, at: datetime) -> None:
        """Moves a failing product's `failing_since` to `at`, written at once. Not if a check
        found its price meanwhile: a page that reads again is not failing."""
        restarted = self._session.execute(
            update(Product)
            .where(Product.id == product.id, Product.failing_since.is_not(None))
            .values(failing_since=at)
            .execution_options(synchronize_session=False)
        )
        if _rowcount(restarted) == 1:
            set_committed_value(product, "failing_since", at)

    def pause_failing(self, product: Product, *, failing_since: datetime, at: datetime) -> bool:
        """Pauses every active subscription to a product that failed since `failing_since`,
        and restarts its clock at `at`. Does nothing, and returns False, when its clock no
        longer reads `failing_since`: someone resumed it meanwhile, and that must not be lost."""
        restarted = self._session.execute(
            update(Product)
            .where(Product.id == product.id, Product.failing_since == failing_since)
            .values(failing_since=at)
            .execution_options(synchronize_session=False)
        )
        if _rowcount(restarted) != 1:
            return False
        set_committed_value(product, "failing_since", at)
        self._session.execute(
            update(Subscription)
            .where(
                Subscription.product_id == product.id,
                Subscription.is_active.is_(True),
                # The same ones active_subscriptions lists: a blocked user's stay as they are.
                Subscription.user_id.in_(select(User.id).where(User.is_blocked.is_(False))),
            )
            .values(is_active=False)
            .execution_options(synchronize_session=False)
        )
        return True

    def set_target_price(self, subscription: Subscription, target_price: Decimal | None) -> None:
        subscription.target_price_cents = None if target_price is None else to_cents(target_price)
        # A new target deserves its own alert, even if the price already meets it.
        subscription.target_notified = False

    # Price history

    def record_observation(
        self,
        product: Product,
        *,
        price: Decimal,
        currency: str | None,
        source: str,
        observed_at: datetime,
    ) -> PriceObservation:
        observation = PriceObservation(
            product_id=product.id,
            price_cents=to_cents(price),
            currency=currency,
            source=source,
            observed_at=observed_at,
        )
        self._session.add(observation)
        product.last_checked_at = observed_at
        product.last_error = None
        product.consecutive_failures = 0
        product.failing_since = None
        return observation

    def record_failure(self, product: Product, error: str, at: datetime) -> None:
        product.last_checked_at = at
        product.last_error = error[:_MAX_ERROR_LENGTH]
        product.consecutive_failures += 1
        if product.failing_since is None:
            product.failing_since = at

    def latest_observation(self, product_id: int) -> PriceObservation | None:
        return self._session.scalar(
            select(PriceObservation)
            .where(PriceObservation.product_id == product_id)
            .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc())
            .limit(1)
        )

    def lowest_price(
        self,
        product_id: int,
        *,
        currency: str | None = None,
        since: datetime | None = None,
    ) -> Decimal | None:
        """Lowest price ever, or since `since`; with `currency`, only among prices
        comparable with it."""
        query = select(func.min(PriceObservation.price_cents)).where(
            PriceObservation.product_id == product_id
        )
        if since is not None:
            query = query.where(PriceObservation.observed_at >= since)
        if currency is not None:
            query = query.where(
                or_(PriceObservation.currency == currency, PriceObservation.currency.is_(None))
            )
        cents = self._session.scalar(query)
        return None if cents is None else from_cents(cents)

    def history(self, product_id: int, *, limit: int) -> Sequence[PriceObservation]:
        return self._session.scalars(
            select(PriceObservation)
            .where(PriceObservation.product_id == product_id)
            .order_by(PriceObservation.observed_at.desc(), PriceObservation.id.desc())
            .limit(limit)
        ).all()

    def nth_newest_check(self, product_ids: Sequence[int], n: int) -> datetime | None:
        """When the `n`th newest check of these products was made; None if they have fewer.
        From then on there are at most `n` checks (or a few more made at that same moment)."""
        if not product_ids:
            return None
        return self._session.scalar(
            select(PriceObservation.observed_at)
            .where(PriceObservation.product_id.in_(product_ids))
            .order_by(PriceObservation.observed_at.desc())
            .offset(n - 1)
            .limit(1)
        )

    def price_points(self, product_id: int, *, since: datetime | None = None) -> list[PricePoint]:
        """Prices in time order. With `since`, the last price before it is included too,
        because that is what the product cost at the start of the period."""
        if since is None:
            rows = self._session.execute(
                select(*_POINT_COLUMNS)
                .where(PriceObservation.product_id == product_id)
                .order_by(PriceObservation.observed_at, PriceObservation.id)
            )
            return [_point(row) for row in rows]
        return self.price_points_for([product_id], since=since).get(product_id, [])

    def price_points_for(
        self, product_ids: Sequence[int], *, since: datetime | None
    ) -> dict[int, list[PricePoint]]:
        """`price_points(since=...)` of many products in two queries, by product id. Only the
        columns a point needs are read: a product checked hourly has 1,440 a day in 60."""
        if not product_ids:
            return {}
        order = (PriceObservation.product_id, PriceObservation.observed_at, PriceObservation.id)
        if since is None:
            rows = self._session.execute(
                select(*_POINT_COLUMNS)
                .where(PriceObservation.product_id.in_(product_ids))
                .order_by(*order)
            )
            return _by_product(rows)
        # Two plain queries rather than one with an OR: each reads a range of the
        # (product_id, observed_at) index, and nothing before `since` is scanned.
        points = _by_product(
            self._session.execute(
                select(*_POINT_COLUMNS).where(
                    PriceObservation.id.in_(self._last_ids_before(product_ids, since))
                )
            )
        )
        in_period = self._session.execute(
            select(*_POINT_COLUMNS)
            .where(
                PriceObservation.product_id.in_(product_ids),
                PriceObservation.observed_at >= since,
            )
            .order_by(*order)
        )
        for product_id, period in _by_product(in_period).items():
            points.setdefault(product_id, []).extend(period)
        return points

    @staticmethod
    def _last_ids_before(product_ids: Sequence[int], since: datetime) -> Any:
        """The id of each product's last check before `since`: one index lookup per product."""
        earlier = aliased(PriceObservation)
        last_id = (
            select(earlier.id)
            .where(earlier.product_id == Product.id, earlier.observed_at < since)
            .order_by(earlier.observed_at.desc(), earlier.id.desc())
            .limit(1)
            .correlate(Product)
            .scalar_subquery()
        )
        return select(last_id).where(Product.id.in_(product_ids))

    def usual_price_points(
        self, product: Product, *, now: datetime, window_days: int
    ) -> list[PricePoint]:
        """The prices a product's usual price is worked out from: the reference window, but
        nothing from before a far-off price was accepted as its new price (baseline_since).
        The checker, the dashboard and the reports all use this, so they agree."""
        since = now - timedelta(days=window_days)
        baseline = product.baseline_since
        if baseline is None or baseline <= since:
            return self.price_points(product.id, since=since)
        # Prices from before an accepted change say nothing about the new price.
        return [
            point
            for point in self.price_points(product.id, since=baseline)
            if point.observed_at >= baseline
        ]

    def summaries(self, *, product_ids: Sequence[int] | None = None) -> dict[int, PriceSummary]:
        """Price summary per product with history, in two queries instead of one per product.

        Lowest and highest only count prices in the latest price's currency (see
        `same_currency`), so a store switching from MXN to USD does not set a "lowest" of 110.
        """
        query = select(
            PriceObservation.product_id,
            PriceObservation.currency,
            func.min(PriceObservation.price_cents),
            func.max(PriceObservation.price_cents),
            func.count(),
            func.max(PriceObservation.id),
        ).group_by(PriceObservation.product_id, PriceObservation.currency)
        if product_ids is not None:
            query = query.where(PriceObservation.product_id.in_(product_ids))
        groups: dict[int, list[_CurrencyStats]] = {}
        for product_id, currency, lowest, highest, count, last_id in self._session.execute(query):
            groups.setdefault(product_id, []).append(
                _CurrencyStats(currency, lowest, highest, count, last_id)
            )
        # Observations are inserted in time order, so the highest id is the latest price.
        latest_ids = [max(stats.last_id for stats in rows) for rows in groups.values()]
        latest = {
            observation.id: observation
            for observation in self._session.scalars(
                select(PriceObservation).where(PriceObservation.id.in_(latest_ids))
            )
        }
        summaries: dict[int, PriceSummary] = {}
        for product_id, rows in groups.items():
            last = latest[max(stats.last_id for stats in rows)]
            comparable = [s for s in rows if same_currency(s.currency, last.currency)]
            summaries[product_id] = PriceSummary(
                last_price=last.price,
                last_currency=last.currency,
                lowest_price=from_cents(min(s.lowest for s in comparable)),
                highest_price=from_cents(max(s.highest for s in comparable)),
                observation_count=sum(s.count for s in rows),
            )
        return summaries

    def compact_history(
        self, *, before: datetime, since: datetime | None = None, product_id: int | None = None
    ) -> int:
        """Deletes the checks older than `before` that only repeat the price of the check
        before them, and returns how many.

        Each price keeps the check that first found it, and a price holds until the next one
        everywhere it is read (charts, daily prices, lows and highs), so they all read the
        same. Without this an hourly check adds 8,760 rows a year to every product.

        With `since`, only checks from then on are looked at: the earlier ones were compacted
        by an earlier run, and reading the whole history every day would hold the database's
        write lock for longer and longer.

        With `product_id`, only that product's checks: one short transaction per product, read
        through the (product_id, observed_at) index, instead of one over the whole table."""
        order = (PriceObservation.observed_at, PriceObservation.id)
        window = [] if since is None else [PriceObservation.observed_at >= since]
        if product_id is not None:
            window.append(PriceObservation.product_id == product_id)
        every_check = select(
            PriceObservation.id,
            PriceObservation.observed_at,
            PriceObservation.price_cents,
            PriceObservation.currency,
            func.lag(PriceObservation.price_cents)
            .over(partition_by=PriceObservation.product_id, order_by=order)
            .label("previous_cents"),
            func.lag(PriceObservation.currency)
            .over(partition_by=PriceObservation.product_id, order_by=order)
            .label("previous_currency"),
        )
        # The first check of the window has no previous one in it, so it is always kept.
        checks = every_check.where(*window).subquery()
        repeats = select(checks.c.id).where(
            checks.c.observed_at < before,
            checks.c.price_cents == checks.c.previous_cents,
            checks.c.currency.is_not_distinct_from(checks.c.previous_currency),
        )
        return _rowcount(
            self._session.execute(delete(PriceObservation).where(PriceObservation.id.in_(repeats)))
        )

    # Alerts

    def record_alert(
        self,
        product: Product,
        *,
        user_id: int,
        reasons: Sequence[str],
        price: Decimal,
        message: str,
        created_at: datetime,
    ) -> Alert:
        alert = Alert(
            product_id=product.id,
            user_id=user_id,
            reasons=",".join(reasons),
            price_cents=to_cents(price),
            message=message,
            created_at=created_at,
        )
        self._session.add(alert)
        self._session.flush()
        return alert

    def recent_alerts(self, product_id: int, *, user_id: int, limit: int) -> Sequence[Alert]:
        return self._session.scalars(
            select(Alert)
            .where(Alert.product_id == product_id, Alert.user_id == user_id)
            .order_by(Alert.created_at.desc(), Alert.id.desc())
            .limit(limit)
        ).all()

    def undelivered_alerts(self, *, since: datetime) -> Sequence[Alert]:
        return self._session.scalars(
            select(Alert)
            .options(joinedload(Alert.user), joinedload(Alert.product))
            .join(User, User.id == Alert.user_id)
            .where(
                Alert.delivered_at.is_(None),
                Alert.gave_up_at.is_(None),
                Alert.created_at >= since,
                # Nobody blocked is written to, and nothing about a product they stopped tracking.
                User.is_blocked.is_(False),
                select(Subscription.id)
                .where(
                    Subscription.user_id == Alert.user_id,
                    Subscription.product_id == Alert.product_id,
                )
                .exists(),
            )
            .order_by(Alert.created_at)
        ).all()

    def delete_old_alerts(self, *, created_before: datetime) -> int:
        """Deletes the alerts older than `created_before`; returns how many. Each one keeps
        its whole message, so the table would otherwise grow for as long as prices move."""
        result = self._session.execute(
            delete(Alert)
            .where(Alert.created_at < created_before)
            .execution_options(synchronize_session=False)
        )
        return _rowcount(result)

    def give_up_on_alerts(self, *, created_before: datetime, at: datetime) -> int:
        """Marks undelivered alerts older than the retry window; returns how many."""
        result = self._session.execute(
            update(Alert)
            .where(
                Alert.delivered_at.is_(None),
                Alert.gave_up_at.is_(None),
                Alert.created_at < created_before,
            )
            .values(gave_up_at=at)
        )
        return _rowcount(result)

    def mark_alert_delivered(self, alert_id: int, at: datetime) -> None:
        alert = self._session.get(Alert, alert_id)
        if alert is not None:
            alert.delivered_at = at
