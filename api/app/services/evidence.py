"""Связи кадров с событиями и выборка доказательств визита."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..models import Evidence, EvidenceLink, IngestedEvent, ZoneVersion

# Кадр в нескольких событиях подписывается самым ранним значимым: cv кладёт кадр обнаружения и в yellow.fixed.
PRIORITY = ["yellow.detected", "yellow.fixed", "yellow.resolved", "visit.entered", "parking.session_closed",
            "visit.left", "visit.uncertain", "plate.updated", "recognition"]


def link(db: Session, ev: Evidence, *, ref_id: str, event_type: str, visit_id: str | None, module: str) -> None:
    if db.query(EvidenceLink).filter_by(evidence_id=ev.id, ref_id=ref_id).first() is None:
        db.add(EvidenceLink(evidence_id=ev.id, ref_id=ref_id, event_type=event_type, visit_id=visit_id,
                            module=module))


def for_visit(
    db: Session, visit_id: str, *, event_types: list[str] | None = None, kind: str | None = None,
    ok_only: bool = False, include_recognition: bool = False,
) -> list[tuple[Evidence, str]]:
    """Кадры визита без повторов, с типом события; по времени съёмки."""
    q = db.query(Evidence, EvidenceLink.event_type).join(EvidenceLink, EvidenceLink.evidence_id == Evidence.id)
    q = q.filter(EvidenceLink.visit_id == visit_id)
    if not include_recognition:
        q = q.filter(EvidenceLink.event_type != "recognition")
    if event_types:
        q = q.filter(EvidenceLink.event_type.in_(event_types))
    if kind:
        q = q.filter(Evidence.kind == kind)
    if ok_only:
        q = q.filter(Evidence.integrity == "ok")
    best: dict[str, tuple[Evidence, str]] = {}
    rank = {t: i for i, t in enumerate(PRIORITY)}
    for ev, et in q.all():
        cur = best.get(ev.id)
        if cur is None or rank.get(et, 99) < rank.get(cur[1], 99):
            best[ev.id] = (ev, et)
    return sorted(best.values(), key=lambda x: (x[0].captured_at is None, x[0].captured_at))


def event_types_for(db: Session, visit_id: str, *, kind: str, ok_only: bool = True) -> set[str]:
    q = db.query(EvidenceLink.event_type).join(Evidence, EvidenceLink.evidence_id == Evidence.id).filter(
        EvidenceLink.visit_id == visit_id, Evidence.kind == kind)
    if ok_only:
        q = q.filter(Evidence.integrity == "ok")
    return {t for (t,) in q.all()}


def visits_of(db: Session, evidence_id: str) -> list[tuple[str | None, str]]:
    return [(v, m) for v, m in db.query(EvidenceLink.visit_id, EvidenceLink.module).filter(
        EvidenceLink.evidence_id == evidence_id)]


# ───────────── Разметка кадра по фактическим данным CV ─────────────

def _parse(ts) -> datetime | None:
    if not isinstance(ts, str):
        return None
    try:
        d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _box(raw) -> list[float] | None:
    if not (isinstance(raw, list) and len(raw) == 4 and all(isinstance(v, (int, float)) for v in raw)):
        return None
    x1, y1, x2, y2 = (float(v) for v in raw)
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
        return None  # только нормированные координаты кадра (контракт v1)
    return [round(v, 5) for v in (x1, y1, x2, y2)]


def annotations(db: Session, items: list[Evidence]) -> dict[str, dict]:
    """Что AI видел на кадре — только из принятых событий CV, сохранённых без изменений.

    Рамка ТС и показания OCR берутся из события, у которого observed_at совпадает со временем съёмки
    кадра (±1 мс): cv-worker пишет кадр и событие из одного и того же сэмпла. Если кадр переиспользован
    другим событием (время не совпадает), рамка не рисуется. Зона — по версии, действовавшей в событии.
    Координаты рамки номера и уверенность детектора ТС контракт v1 не передаёт.
    """
    if not items:
        return {}
    links = db.query(EvidenceLink.evidence_id, EvidenceLink.ref_id).filter(
        EvidenceLink.evidence_id.in_([e.id for e in items])).all()
    events = {ev.event_id: ev for ev in db.query(IngestedEvent).filter(
        IngestedEvent.event_id.in_({r for _, r in links}), IngestedEvent.status == "accepted")}
    zone_cache: dict[tuple[str, int], list | None] = {}

    def zone_poly(zid, ver):
        if not isinstance(zid, str) or not isinstance(ver, int):
            return None
        if (zid, ver) not in zone_cache:
            zv = db.get(ZoneVersion, (zid, ver))
            poly = (zv.snapshot or {}).get("polygon") if zv else None
            zone_cache[(zid, ver)] = poly if isinstance(poly, list) and len(poly) >= 2 else None
        return zone_cache[(zid, ver)]

    by_ev: dict[str, list[IngestedEvent]] = {}
    for eid, ref in links:
        if ref in events:
            by_ev.setdefault(eid, []).append(events[ref])
    out: dict[str, dict] = {}
    for e in items:
        cands = sorted(by_ev.get(e.id, []), key=lambda x: x.event_id)
        if not cands:
            continue
        same_frame = [x for x in cands if e.captured_at is not None and
                      (t := _parse(x.envelope.get("observed_at"))) is not None and
                      abs((t - e.captured_at).total_seconds()) <= 0.001]
        src = same_frame[0] if same_frame else cands[0]
        env = src.envelope
        ann: dict = {"event_id": src.event_id, "event_type": src.type, "same_frame": bool(same_frame),
                     "zone": None, "vehicle": None, "plate": None}
        poly = zone_poly(env.get("zone_id"), env.get("zone_version"))
        if poly:
            ann["zone"] = {"id": env.get("zone_id"), "version": env.get("zone_version"), "polygon": poly}
        if same_frame:
            track = env.get("track") or {}
            box = _box(track.get("bbox"))
            if box and e.kind == "frame":
                tid = track.get("track_id")
                ann["vehicle"] = {"bbox": box, "track_id": tid if isinstance(tid, int) else None}
            pl = env.get("plate")
            if isinstance(pl, dict) and pl.get("status") in ("read", "unreadable", "pending"):
                conf = pl.get("confidence")
                ann["plate"] = {"status": pl["status"], "text": pl.get("text"),
                                "confidence": conf if isinstance(conf, (int, float)) else None}
        out[e.id] = ann
    return out
