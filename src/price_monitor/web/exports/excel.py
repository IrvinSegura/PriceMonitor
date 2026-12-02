"""The reports as Excel workbooks: a summary sheet, then one sheet per table, each an Excel
table (filters, banded rows) with frozen headers and real numbers and dates, so they sort,
filter and add up in Excel."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from typing import Any, cast

from openpyxl import Workbook
from openpyxl.drawing.image import Image as Picture
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.worksheet.worksheet import Worksheet

from price_monitor.web.exports import text
from price_monitor.web.exports.data import (
    MAX_HISTORY_POINTS,
    ProductLine,
    SubscriptionsReport,
    UserReport,
)
from price_monitor.web.i18n import gettext as _

logger = logging.getLogger(__name__)

_ACCENT = "4F46E5"
_INK = "111827"
_MUTED = "6B7280"
_SOFT = "EEF2FF"
_LINE = "E5E7EB"

_MONEY = "#,##0.00"
_PERCENT = '+0.0"%";-0.0"%";0.0"%"'
_DATE = "yyyy-mm-dd hh:mm"
_DAY = "yyyy-mm-dd"
_MAX_TEXT = 32767  # Excel's limit for one cell
# Product photos: the longest side in pixels, and the height of a row that holds one, in points.
_PHOTO_PIXELS = 72
_PHOTO_ROW = 60


@dataclass(frozen=True)
class Column:
    title: str
    width: float
    format: str | None = None


# Excel's limit of 1,048,576 rows a sheet, less the header.
_MAX_DATA_ROWS = 1_048_575


def user_workbook(report: UserReport, photos: Mapping[int, bytes] | None = None) -> bytes:
    person = report.person
    book = Workbook()
    summary = cast(Worksheet, book.active)
    summary.title = _sheet(_("Summary"))
    row = _title(summary, _("User report"), person.name, text.generated(report.generated_at))
    row = _facts(
        summary,
        row,
        _("Account"),
        [
            (_("Name"), person.name),
            (_("Email"), person.email or "-"),
            (_("Sign-in"), text.sign_in(person)),
            ("Telegram", _("Connected") if person.telegram else _("Not connected")),
            (_("Role"), text.role(person)),
            (_("Status"), text.account_status(person)),
            (_("Member since"), person.created_at),
        ],
    )
    _facts(
        summary,
        row + 1,
        _("Overview"),
        [
            (_("Products tracked"), len(report.products)),
            (_("Active"), report.active),
            (_("Paused"), len(report.products) - report.active),
            (_("With a target price"), report.with_target),
            (_("At or below the target"), report.targets_reached),
            (_("Real discounts now"), report.real_discounts),
            (_("Fake discounts now"), report.fake_discounts),
            (_("Price checks recorded"), report.checks),
            *_history_shown(report.history_from),
        ],
    )
    _widths(summary, [30, 46])

    _products_sheet(book, report.products, photos or {})
    _history_sheet(book, report.products)
    _alerts_sheet(book, report.products)
    return _save(book, person.name, _("User report"))


def subscriptions_workbook(
    report: SubscriptionsReport, photos: Mapping[int, bytes] | None = None
) -> bytes:
    photos = photos or {}
    book = Workbook()
    summary = cast(Worksheet, book.active)
    summary.title = _sheet(_("Summary"))
    row = _title(
        summary,
        _("Subscriptions report"),
        _("Every product each user tracks"),
        text.generated(report.generated_at),
    )
    row = _facts(
        summary,
        row,
        _("Overview"),
        [
            (_("Subscriptions"), len(report.lines)),
            (_("Active"), report.active),
            (_("Paused"), len(report.lines) - report.active),
            (_("Users"), report.users),
            (_("Products"), report.products),
            (_("At or below the target"), report.targets_reached),
            *_history_shown(report.history_from),
        ],
    )
    by_user: dict[str, list[ProductLine]] = {}
    for line in report.lines:
        by_user.setdefault(line.user, []).append(line.product)
    _table(
        summary,
        row + 1,
        "ByUser",
        [
            Column(_("User"), 30),
            Column(_("Subscriptions"), 16),
            Column(_("Active"), 12),
            Column(_("With a target price"), 20),
            Column(_("At or below the target"), 22),
        ],
        [
            [
                user,
                len(lines),
                sum(1 for p in lines if p.is_active),
                sum(1 for p in lines if p.target_price is not None),
                sum(1 for p in lines if p.target_reached),
            ]
            for user, lines in by_user.items()
        ],
        heading=_("By user"),
    )
    _widths(summary, [30, 46, 12, 20, 22])

    sheet = book.create_sheet(_sheet(_("Subscriptions")))
    _table(
        sheet,
        1,
        "Subscriptions",
        [
            Column("ID", 8),
            Column(_("User"), 24),
            Column(_("Email"), 28),
            *_photo_column(photos),
            *_PRODUCT_COLUMNS(),
        ],
        [
            [
                line.id,
                line.user,
                line.user_email or "",
                *_photo_cell(photos),
                *_product_cells(line.product),
            ]
            for line in report.lines
        ],
        link_column=3 + len(_photo_column(photos)) + len(_PRODUCT_COLUMNS()),
    )
    _place_photos(sheet, [line.product.product_id for line in report.lines], photos, column=4)
    _history_sheet(book, _unique(line.product for line in report.lines))
    return _save(book, _("Subscriptions"), _("Subscriptions report"))


def _history_shown(history_from: datetime | None) -> list[tuple[str, Any]]:
    """A line saying the price history starts later than the first check, when the report
    left older checks out: its changes cover only what is shown."""
    if history_from is None:
        return []
    return [
        (
            _("Price history shown"),
            _(
                "The newest {count} checks, since {when} UTC",
                count=f"{MAX_HISTORY_POINTS:,}",
                when=text.when(history_from),
            ),
        )
    ]


# Sheets shared by both reports


def _PRODUCT_COLUMNS() -> list[Column]:  # translated when called
    return [
        Column(_("Product"), 44),
        Column(_("Store"), 22),
        Column(_("Status"), 12),
        Column(_("Current price"), 15, _MONEY),
        Column(_("Currency"), 10),
        Column(_("Usual price"), 15, _MONEY),
        Column(_("vs usual"), 11, _PERCENT),
        Column(_("Lowest"), 14, _MONEY),
        Column(_("Highest"), 14, _MONEY),
        Column(_("Target"), 14, _MONEY),
        Column(_("At or below the target"), 14),
        Column(_("Verdict"), 20),
        Column(_("Tracked since"), 17, _DATE),
        Column(_("Last check"), 17, _DATE),
        Column(_("Problem"), 30),
        Column("URL", 40),
    ]


def _product_cells(line: ProductLine) -> list[Any]:
    return [
        line.name,
        line.store,
        text.tracking(line),
        _number(line.current_price),
        line.currency or "",
        _number(line.usual_price),
        _number(line.versus_usual),
        _number(line.lowest_price),
        _number(line.highest_price),
        _number(line.target_price),
        text.yes_no(line.target_reached) if line.target_price is not None else "-",
        text.verdict(line.verdict),
        line.tracked_since,
        line.last_checked,
        line.last_error or "",
        line.url,
    ]


def _products_sheet(
    book: Workbook, products: Sequence[ProductLine], photos: Mapping[int, bytes]
) -> None:
    sheet = book.create_sheet(_sheet(_("Products")))
    _table(
        sheet,
        1,
        "Products",
        [Column("ID", 8), *_photo_column(photos), *_PRODUCT_COLUMNS()],
        [[line.product_id, *_photo_cell(photos), *_product_cells(line)] for line in products],
        link_column=1 + len(_photo_column(photos)) + len(_PRODUCT_COLUMNS()),
    )
    _place_photos(sheet, [line.product_id for line in products], photos, column=2)


# A photo column only when there are photos to show.


def _photo_column(photos: Mapping[int, bytes]) -> list[Column]:
    return [Column(_("Photo"), 12)] if photos else []


def _photo_cell(photos: Mapping[int, bytes]) -> list[Any]:
    return [None] if photos else []


def _place_photos(
    sheet: Worksheet, product_ids: Sequence[int], photos: Mapping[int, bytes], *, column: int
) -> None:
    """Floats each product's photo over its cell in a table that starts on the first row."""
    if not photos:
        return
    letter = get_column_letter(column)
    for row, product_id in enumerate(product_ids, start=2):
        sheet.row_dimensions[row].height = _PHOTO_ROW
        for cell in sheet[row]:
            cell.alignment = Alignment(vertical="center", wrap_text=cell.alignment.wrap_text)
        data = photos.get(product_id)
        if data is None:
            continue
        picture = Picture(BytesIO(data))
        scale = _PHOTO_PIXELS / max(picture.width, picture.height)
        picture.width = round(picture.width * scale)
        picture.height = round(picture.height * scale)
        sheet.add_image(picture, f"{letter}{row}")


def _history_sheet(book: Workbook, products: Sequence[ProductLine]) -> None:
    """Every recorded check, product by product, with the change from the one before."""
    sheet = book.create_sheet(_sheet(_("Price history")))
    rows: list[list[Any]] = []
    for line in products:
        previous: Decimal | None = None
        for point in line.history:
            change = None if previous is None else point.price - previous
            rows.append(
                [
                    line.product_id,
                    line.name,
                    point.observed_at,
                    float(point.price),
                    point.currency or line.currency or "",
                    None if change is None else float(change),
                ]
            )
            previous = point.price
    if len(rows) > _MAX_DATA_ROWS:
        # More than a sheet can hold: the newest checks are the ones kept.
        logger.warning("The price history has %d checks; keeping the newest", len(rows))
        newest = sorted(rows, key=lambda values: values[2])[-_MAX_DATA_ROWS:]
        # Back to product by product, so each Change follows its own product's last price.
        rows = sorted(newest, key=lambda values: (values[0], values[2]))
    _table(
        sheet,
        1,
        "PriceHistory",
        [
            Column(_("Product ID"), 11),
            Column(_("Product"), 44),
            Column(_("Checked at (UTC)"), 18, _DATE),
            Column(_("Price"), 14, _MONEY),
            Column(_("Currency"), 10),
            Column(_("Change"), 14, '+#,##0.00;-#,##0.00;"-"'),
        ],
        rows,
    )


def _alerts_sheet(book: Workbook, products: Sequence[ProductLine]) -> None:
    sheet = book.create_sheet(_sheet(_("Alerts")))
    rows: list[list[Any]] = [
        [
            alert.created_at,
            line.name,
            text.reasons(alert),
            float(alert.price),
            line.currency or "",
            text.delivery(alert),
        ]
        for line in products
        for alert in line.alerts
    ]
    rows.sort(key=lambda row: row[0], reverse=True)
    _table(
        sheet,
        1,
        "Alerts",
        [
            Column(_("Sent at (UTC)"), 18, _DATE),
            Column(_("Product"), 44),
            Column(_("Reasons"), 36),
            Column(_("Price"), 14, _MONEY),
            Column(_("Currency"), 10),
            Column(_("Delivery"), 14),
        ],
        rows,
    )


# Layout helpers


def _title(sheet: Worksheet, kind: str, title: str, subtitle: str) -> int:
    """The heading of a summary sheet; returns the next free row."""
    sheet["A1"] = "PRICE MONITOR · " + kind.upper()
    sheet["A1"].font = Font(bold=True, size=9, color=_ACCENT)
    sheet["A2"] = title
    sheet["A2"].font = Font(bold=True, size=18, color=_INK)
    sheet["A3"] = subtitle
    sheet["A3"].font = Font(size=10, color=_MUTED)
    sheet.row_dimensions[2].height = 28
    for column in range(1, 3):
        sheet.cell(row=4, column=column).border = Border(bottom=Side(style="thick", color=_ACCENT))
    sheet.sheet_view.showGridLines = False
    return 6


def _facts(sheet: Worksheet, row: int, heading: str, facts: list[tuple[str, Any]]) -> int:
    """A two-column block of labels and values under a heading; returns the next free row."""
    _heading(sheet, row, heading)
    row += 1
    thin = Side(style="thin", color=_LINE)
    for label, value in facts:
        label_cell = sheet.cell(row=row, column=1, value=label)
        label_cell.font = Font(color=_MUTED)
        value_cell = _write(sheet, row, 2, value)
        value_cell.font = Font(bold=True, color=_INK)
        value_cell.alignment = Alignment(horizontal="left")
        if isinstance(value, datetime):
            value_cell.number_format = _DATE
        for cell in (label_cell, value_cell):
            cell.border = Border(bottom=thin)
        row += 1
    return row + 1


def _heading(sheet: Worksheet, row: int, heading: str) -> None:
    cell = sheet.cell(row=row, column=1, value=heading)
    cell.font = Font(bold=True, size=12, color=_INK)


def _table(
    sheet: Worksheet,
    row: int,
    name: str,
    columns: list[Column],
    rows: list[list[Any]],
    *,
    heading: str | None = None,
    link_column: int | None = None,
) -> int:
    """An Excel table with a styled header; returns the next free row."""
    if heading:
        _heading(sheet, row, heading)
        row += 1
    header_row = row
    for index, column in enumerate(columns, start=1):
        cell = sheet.cell(row=row, column=index, value=column.title)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=_ACCENT)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    sheet.row_dimensions[row].height = 30
    for values in rows:
        row += 1
        for index, (column, value) in enumerate(zip(columns, values, strict=True), start=1):
            cell = _write(sheet, row, index, value)
            if column.format and value is not None:
                cell.number_format = column.format
            if index == link_column and value:
                cell.hyperlink = str(value)
                cell.font = Font(color=_ACCENT, underline="single")
    if rows:
        reference = f"A{header_row}:{get_column_letter(len(columns))}{row}"
        table = Table(displayName=name, ref=reference)
        table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
        sheet.add_table(table)
    else:
        row += 1
        sheet.cell(row=row, column=1, value=_("Nothing to show yet.")).font = Font(
            italic=True, color=_MUTED
        )
    if header_row == 1:
        sheet.freeze_panes = "A2"
        _widths(sheet, [column.width for column in columns])
    return row + 2


def _widths(sheet: Worksheet, widths: Sequence[float]) -> None:
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def _write(sheet: Worksheet, row: int, column: int, value: Any) -> Any:
    """Writes a value people typed (product and user names, errors) as data, never a formula:
    openpyxl stores any text starting with "=" as one, and "=HYPERLINK(...)" or
    "=WEBSERVICE(...)" in a product name would run on the admin's computer."""
    cell = sheet.cell(row=row, column=column, value=_cell_value(value))
    if isinstance(cell.value, str) and cell.data_type == "f":
        cell.data_type = "s"
    return cell


def _cell_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, str):
        return value[:_MAX_TEXT]
    return value


def _number(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _sheet(title: str) -> str:
    # Excel refuses these characters in sheet names and cuts them at 31.
    for character in "[]:*?/\\":
        title = title.replace(character, " ")
    return title[:31]


def _unique(products: Any) -> list[ProductLine]:
    seen: dict[int, ProductLine] = {}
    for product in products:
        seen.setdefault(product.product_id, product)
    return list(seen.values())


def _save(book: Workbook, subject: str, title: str) -> bytes:
    book.properties.title = f"{title}: {subject}"
    book.properties.creator = "Price Monitor"
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()
