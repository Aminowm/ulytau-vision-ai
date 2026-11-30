"""XLSX-выгрузки (openpyxl): карточка нарушения с кадрами, журнал Y, сводный отчёт Y, журнал P.
Заголовки — на языке пользователя (kk/ru). Тестовые данные и ускорение помечаются в файле.
"""
from __future__ import annotations

import io
from typing import Any

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from PIL import Image as PILImage
from sqlalchemy.orm import Session

from ..config import get_settings
from ..i18n import fmt_dt, fmt_duration, local_tz, plate_label, t
from ..models import Camera, ParkingSession, YellowViolation, Zone
from .evidence import for_visit

BOLD = Font(bold=True)
HEAD_FILL = PatternFill("solid", fgColor="E8EDF5")
WARN_FONT = Font(bold=True, color="B42318")


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _neutralize(wb: Workbook) -> None:
    """Защита от инъекции формул: openpyxl сохраняет строку «=…» как формулу. Данные (названия зон,
    камер, номер, введённый вручную) приходят от пользователей — пишем их как текст."""
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith(_FORMULA_START):
                    c.value = "\u2019" + c.value  # видимый апостроф-префикс, Excel не вычисляет
                    c.data_type = "s"


def _xlsx_bytes(wb: Workbook) -> bytes:
    _neutralize(wb)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _header(ws, cols: list[str]) -> None:
    ws.append(cols)
    for i, _ in enumerate(cols, 1):
        c = ws.cell(row=ws.max_row, column=i)
        c.font = BOLD
        c.fill = HEAD_FILL
        c.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = ws.cell(row=ws.max_row + 1, column=1)


def _autowidth(ws, min_w: int = 10, max_w: int = 48) -> None:
    widths: dict[int, int] = {}
    for row in ws.iter_rows():
        for c in row:
            if c.value is not None:
                widths[c.column] = max(widths.get(c.column, 0), len(str(c.value)))
    for col, w in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = max(min_w, min(max_w, w + 2))


def _names(db: Session) -> tuple[dict[str, Camera], dict[str, Zone]]:
    return {c.id: c for c in db.query(Camera)}, {z.id: z for z in db.query(Zone)}


def _status(locale: str, s: str) -> str:
    return t(locale, f"status.{s}")


# ───────────────────────── Y: карточка ─────────────────────────


def violation_card(db: Session, v: YellowViolation, locale: str) -> bytes:
    cams, zones = _names(db)
    cam, zn = cams.get(v.camera_id), zones.get(v.zone_id)
    wb = Workbook()
    ws = wb.active
    ws.title = "Card"
    ws.append([t(locale, "card.title", id=v.id)])
    ws["A1"].font = Font(bold=True, size=14)
    if v.synthetic:
        ws.append([t(locale, "test_data")])
        ws.cell(row=ws.max_row, column=1).font = WARN_FONT
    ws.append([])
    rows = [
        (t(locale, "col.plate"), plate_label(v.plate_status, v.plate_text, locale)),
        (t(locale, "col.confidence"), f"{v.plate_confidence:.2f}" if v.plate_confidence is not None else "—"),
        (t(locale, "col.status"), _status(locale, v.status)),
        (t(locale, "col.detected_at"), fmt_dt(v.detected_at)),
        (t(locale, "col.fixed_at"), fmt_dt(v.fixed_at)),
        (t(locale, "col.resolved_at"), fmt_dt(v.resolved_at)),
        (t(locale, "col.camera"), f"{cam.name if cam else v.camera_id} ({v.camera_id})"),
        (t(locale, "col.address"), (zn.address if zn and zn.address else (cam.address if cam else "")) or "—"),
        (t(locale, "col.zone"), f"{zn.name if zn else v.zone_id} (v{v.zone_version})"),
        (t(locale, "col.evidence"),
         t(locale, "evidence.complete") if v.evidence_complete else t(locale, "evidence.incomplete")),
    ]
    for k, val in rows:
        ws.append([k, val])
        ws.cell(row=ws.max_row, column=1).font = BOLD
    if not v.evidence_complete:
        ws.cell(row=ws.max_row, column=2).font = WARN_FONT
    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 60

    # Кадры: обнаружение и фиксация (Y4)
    root = get_settings().evidence_dir
    evs = for_visit(db, v.visit_id, event_types=["yellow.detected", "yellow.fixed"], ok_only=True)
    row = ws.max_row + 2
    for ev, et in evs:
        label = t(locale, "card.frame_detected" if et == "yellow.detected" else "card.frame_fixed")
        ws.cell(row=row, column=1, value=f"{label} · {ev.kind} · {fmt_dt(ev.captured_at)}").font = BOLD
        try:
            with PILImage.open(root / ev.path) as im:
                im = im.convert("RGB")
                im.thumbnail((640, 360) if ev.kind == "frame" else (320, 120))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=85)
                buf.seek(0)
                img = XLImage(buf)
                img.anchor = f"A{row + 1}"
                ws.add_image(img)
                row += int(im.height / 20) + 3
        except OSError:
            ws.cell(row=row + 1, column=1, value="—")
            row += 3
    return _xlsx_bytes(wb)


# ───────────────────────── Y: журнал ─────────────────────────


def violations_journal(db: Session, rows: list[YellowViolation], locale: str) -> bytes:
    cams, zones = _names(db)
    wb = Workbook()
    ws = wb.active
    ws.title = "Violations"
    if any(v.synthetic for v in rows):
        ws.append([t(locale, "test_data")])
        ws.cell(row=1, column=1).font = WARN_FONT
    _header(ws, ["№", t(locale, "col.plate"), t(locale, "col.status"), t(locale, "col.detected_at"),
                 t(locale, "col.fixed_at"), t(locale, "col.resolved_at"), t(locale, "col.camera"),
                 t(locale, "col.address"), t(locale, "col.zone"), t(locale, "col.confidence"),
                 t(locale, "col.evidence")])
    for v in rows:
        cam, zn = cams.get(v.camera_id), zones.get(v.zone_id)
        ws.append([
            v.id, plate_label(v.plate_status, v.plate_text, locale), _status(locale, v.status),
            fmt_dt(v.detected_at), fmt_dt(v.fixed_at), fmt_dt(v.resolved_at),
            cam.name if cam else v.camera_id, cam.address if cam else "", zn.name if zn else v.zone_id,
            round(v.plate_confidence, 3) if v.plate_confidence is not None else None,
            t(locale, "evidence.complete") if v.evidence_complete else t(locale, "evidence.incomplete"),
        ])
    _autowidth(ws)
    return _xlsx_bytes(wb)


# ───────────────────────── Y: сводный отчёт ─────────────────────────


def yellow_summary(db: Session, data: dict[str, Any], locale: str, has_synthetic: bool) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = t(locale, "report.summary")[:31]
    ws.append([t(locale, "report.title")])
    ws["A1"].font = Font(bold=True, size=14)
    if has_synthetic:
        ws.append([t(locale, "test_data")])
        ws.cell(row=ws.max_row, column=1).font = WARN_FONT
    p = data["period"]
    ws.append([t(locale, "col.period"), f"{p['from'] or '—'} … {p['to'] or '—'} ({p['granularity']})"])
    ws.append([])
    tot, share = data["totals"], data["resolved_share"]
    for k, v in [
        (t(locale, "report.total"), tot["total"]),
        (t(locale, "status.detected"), tot["detected"]),
        (t(locale, "status.resolved"), tot["resolved"]),
        (t(locale, "status.fixed"), tot["fixed"]),
        (t(locale, "report.resolved_share"),
         f"{share['value'] * 100:.1f}% ({share['numerator']}/{share['denominator']})"
         if share["value"] is not None else t(locale, "report.no_data")),
        (t(locale, "report.repeat"), data["repeat_offenders_count"]),
    ]:
        ws.append([k, v])
        ws.cell(row=ws.max_row, column=1).font = BOLD
    ws.append([])
    ws.append([t(locale, "report.definitions", tz=p["timezone"])])
    ws.cell(row=ws.max_row, column=1).alignment = Alignment(wrap_text=True)
    ws.column_dimensions["A"].width = 44
    ws.column_dimensions["B"].width = 36

    cols = ["total", "detected", "resolved", "fixed"]
    heads = [t(locale, "col.count"), t(locale, "status.detected"), t(locale, "status.resolved"),
             t(locale, "status.fixed")]

    s2 = wb.create_sheet(t(locale, "report.by_period")[:31])
    _header(s2, [t(locale, "col.period"), *heads])
    for r in data["series"]:
        s2.append([r["bucket"], *[r[c] for c in cols]])
    _autowidth(s2)

    s3 = wb.create_sheet(t(locale, "report.by_camera")[:31])
    _header(s3, [t(locale, "col.camera"), *heads])
    for r in data["by_camera"]:
        s3.append([r["name"], *[r[c] for c in cols]])
    _autowidth(s3)

    s4 = wb.create_sheet(t(locale, "report.by_hour")[:31])
    _header(s4, [t(locale, "col.hour"), *heads])
    for r in data["by_hour"]:
        s4.append([f"{r['hour']:02d}:00", *[r[c] for c in cols]])
    _autowidth(s4)

    s5 = wb.create_sheet(t(locale, "report.repeat")[:31])
    _header(s5, [t(locale, "col.plate"), t(locale, "col.count"), t(locale, "col.detected_at")])
    for r in data["repeat_offenders"]:
        from datetime import datetime

        s5.append([r["plate"], r["count"], fmt_dt(datetime.fromisoformat(r["last_at"]))])
    _autowidth(s5)
    return _xlsx_bytes(wb)


# ───────────────────────── P: журнал ─────────────────────────


def parking_journal(db: Session, rows: list[ParkingSession], delivery: dict[str, str], locale: str) -> bytes:
    _, zones = _names(db)
    wb = Workbook()
    ws = wb.active
    ws.title = "Parking"
    ws.append([t(locale, "parking.export_title")])
    ws["A1"].font = Font(bold=True, size=14)
    if any(s.synthetic for s in rows):
        ws.append([t(locale, "test_data")])
        ws.cell(row=ws.max_row, column=1).font = WARN_FONT
    scales = sorted({s.time_scale for s in rows if s.time_scale and s.time_scale > 1})
    for k in scales:
        ws.append([t(locale, "demo_scale", k=f"{k:g}")])
        ws.cell(row=ws.max_row, column=1).font = WARN_FONT
    ws.append([f"TZ: {local_tz()}"])
    _header(ws, [t(locale, "col.plate"), t(locale, "col.zone"), t(locale, "col.entry_at"),
                 t(locale, "col.exit_at"), t(locale, "col.duration"), t(locale, "col.paid"),
                 t(locale, "col.amount"), t(locale, "col.tariff"), t(locale, "col.status"),
                 t(locale, "col.delivery")])
    total = 0
    for s in rows:
        zn = zones.get(s.zone_id)
        total += s.amount_kzt or 0
        tariff = (f"{(s.tariff_free_ms or 0) // 60000} {t(locale, 'dur.min')} / {s.tariff_rate_kzt} ₸"
                  if s.tariff_rate_kzt is not None else "—")
        if s.time_scale and s.time_scale > 1:
            tariff += f" · ×{s.time_scale:g}"
        ws.append([
            plate_label(s.plate_status, s.plate_text, locale), zn.name if zn else s.zone_id,
            fmt_dt(s.entry_at), fmt_dt(s.exit_at), fmt_duration(s.duration_ms, locale),
            fmt_duration(s.paid_ms, locale), s.amount_kzt, tariff, _status(locale, s.status),
            t(locale, f"delivery.{delivery.get(s.id, 'none')}") if delivery.get(s.id, "none") != "none" else "—",
        ])
    ws.append([])
    ws.append(["", "", "", "", "", "Σ", total])
    ws.cell(row=ws.max_row, column=6).font = BOLD
    ws.cell(row=ws.max_row, column=7).font = BOLD
    _autowidth(ws)
    return _xlsx_bytes(wb)
