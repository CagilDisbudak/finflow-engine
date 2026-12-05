"""CSV (``csv`` module) and PDF (reportlab) export with bilingual headers and an educational disclaimer.

İki dilli başlıklar ve eğitim amaçlı uyarı notuyla CSV (``csv`` modülü) ve PDF (reportlab) dışa aktarma.
"""

from __future__ import annotations

import csv
import io
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any
from xml.sax.saxutils import escape

from django.conf import settings
from django.http import HttpResponse
from django.utils import timezone

from finflow_common.money import format_amount

DISCLAIMER = (
    "FinFlow – educational banking simulation. No real money is involved. / "
    "FinFlow – eğitim amaçlı bankacılık simülasyonu. Gerçek para içermez."
)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


@dataclass(frozen=True)
class Column:
    key: str
    header_en: str
    header_tr: str
    width: float = 1.0
    numeric: bool = False

    @property
    def header(self) -> str:
        return f"{self.header_en} / {self.header_tr}"


def cell_text(value: Any) -> str:
    """Render a value for export (money as 2-decimal strings, UTC timestamps). / Dışa aktarma için metin."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Decimal):
        return format_amount(value) if value == value.quantize(Decimal("0.01")) else f"{value:f}"
    if isinstance(value, datetime):
        aware = value if value.tzinfo else value.replace(tzinfo=UTC)
        return aware.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, list | tuple):
        return ", ".join(cell_text(v) for v in value)
    if isinstance(value, dict):
        return ", ".join(f"{k}={cell_text(v)}" for k, v in value.items())
    return str(value)


def _csv_safe(text: str) -> str:
    """Neutralise spreadsheet formula injection (non-numeric cells only). / Formül enjeksiyonunu önler."""
    if text and text.startswith(_FORMULA_PREFIXES):
        try:
            Decimal(text)
        except ArithmeticError:  # decimal.InvalidOperation
            return "'" + text
        return text
    return text


def render_csv(columns: Sequence[Column], rows: Iterable[dict[str, Any]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([c.header for c in columns])
    for row in rows:
        writer.writerow([_csv_safe(cell_text(row.get(c.key))) for c in columns])
    # UTF-8 BOM so spreadsheet apps show Turkish characters correctly. / Türkçe karakterler için BOM.
    return ("﻿" + buffer.getvalue()).encode("utf-8")


# --------------------------------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _fonts() -> tuple[str, str]:
    """Register a TTF with Turkish glyphs (bundled Bitstream Vera); fallback: Helvetica.

    Türkçe karakterleri içeren TTF yazı tipi (reportlab ile gelen Vera); bulunamazsa Helvetica.
    """
    import reportlab
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    font_dir = os.path.join(os.path.dirname(reportlab.__file__), "fonts")
    regular = settings.REPORT_PDF_FONT_PATH or os.path.join(font_dir, "Vera.ttf")
    bold = os.path.join(os.path.dirname(regular), "VeraBd.ttf") if not settings.REPORT_PDF_FONT_PATH else regular
    try:
        pdfmetrics.registerFont(TTFont("FinFlowSans", regular))
        pdfmetrics.registerFont(TTFont("FinFlowSans-Bold", bold if os.path.exists(bold) else regular))
        return "FinFlowSans", "FinFlowSans-Bold"
    except Exception:  # noqa: BLE001 - fonts are cosmetic
        return "Helvetica", "Helvetica-Bold"


def render_pdf(*, title: str, period: str, columns: Sequence[Column], rows: Iterable[dict[str, Any]],
               summary: Sequence[tuple[str, str]] = (), note: str | None = None) -> bytes:
    """Title, period, optional summary, table and a disclaimer footer on every page.

    Başlık, dönem, isteğe bağlı özet, tablo ve her sayfada eğitim amaçlı uyarı notu.
    """
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle

    regular, bold = _fonts()
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("FFTitle", parent=styles["Title"], fontName=bold, fontSize=16, leading=20)
    meta_style = ParagraphStyle("FFMeta", parent=styles["Normal"], fontName=regular, fontSize=9, leading=12)
    cell_style = ParagraphStyle("FFCell", parent=styles["Normal"], fontName=regular, fontSize=7, leading=9)
    num_style = ParagraphStyle("FFNum", parent=cell_style, alignment=2)
    head_style = ParagraphStyle("FFHead", parent=cell_style, fontName=bold, textColor=colors.white)

    buffer = io.BytesIO()
    page = landscape(A4)
    doc = SimpleDocTemplate(buffer, pagesize=page, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=14 * mm,
                            bottomMargin=16 * mm, title=title, author="FinFlow Reporting Service")

    def footer(canvas: Any, document: Any) -> None:
        canvas.saveState()
        canvas.setFont(regular, 7)
        canvas.setFillColor(colors.grey)
        canvas.drawString(12 * mm, 8 * mm, DISCLAIMER)
        canvas.drawRightString(page[0] - 12 * mm, 8 * mm, f"Page / Sayfa {document.page}")
        canvas.restoreState()

    story: list[Any] = [
        Paragraph(escape(title), title_style),
        Paragraph(escape(f"Period / Dönem: {period}"), meta_style),
        Paragraph(escape(f"Generated / Oluşturulma: {cell_text(timezone.now())}"), meta_style),
    ]
    for label, value in summary:
        story.append(Paragraph(f"<b>{escape(label)}:</b> {escape(value)}", meta_style))
    if note:
        story.append(Paragraph(escape(note), meta_style))
    story.append(Spacer(1, 4 * mm))

    total_width = page[0] - 24 * mm
    weight = sum(c.width for c in columns) or 1
    widths = [total_width * c.width / weight for c in columns]
    data = [[Paragraph(escape(c.header), head_style) for c in columns]]
    count = 0
    for row in rows:
        count += 1
        data.append([Paragraph(escape(cell_text(row.get(c.key))), num_style if c.numeric else cell_style)
                     for c in columns])
    if count == 0:
        data.append([Paragraph(escape("No data / Veri yok"), cell_style)] + [""] * (len(columns) - 1))
    table = LongTable(data, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f3a5f")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f2f5f9")]),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c8d0da")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    story.append(table)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()


def file_response(content: bytes, *, fmt: str, filename_base: str, truncated: bool = False) -> HttpResponse:
    stamp = timezone.now().strftime("%Y%m%d-%H%M%S")
    content_type = "text/csv; charset=utf-8" if fmt == "csv" else "application/pdf"
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{filename_base}-{stamp}.{fmt}"'
    response["Cache-Control"] = "no-store"
    if truncated:
        response["X-Report-Truncated"] = "true"
    return response


def export(fmt: str, *, title_en: str, title_tr: str, filename_base: str, period: str,
           columns: Sequence[Column], rows: list[dict[str, Any]], summary: Sequence[tuple[str, str]] = (),
           truncated: bool = False) -> HttpResponse:
    if fmt == "csv":
        return file_response(render_csv(columns, rows), fmt="csv", filename_base=filename_base, truncated=truncated)
    note = (f"Truncated to the first {len(rows)} rows. / İlk {len(rows)} satırla sınırlandırıldı."
            if truncated else None)
    pdf = render_pdf(title=f"{title_en} / {title_tr}", period=period, columns=columns, rows=rows,
                     summary=summary, note=note)
    return file_response(pdf, fmt="pdf", filename_base=filename_base, truncated=truncated)
