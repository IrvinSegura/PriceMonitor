"""The reports as PDF documents: a header and footer with page numbers on every page, a summary
with key figures, styled tables and, in the user report, a price chart for each product."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    BaseDocTemplate,
    CondPageBreak,
    Flowable,
    Frame,
    Image,
    KeepTogether,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from price_monitor.core.insights import PriceVerdict
from price_monitor.services.reports import price_changes
from price_monitor.web.exports import text
from price_monitor.web.exports.data import ProductLine, SubscriptionsReport, UserReport
from price_monitor.web.i18n import gettext as _

ACCENT = colors.HexColor("#4F46E5")
INK = colors.HexColor("#111827")
TEXT = colors.HexColor("#374151")
MUTED = colors.HexColor("#6B7280")
SOFT = colors.HexColor("#EEF2FF")
LINE = colors.HexColor("#E5E7EB")
STRIPE = colors.HexColor("#F9FAFB")
VERDICT_COLORS = {
    PriceVerdict.REAL_DISCOUNT: colors.HexColor("#047857"),
    PriceVerdict.FAKE_DISCOUNT: colors.HexColor("#B45309"),
    PriceVerdict.SUSPICIOUS: colors.HexColor("#B91C1C"),
}

_MARGIN = 16 * mm
# The latest price changes listed under each product's chart.
_CHANGES_LISTED = 25
_ALERTS_LISTED = 15
# Product photos: in the tables, and beside each product's name.
_PHOTO_CELL = 11 * mm
_PHOTO_DETAIL = 20 * mm

_BASE = ParagraphStyle("base", fontName="Helvetica", fontSize=9, leading=12, textColor=TEXT)
_SMALL = ParagraphStyle("small", parent=_BASE, fontSize=8, leading=10, textColor=MUTED)
_CELL = ParagraphStyle("cell", parent=_BASE, fontSize=8, leading=10)
_CELL_RIGHT = ParagraphStyle("cell-right", parent=_CELL, alignment=TA_RIGHT)
_HEAD = ParagraphStyle(
    "head", parent=_CELL, fontName="Helvetica-Bold", textColor=colors.white, leading=10
)
_HEAD_RIGHT = ParagraphStyle("head-right", parent=_HEAD, alignment=TA_RIGHT)
_KICKER = ParagraphStyle(
    "kicker", parent=_BASE, fontName="Helvetica-Bold", fontSize=8, textColor=ACCENT
)
_TITLE = ParagraphStyle(
    "title", parent=_BASE, fontName="Helvetica-Bold", fontSize=22, leading=27, textColor=INK
)
_H2 = ParagraphStyle(
    "h2",
    parent=_BASE,
    fontName="Helvetica-Bold",
    fontSize=13,
    leading=17,
    textColor=INK,
    spaceBefore=10,
    spaceAfter=6,
)
_H3 = ParagraphStyle(
    "h3", parent=_BASE, fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=INK
)
_KPI_VALUE = ParagraphStyle(
    "kpi", parent=_BASE, fontName="Helvetica-Bold", fontSize=16, leading=20, textColor=INK
)


def user_pdf(report: UserReport, photos: Mapping[int, bytes] | None = None) -> bytes:
    photos = photos or {}
    person = report.person
    story: list[Flowable] = [
        *_cover(_("User report"), person.name, text.generated(report.generated_at)),
        Paragraph(_("Account"), _H2),
        _facts(
            [
                (_("Email"), person.email or "-"),
                (_("Sign-in"), text.sign_in(person)),
                ("Telegram", _("Connected") if person.telegram else _("Not connected")),
                (_("Role"), text.role(person)),
                (_("Status"), text.account_status(person)),
                (_("Member since"), text.day(person.created_at)),
            ]
        ),
        Spacer(0, 8),
        _kpis(
            [
                (str(len(report.products)), _("Products tracked")),
                (str(report.active), _("Active")),
                (str(report.targets_reached), _("At or below the target")),
                (str(report.real_discounts), _("Real discounts now")),
                (str(report.fake_discounts), _("Fake discounts now")),
            ]
        ),
        Paragraph(_("Products"), _H2),
    ]
    if report.products:
        story.append(_products_table(report.products, photos, width=A4[0] - 2 * _MARGIN))
        for line in report.products:
            story.extend(_product_detail(line, photos.get(line.product_id)))
    else:
        story.append(Paragraph(_("Nothing to show yet."), _SMALL))
    return _build(story, _("User report"), person.name, report.generated_at, A4)


def subscriptions_pdf(
    report: SubscriptionsReport, photos: Mapping[int, bytes] | None = None
) -> bytes:
    photos = photos or {}
    size = landscape(A4)
    width = size[0] - 2 * _MARGIN
    story: list[Flowable] = [
        *_cover(
            _("Subscriptions report"),
            _("Every product each user tracks"),
            text.generated(report.generated_at),
        ),
        _kpis(
            [
                (str(len(report.lines)), _("Subscriptions")),
                (str(report.active), _("Active")),
                (str(report.users), _("Users")),
                (str(report.products), _("Products")),
                (str(report.targets_reached), _("At or below the target")),
            ]
        ),
    ]
    if not report.lines:
        story.append(Paragraph(_("Nothing to show yet."), _SMALL))
        return _build(story, _("Subscriptions report"), "", report.generated_at, size)

    by_user: dict[str, list[ProductLine]] = {}
    for line in report.lines:
        by_user.setdefault(line.user, []).append(line.product)
    story.append(Paragraph(_("By user"), _H2))
    story.append(
        _grid(
            [_("User"), _("Subscriptions"), _("Active"), _("With a target price")],
            [
                [
                    user,
                    str(len(lines)),
                    str(sum(1 for p in lines if p.is_active)),
                    str(sum(1 for p in lines if p.target_price is not None)),
                ]
                for user, lines in by_user.items()
            ],
            widths=[width * 0.4, width * 0.2, width * 0.2, width * 0.2],
            right={1, 2, 3},
        )
    )
    story.append(Paragraph(_("Subscriptions"), _H2))
    story.append(
        _grid(
            [
                _("User"),
                *_photo_header(photos),
                _("Product"),
                _("Store"),
                _("Status"),
                _("Currency"),
                _("Current price"),
                _("Usual price"),
                _("vs usual"),
                _("Lowest"),
                _("Target"),
                _("Verdict"),
                _("Tracked since"),
            ],
            [
                [
                    line.user,
                    *_photo_cells(photos, line.product.product_id),
                    line.product.name,
                    line.product.store,
                    text.tracking(line.product),
                    line.product.currency or "-",
                    text.money(line.product.current_price),
                    text.money(line.product.usual_price),
                    text.percent(line.product.versus_usual),
                    text.money(line.product.lowest_price),
                    text.money(line.product.target_price),
                    text.verdict(line.product.verdict),
                    text.day(line.product.tracked_since),
                ]
                for line in report.lines
            ],
            widths=_photo_widths(
                photos,
                width,
                (
                    0.10,
                    0.175,
                    0.085,
                    0.06,
                    0.06,
                    0.08,
                    0.08,
                    0.06,
                    0.08,
                    0.07,
                    0.075,
                    0.075,
                ),
                at=1,
            ),
            right=_shifted(photos, {5, 6, 7, 8, 9}, after=1),
        )
    )
    return _build(story, _("Subscriptions report"), "", report.generated_at, size)


# Building blocks


def _cover(kind: str, title: str, subtitle: str) -> list[Flowable]:
    return [
        Paragraph(_clean("PRICE MONITOR · " + kind.upper()), _KICKER),
        Spacer(0, 4),
        Paragraph(_clean(title), _TITLE),
        Paragraph(_clean(subtitle), _SMALL),
        Spacer(0, 6),
        _Rule(),
        Spacer(0, 4),
    ]


def _facts(facts: list[tuple[str, str]]) -> Table:
    """Label and value pairs, three per row."""
    cells: list[list[Any]] = []
    row: list[Any] = []
    for label, value in facts:
        row.append([Paragraph(_clean(label), _SMALL), Paragraph(f"<b>{_clean(value)}</b>", _BASE)])
        if len(row) == 3:
            cells.append(row)
            row = []
    if row:
        cells.append(row + [""] * (3 - len(row)))
    table = Table(cells, colWidths="*")
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return table


def _kpis(figures: list[tuple[str, str]]) -> Table:
    """A row of key figures, each in its own tinted box."""
    cells = [
        [Paragraph(value, _KPI_VALUE), Paragraph(_clean(label), _SMALL)] for value, label in figures
    ]
    table = Table([cells], colWidths="*")
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), SOFT),
                ("LINEBEFORE", (1, 0), (-1, -1), 4, colors.white),
                ("LINEBELOW", (0, 0), (-1, -1), 2, ACCENT),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    return table


def _grid(
    headers: Sequence[str],
    rows: Sequence[Sequence[str | Flowable]],
    *,
    widths: Sequence[float],
    right: frozenset[int] | set[int] = frozenset(),
) -> Table:
    """A data table: an accent header repeated on each page, striped rows, numbers right."""
    head = [
        Paragraph(_clean(title), _HEAD_RIGHT if index in right else _HEAD)
        for index, title in enumerate(headers)
    ]
    body = [
        [
            value
            if isinstance(value, Flowable)
            else Paragraph(_clean(value), _CELL_RIGHT if index in right else _CELL)
            for index, value in enumerate(row)
        ]
        for row in rows
    ]
    table = Table([head, *body], colWidths=list(widths), repeatRows=1)
    style: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), ACCENT),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("LINEBELOW", (0, 1), (-1, -1), 0.5, LINE),
    ]
    style.extend(
        ("BACKGROUND", (0, index), (-1, index), STRIPE) for index in range(2, len(body) + 1, 2)
    )
    table.setStyle(TableStyle(style))
    return table


def _products_table(
    products: Sequence[ProductLine], photos: Mapping[int, bytes], *, width: float
) -> Table:
    return _grid(
        [
            *_photo_header(photos),
            _("Product"),
            _("Currency"),
            _("Current price"),
            _("Usual price"),
            _("vs usual"),
            _("Lowest"),
            _("Target"),
            _("Verdict"),
        ],
        [
            [
                *_photo_cells(photos, line.product_id),
                f"{line.name} ({line.store})",
                line.currency or "-",
                text.money(line.current_price),
                text.money(line.usual_price),
                text.percent(line.versus_usual),
                text.money(line.lowest_price),
                text.money(line.target_price),
                text.verdict(line.verdict),
            ]
            for line in products
        ],
        widths=_photo_widths(photos, width, (0.25, 0.1, 0.11, 0.11, 0.1, 0.11, 0.1, 0.12), at=0),
        right=_shifted(photos, {2, 3, 4, 5, 6}, after=0),
    )


# A photo column only when there are photos to show.


def _photo_header(photos: Mapping[int, bytes]) -> list[str]:
    return [""] if photos else []


def _photo_cells(photos: Mapping[int, bytes], product_id: int) -> list[Any]:
    if not photos:
        return []
    data = photos.get(product_id)
    return [_photo(data, _PHOTO_CELL) if data else ""]


def _photo_widths(
    photos: Mapping[int, bytes], width: float, shares: Sequence[float], *, at: int
) -> list[float]:
    """Column widths from shares of the page, making room for the photos before column `at`."""
    if not photos:
        return [width * share for share in shares]
    photo = _PHOTO_CELL + 10  # the cell's padding
    rest = [(width - photo) * share for share in shares]
    return [*rest[:at], photo, *rest[at:]]


def _shifted(photos: Mapping[int, bytes], columns: set[int], *, after: int) -> set[int]:
    """Column numbers moved one place right when a photo column comes before them."""
    return {column + 1 if photos and column >= after else column for column in columns}


def _photo(data: bytes, box: float) -> Image:
    """The photo scaled to fit a square of `box` points, keeping its shape."""
    pixels_wide, pixels_high = ImageReader(BytesIO(data)).getSize()
    scale = box / max(pixels_wide, pixels_high)
    return Image(BytesIO(data), width=pixels_wide * scale, height=pixels_high * scale)


def _product_detail(line: ProductLine, photo: bytes | None = None) -> list[Flowable]:
    width = A4[0] - 2 * _MARGIN
    status = text.tracking(line)
    color = VERDICT_COLORS.get(line.verdict) if line.verdict else None
    verdict = text.verdict(line.verdict)
    if color is not None:
        verdict = (
            f'<font color="{color.hexval().replace("0x", "#")}"><b>{_clean(verdict)}</b></font>'
        )
    else:
        verdict = _clean(verdict)
    header: list[Flowable] = [
        CondPageBreak(90 * mm),
        Spacer(0, 6),
        _Rule(color=LINE, thickness=0.6),
        Spacer(0, 6),
        _titled(
            photo,
            [
                Paragraph(_clean(line.name), _H3),
                Paragraph(
                    _clean(f"{line.store} · {status} · ")
                    + verdict
                    + _clean(f" · {_('Tracked since')} {text.day(line.tracked_since)}"),
                    _SMALL,
                ),
            ],
            width=width,
        ),
        Spacer(0, 6),
        _facts(
            [
                (_("Current price"), text.money(line.current_price, line.currency)),
                (_("Usual price"), text.money(line.usual_price, line.currency)),
                (_("vs usual"), text.percent(line.versus_usual)),
                (_("Lowest"), text.money(line.lowest_price, line.currency)),
                (_("Highest"), text.money(line.highest_price, line.currency)),
                (_("Target"), text.money(line.target_price, line.currency)),
            ]
        ),
    ]
    chart = _chart(line, width=width)
    if chart is not None:
        header.append(chart)
    parts: list[Flowable] = [KeepTogether(header)]
    if line.last_error:
        parts.append(Paragraph(_clean(_("Last problem: {error}", error=line.last_error)), _SMALL))
    changes = price_changes(line.history)
    if changes:
        listed = list(reversed(changes))[:_CHANGES_LISTED]
        rows = []
        for index, point in enumerate(listed):
            before = listed[index + 1].price if index + 1 < len(listed) else None
            difference = "-" if before is None else f"{point.price - before:+,.2f}"
            rows.append(
                [text.when(point.observed_at), text.money(point.price, line.currency), difference]
            )
        parts.append(Spacer(0, 6))
        parts.append(
            Paragraph(
                _clean(
                    _(
                        "Price changes ({shown} latest of {total})",
                        shown=len(listed),
                        total=len(changes),
                    )
                    if line.history_from is None
                    # Older checks were left out of the report: the count only covers these.
                    else _(
                        "Price changes since {when} UTC ({shown} latest of {total})",
                        when=text.when(line.history_from),
                        shown=len(listed),
                        total=len(changes),
                    )
                ),
                _SMALL,
            )
        )
        parts.append(
            _grid(
                [_("Date (UTC)"), _("Price"), _("Change")],
                rows,
                widths=[width * 0.4, width * 0.3, width * 0.3],
                right={1, 2},
            )
        )
    if line.alerts:
        parts.append(Spacer(0, 6))
        parts.append(Paragraph(_clean(_("Alerts")), _SMALL))
        parts.append(
            _grid(
                [_("Sent at (UTC)"), _("Reasons"), _("Price"), _("Delivery")],
                [
                    [
                        text.when(alert.created_at),
                        text.reasons(alert),
                        text.money(alert.price, line.currency),
                        text.delivery(alert),
                    ]
                    for alert in line.alerts[:_ALERTS_LISTED]
                ],
                widths=[width * 0.25, width * 0.4, width * 0.2, width * 0.15],
                right={2},
            )
        )
    return parts


def _titled(photo: bytes | None, title: list[Flowable], *, width: float) -> Flowable:
    """A product's name and details, with its photo on the left when there is one."""
    if photo is None:
        return KeepTogether(title)
    gap = 4 * mm
    table = Table(
        [[_photo(photo, _PHOTO_DETAIL), title]],
        colWidths=[_PHOTO_DETAIL + gap, width - _PHOTO_DETAIL - gap],
    )
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    return table


def _chart(line: ProductLine, *, width: float) -> Drawing | None:
    """The price over time, as steps: a price holds until the next change."""
    changes = price_changes(line.history)
    if len(line.history) < 2 or not changes:
        return None
    start = line.history[0].observed_at
    points: list[tuple[float, float]] = []
    for index, point in enumerate(changes):
        if index:
            points.append((_days(point.observed_at, start), float(changes[index - 1].price)))
        points.append((_days(point.observed_at, start), float(point.price)))
    points.append((_days(line.history[-1].observed_at, start), float(changes[-1].price)))

    height = 52 * mm
    drawing = Drawing(width, height)
    plot = LinePlot()
    plot.x, plot.y = 38, 18
    plot.width, plot.height = int(width - 70), int(height - 30)
    plot.data = [points]
    plot.lines[0].strokeColor = ACCENT
    plot.lines[0].strokeWidth = 1.6
    lowest = min(price for _x, price in points)
    highest = max(price for _x, price in points)
    pad = max((highest - lowest) * 0.15, highest * 0.02, 1.0)
    plot.yValueAxis.valueMin = max(lowest - pad, 0)
    plot.yValueAxis.valueMax = highest + pad
    plot.yValueAxis.labelTextFormat = lambda value: f"{value:,.0f}"
    plot.yValueAxis.labels.fontName = "Helvetica"
    plot.yValueAxis.labels.fontSize = 7
    plot.yValueAxis.labels.fillColor = MUTED
    plot.yValueAxis.strokeColor = LINE
    plot.yValueAxis.gridStrokeColor = LINE
    plot.yValueAxis.visibleGrid = True
    span = max(points[-1][0], 1)
    plot.xValueAxis.valueMin = 0
    plot.xValueAxis.valueMax = span
    plot.xValueAxis.valueSteps = [span * step / 4 for step in range(5)]
    plot.xValueAxis.labelTextFormat = lambda value: text.day(_moment(start, value))
    plot.xValueAxis.labels.fontName = "Helvetica"
    plot.xValueAxis.labels.fontSize = 7
    plot.xValueAxis.labels.fillColor = MUTED
    plot.xValueAxis.strokeColor = LINE
    drawing.add(plot)
    drawing.add(
        String(
            plot.x,
            height - 8,
            _clean(_("Price ({currency})", currency=line.currency or "-")),
            fontName="Helvetica",
            fontSize=7,
            fillColor=MUTED,
        )
    )
    return drawing


def _days(moment: datetime, start: datetime) -> float:
    return (moment - start).total_seconds() / 86400


def _moment(start: datetime, days: float) -> datetime:
    return start + timedelta(days=days)


class _Rule(Flowable):
    """A horizontal line across the frame."""

    def __init__(self, *, color: colors.Color = ACCENT, thickness: float = 2) -> None:
        super().__init__()
        self.color = color
        self.thickness = thickness

    def wrap(self, available_width: float, available_height: float) -> tuple[float, float]:
        self.width = available_width
        return available_width, self.thickness

    def draw(self) -> None:
        self.canv.setStrokeColor(self.color)
        self.canv.setLineWidth(self.thickness)
        self.canv.line(0, 0, self.width, 0)


def _clean(value: str) -> str:
    """Text for a Paragraph: markup escaped, and characters outside the built-in fonts
    (emoji, CJK) replaced so they never print as black boxes."""
    safe = value.encode("cp1252", errors="replace").decode("cp1252")
    return escape(safe)


def _build(
    story: list[Flowable],
    title: str,
    subject: str,
    generated_at: datetime,
    size: tuple[float, float],
) -> bytes:
    buffer = BytesIO()
    document = BaseDocTemplate(
        buffer,
        pagesize=size,
        leftMargin=_MARGIN,
        rightMargin=_MARGIN,
        topMargin=_MARGIN + 8 * mm,
        bottomMargin=_MARGIN + 4 * mm,
        title=f"{title}: {subject}" if subject else title,
        author="Price Monitor",
        creator="Price Monitor",
    )
    frame = Frame(
        document.leftMargin,
        document.bottomMargin,
        document.width,
        document.height,
        id="body",
        leftPadding=0,
        rightPadding=0,
        topPadding=0,
        bottomPadding=0,
    )
    footer_left = text.generated(generated_at)
    header_right = f"{title} · {subject}" if subject else title

    def decorate(canvas: Canvas, doc: BaseDocTemplate) -> None:
        width, height = size
        canvas.saveState()
        canvas.setFillColor(ACCENT)
        canvas.rect(0, height - 4, width, 4, stroke=0, fill=1)
        canvas.setFont("Helvetica-Bold", 8)
        canvas.setFillColor(INK)
        canvas.drawString(_MARGIN, height - _MARGIN + 2, "Price Monitor")
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(MUTED)
        canvas.drawRightString(
            width - _MARGIN, height - _MARGIN + 2, _clean_plain(header_right)[:110]
        )
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.5)
        canvas.line(_MARGIN, _MARGIN + 2, width - _MARGIN, _MARGIN + 2)
        canvas.drawString(_MARGIN, _MARGIN - 8, _clean_plain(footer_left))
        canvas.restoreState()

    document.addPageTemplates([PageTemplate(id="page", frames=[frame], onPage=decorate)])
    document.build(story, canvasmaker=_numbered_canvas(size))
    return buffer.getvalue()


def _clean_plain(value: str) -> str:
    return value.encode("cp1252", errors="replace").decode("cp1252")


def _numbered_canvas(size: tuple[float, float]) -> type[Canvas]:
    """A canvas that writes "Page X of Y" once it knows how many pages there are."""
    label = _("Page {page} of {pages}")

    class NumberedCanvas(Canvas):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._pages: list[dict[str, Any]] = []

        def showPage(self) -> None:
            self._pages.append(dict(self.__dict__))
            self._startPage()  # type: ignore[attr-defined]

        def save(self) -> None:
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                self.setFont("Helvetica", 8)
                self.setFillColor(MUTED)
                self.drawRightString(
                    size[0] - _MARGIN,
                    _MARGIN - 8,
                    label.format(page=self.getPageNumber(), pages=total),
                )
                super().showPage()
            super().save()

    return NumberedCanvas
