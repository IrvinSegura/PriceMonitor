"""The overview and each person's products: adding, retargeting, pausing and removing them."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from functools import partial
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from price_monitor.scraping.extractors import PriceNotFoundError
from price_monitor.scraping.fetcher import FetchError
from price_monitor.scraping.scraper import PageSource
from price_monitor.services import activity, products
from price_monitor.services.accounts import Account
from price_monitor.services.products import (
    InvalidInputError,
    add_product,
    parse_target_price,
    validate_url,
)
from price_monitor.services.rate_limit import TOO_FAST, RateLimit
from price_monitor.services.reports import ProductReport, build_report, price_changes
from price_monitor.storage.models import utcnow
from price_monitor.storage.repository import (
    DuplicateProductError,
    ProductNotFoundError,
    ProductRepository,
)
from price_monitor.web import i18n, support, views
from price_monitor.web.charts import price_chart
from price_monitor.web.i18n import gettext as _
from price_monitor.web.i18n import translate_error

logger = logging.getLogger(__name__)

router = APIRouter()

# How far back the product list's sparklines go.
_SPARKLINE_DAYS = 30


# The overview


# Routes that only read and write the database are plain `def`: FastAPI runs them in a worker
# thread, so a long history never holds up everyone else's pages. Only the ones that wait on
# something async (reading a store's page, Telegram) are `async def`.


@router.get("/", response_class=HTMLResponse)
def home(
    request: Request,
    # The bot's sign-in links end in ?login=<token>: kept, so links already sent still work.
    sign_in_token: Annotated[str | None, Query(alias="login")] = None,
) -> Response:
    settings = support.settings_of(request)
    if settings.telegram_enabled and sign_in_token:
        # Only a button that uses it: link previews and mail scanners open links on their own,
        # and opening one must not sign anyone in to the sender's account unasked.
        return support.render(request, "sign_in.html", None, sign_in_token=sign_in_token)

    account = support.current_account(request)
    not_ready = support.not_ready_page(request, account)
    if not_ready is not None or account is None:
        return not_ready or support.redirect("/")
    reports = _overview_reports(request, account)
    return support.render(
        request, "home.html", account, reports=reports, stats=views.overview_stats(reports)
    )


def _overview_reports(request: Request, account: Account) -> list[ProductReport]:
    settings = support.settings_of(request)
    now = utcnow()
    with support.sessions_of(request)() as session:
        repository = ProductRepository(session)
        subscriptions = repository.subscriptions_of(account.id)
        product_ids = [s.product_id for s in subscriptions]
        # A few queries for every row together, however many products there are: their
        # latest, lowest and highest price, and the prices of the usual price's window.
        summaries = repository.summaries(product_ids=product_ids)
        rules = settings.insight_rules()
        sparkline_start = now - timedelta(days=_SPARKLINE_DAYS)
        points = repository.price_points_for(
            product_ids,
            since=min(sparkline_start, now - timedelta(days=rules.reference_window_days)),
        )
        return [
            # A month of prices, for each row's sparkline; the overview shows no alerts.
            build_report(
                repository,
                subscription,
                now=now,
                rules=rules,
                since=sparkline_start,
                summaries=summaries,
                window_points=points.get(subscription.product_id, []),
                with_alerts=False,
            )
            for subscription in subscriptions
        ]


def _add_page(
    request: Request,
    account: Account,
    *,
    status_code: int = 200,
    error: str | None = None,
    form: dict[str, Any] | None = None,
) -> HTMLResponse:
    """The add form, next to every tracked product's link, ready to copy."""
    with support.sessions_of(request)() as session:
        links = [
            {
                "id": s.product_id,
                "name": s.product.name,
                "url": s.product.url,
                "active": s.is_active,
            }
            for s in ProductRepository(session).subscriptions_of(account.id)
        ]
    return support.render(
        request,
        "add.html",
        account,
        status_code=status_code,
        links=links,
        stores=views.store_shortcuts(str(link["url"]) for link in links),
        bookmarklet=views.bookmarklet(_dashboard_origin(request)),
        error=error,
        form=form or {},
    )


def _dashboard_origin(request: Request) -> str:
    """Where people reach the dashboard: PM_DASHBOARD_URL when it is set, else this request's
    address (the default setting may name another port than the one in use)."""
    settings = support.settings_of(request)
    if "dashboard_url" in settings.model_fields_set:
        return settings.dashboard_url.rstrip("/")
    return str(request.base_url).rstrip("/")


@router.get("/add", response_class=HTMLResponse)
def add_page(request: Request, url: str = "") -> Response:
    """The add form; `?url=` fills in its address, as the "Add to Price Monitor" bookmark
    does from a store's page. Nothing is added until the person sends the form."""
    account = support.current_account(request)
    not_ready = support.not_ready_page(request, account)
    if not_ready is not None or account is None:
        return not_ready or support.redirect("/")
    if support.settings_of(request).dashboard_read_only:
        return support.redirect("/")
    return _add_page(request, account, form={"url": url[:2048]} if url else None)


@router.get("/products")
def jump_to_product(
    product_id: Annotated[int | None, Query(alias="id")] = None,
    period: str = views.DEFAULT_PERIOD,
) -> Response:
    """The product picker on each product page, which works without JavaScript."""
    if product_id is None:
        return support.redirect("/")
    shown = period if period in views.PERIODS else ""
    return support.redirect(f"/products/{product_id}?period={shown}")


@router.get("/products/{product_id}", response_class=HTMLResponse)
def product_page(request: Request, product_id: int, period: str = views.DEFAULT_PERIOD) -> Response:
    account = support.current_account(request)
    not_ready = support.not_ready_page(request, account)
    if not_ready is not None or account is None:
        return not_ready or support.redirect("/")
    settings = support.settings_of(request)
    rules = settings.insight_rules()
    if period not in views.PERIODS:
        period = views.DEFAULT_PERIOD
    days = views.PERIODS[period][1]
    now = utcnow()
    with support.sessions_of(request)() as session:
        repository = ProductRepository(session)
        subscription = repository.find_subscription(account.id, product_id)
        report = (
            None
            if subscription is None
            else build_report(
                repository,
                subscription,
                now=now,
                rules=rules,
                since=None if days is None else now - timedelta(days=days),
            )
        )
    if report is None:
        return support.render(
            request,
            "message.html",
            account,
            status_code=404,
            title=_("Product not found"),
            message=_("You don't track that product (any more)."),
        )
    assessment = report.assessment
    return support.render(
        request,
        "product.html",
        account,
        report=report,
        rules=rules,
        period=period,
        chart=price_chart(
            report.points,
            usual=assessment.reference_price if assessment else None,
            target=report.target_price,
            currency=report.currency,
        ),
        changes=list(reversed(price_changes(report.points))),
    )


@router.post("/products", response_class=HTMLResponse)
async def add(
    request: Request,
    background: BackgroundTasks,
    url: Annotated[str, Form()] = "",
    name: Annotated[str, Form()] = "",
    target: Annotated[str, Form()] = "",
    selector: Annotated[str, Form()] = "",
    force_browser: Annotated[bool, Form()] = False,
    skip_check: Annotated[bool, Form()] = False,
    csrf: Annotated[str, Form()] = "",
) -> Response:
    account = await run_in_threadpool(support.editable_account, request, csrf)
    settings = support.settings_of(request)
    # The browser is the costliest way to read a page, and how a product is read is shared by
    # everyone tracking it: only admins choose it, as on the product page.
    force_browser = force_browser and account.is_admin
    form = {
        "url": url,
        "name": name,
        "target": target,
        "selector": selector,
        "force_browser": force_browser,
        "skip_check": skip_check,
    }
    adds: RateLimit = request.app.state.add_limit
    try:
        target_price = parse_target_price(target) if target.strip() else None
        validate_url(url)
        # Counted once the form is valid: a typo costs no turn.
        if not account.is_admin and not adds.allow(account.id):
            return await run_in_threadpool(
                _add_page,
                request,
                account,
                status_code=429,
                error=_(TOO_FAST),
                form=form,
            )
        async with _page_source(request) as source:
            added = await add_product(
                support.sessions_of(request),
                source,
                user_id=account.id,
                max_products=None if account.is_admin else settings.max_products_per_user,
                url=url,
                name=name.strip() or None,
                target_price=target_price,
                css_selector=selector.strip() or None,
                force_browser=force_browser,
                check_page=not skip_check,
                trusted=account.is_admin,
            )
    except (InvalidInputError, DuplicateProductError) as exc:
        return await run_in_threadpool(
            _add_page, request, account, status_code=400, error=translate_error(exc), form=form
        )
    except (FetchError, PriceNotFoundError) as exc:
        return await run_in_threadpool(
            _add_page,
            request,
            account,
            status_code=400,
            error=_(
                "{error}. Fix the URL or selector, or tick “Save without reading the page "
                "first” to add it anyway.",
                error=translate_error(exc),
            ),
            form=form,
        )
    message = _("Tracking {name}.", name=added.name)
    if added.extracted:
        price = views.money(added.extracted.price, added.extracted.currency)
        if added.rendered:
            message += _(
                " Current price: {price}, read after rendering the page in a browser.",
                price=price,
            )
        else:
            message += _(" Current price: {price}.", price=price)
    support.notify(
        request, message, warning=_(products.ALREADY_MET) if added.target_already_met else None
    )
    _tell_owner(
        request,
        background,
        account,
        lambda: activity.product_added(
            name=added.name,
            url=url.strip(),
            price=added.extracted.price if added.extracted else None,
            currency=added.extracted.currency if added.extracted else None,
            target=added.target_price,
        ),
        image=added.image_url,
    )
    return support.redirect(f"/products/{added.id}")


@contextlib.asynccontextmanager
async def _page_source(request: Request) -> AsyncIterator[PageSource]:
    factory: support.PageSourceFactory = request.app.state.page_source
    async with factory() as source:
        yield source


def _tell_owner(
    request: Request,
    background: BackgroundTasks,
    account: Account,
    write: Callable[[], str],
    *,
    image: str | None = None,
) -> None:
    """Tells the person in Telegram, their notifier, about a change to one of their products.
    Sent after the page has answered, so a slow or failing Telegram never holds up the
    dashboard; the change itself is already saved either way."""
    settings = support.settings_of(request)
    if not settings.telegram_enabled or account.chat_id is None:
        return
    # In the bot's language, like the alerts next to it, not in this visitor's.
    with i18n.use_language(settings.bot_language):
        text = write()
    send: support.SendTelegram = request.app.state.send_telegram
    chat_id = account.chat_id

    async def deliver() -> None:
        try:
            await send(chat_id, text, image=image)
        except Exception:  # Telegram down or the bot blocked by the person
            logger.warning("Could not tell user #%s in Telegram", account.id, exc_info=True)

    background.add_task(deliver)


def _change(
    request: Request, change: Callable[..., products.ProductChange], **options: Any
) -> products.ProductChange | None:
    """Runs one of the product changes in services/products.py; None when the product is
    gone (removed from the CLI or Telegram while this page was open)."""
    try:
        return change(support.sessions_of(request), **options)
    except ProductNotFoundError:
        support.notify(request, _("That product no longer exists."))
        return None


@router.post("/products/{product_id}/target")
def set_target(
    request: Request,
    background: BackgroundTasks,
    product_id: int,
    target: Annotated[str, Form()] = "",
    csrf: Annotated[str, Form()] = "",
) -> Response:
    account = support.editable_account(request, csrf)
    try:
        target_price = parse_target_price(target) if target.strip() else None
    except InvalidInputError as exc:
        problem = translate_error(exc)
        support.notify(request, problem, warning=problem)
        return support.redirect(f"/products/{product_id}")
    changed = _change(
        request,
        products.set_target,
        user_id=account.id,
        product_id=product_id,
        target_price=target_price,
    )
    if changed is None:
        return support.redirect("/")
    if target_price is None:
        support.notify(request, _("Target cleared for {name}.", name=changed.name))
        write = partial(activity.target_cleared, name=changed.name, url=changed.url)
    else:
        support.notify(
            request,
            _(
                "Target for {name} set to {price}.",
                name=changed.name,
                price=views.money(target_price, changed.currency),
            ),
            warning=_(products.ALREADY_MET) if changed.already_met else None,
        )
        write = partial(
            activity.target_set,
            name=changed.name,
            url=changed.url,
            target=target_price,
            price=changed.price,
            currency=changed.currency,
        )
    _tell_owner(request, background, account, write, image=changed.image_url)
    return support.redirect(f"/products/{product_id}")


@router.post("/products/{product_id}/active")
def set_active(
    request: Request,
    background: BackgroundTasks,
    product_id: int,
    active: Annotated[bool, Form()] = False,
    csrf: Annotated[str, Form()] = "",
) -> Response:
    account = support.editable_account(request, csrf)
    changed = _change(
        request, products.set_active, user_id=account.id, product_id=product_id, active=active
    )
    if changed is None:
        return support.redirect("/")
    support.notify(request, _("{name} resumed." if active else "{name} paused.", name=changed.name))
    told = activity.resumed if active else activity.paused
    _tell_owner(
        request,
        background,
        account,
        partial(told, name=changed.name, url=changed.url),
        image=changed.image_url,
    )
    return support.redirect(f"/products/{product_id}")


@router.post("/products/{product_id}/browser")
def set_browser(
    request: Request,
    background: BackgroundTasks,
    product_id: int,
    browser: Annotated[bool, Form()] = False,
    csrf: Annotated[str, Form()] = "",
) -> Response:
    account = support.editable_account(request, csrf)
    # Shared by everyone tracking the product, so only admins switch it.
    if not account.is_admin:
        raise HTTPException(403, "Only admins switch how a product is read.")
    # Only one the admin tracks, like every other change on this page.
    if _change(request, products.find_product, user_id=account.id, product_id=product_id) is None:
        return support.redirect("/")
    changed = _change(request, products.set_browser, product_id=product_id, browser=browser)
    if changed is None:
        return support.redirect("/")
    support.notify(
        request,
        _(
            "{name} will be read with a browser."
            if browser
            else "{name} will be read from the downloaded HTML.",
            name=changed.name,
        ),
    )
    _tell_owner(
        request,
        background,
        account,
        partial(activity.read_mode_changed, name=changed.name, url=changed.url, browser=browser),
        image=changed.image_url,
    )
    return support.redirect(f"/products/{product_id}")


@router.post("/products/{product_id}/remove")
def remove(
    request: Request,
    background: BackgroundTasks,
    product_id: int,
    confirm: Annotated[bool, Form()] = False,
    csrf: Annotated[str, Form()] = "",
) -> Response:
    account = support.editable_account(request, csrf)
    if not confirm:
        problem = _("Tick the box to confirm.")
        support.notify(request, problem, warning=problem)
        return support.redirect(f"/products/{product_id}")
    removed = _change(request, products.remove_product, user_id=account.id, product_id=product_id)
    if removed is not None:
        support.notify(request, _("Stopped tracking {name}.", name=removed.name))
        _tell_owner(
            request,
            background,
            account,
            partial(activity.removed, name=removed.name, url=removed.url),
            image=removed.image_url,
        )
    return support.redirect("/")
