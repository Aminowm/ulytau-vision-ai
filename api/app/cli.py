"""CLI: python -m app.cli <команда>

  migrate                       — применить миграции
  create-user USER ROLE         — создать пользователя (пароль из UV_NEW_PASSWORD или запрос)
  seed-test-data                — ЯВНО ПОМЕЧЕННЫЕ тестовые данные для проверки интерфейса.
                                  Все записи synthetic=True, кадры — нарисованные заглушки с надписью
                                  «ТЕСТОВЫЕ ДАННЫЕ». Это не результат ИИ и не показывается жюри как таковой.
  purge-test-data               — удалить все тестовые (synthetic) записи
  api-doc                       — таблица маршрутов для docs/API.md из OpenAPI
  purge-evidence --days N       — удалить JPEG старше N дней (политика хранения; --dry-run — только подсчёт)
  send-test-mail ADDRESS        — одно проверочное письмо через настроенный SMTP (без данных журналов)
  set-password USER             — сменить пароль (скрытый ввод или UV_NEW_PASSWORD) и завершить все сессии
  backup DIR [--keep N]         — архив БД (online-backup), кадров и опорных снимков с SHA-256 (docs/BACKUP.md)
  verify-backup ARCHIVE         — проверить архив: состав, контрольные суммы, целостность БД
  restore ARCHIVE [--force]     — восстановить в UV_DATA_DIR (стенд остановлен; прежние данные → pre-restore-*)
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import io
import os
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw

from .config import get_settings
from .db import SessionLocal, get_engine
from .migrate import upgrade
from .models import (
    ROLES,
    AuditLog,
    CabinetRecord,
    Camera,
    Delivery,
    Evidence,
    EvidenceLink,
    FeedItem,
    IngestedEvent,
    ParkingSession,
    Recognition,
    User,
    YellowViolation,
    YellowVisit,
    Zone,
    ZoneVersion,
)
from .security import hash_password
from .services import ingest, settings_store
from .tariff import compute

TEST_LABEL = "ТЕСТОВЫЕ ДАННЫЕ · СЫНАҚ ДЕРЕКТЕРІ · TEST DATA"


def cmd_create_user(args) -> int:
    pw = os.environ.get("UV_NEW_PASSWORD") or getpass.getpass("Пароль (≥10 символов): ")
    if len(pw) < 10:
        print("Пароль короче 10 символов", file=sys.stderr)
        return 2
    if args.role not in ROLES:
        print(f"Роль: {', '.join(ROLES)}", file=sys.stderr)
        return 2
    upgrade(get_engine())
    db = SessionLocal()
    if db.query(User).filter_by(username=args.username).one_or_none():
        print("Пользователь существует", file=sys.stderr)
        return 1
    db.add(User(username=args.username, password_hash=hash_password(pw), role=args.role,
                display_name=args.display_name or args.username, locale=args.locale))
    db.commit()
    print(f"OK: {args.username} ({args.role})")
    return 0


def _placeholder(path_rel: str, title: str, size=(1280, 720), plate: str | None = None, box=None) -> str:
    """Рисованный кадр-заглушка. Не изображение с камеры."""
    w, h = size
    img = Image.new("RGB", size, (38, 44, 56))
    d = ImageDraw.Draw(img)
    for y in range(0, h, 40):
        d.line([(0, y), (w, y)], fill=(46, 53, 66))
    d.rectangle([0, 0, w, 56], fill=(180, 35, 24))
    d.text((16, 18), TEST_LABEL, fill=(255, 255, 255))
    d.text((16, h - 32), title, fill=(200, 205, 215))
    if box:
        x1, y1, x2, y2 = [int(v * s) for v, s in zip(box, (w, h, w, h))]
        d.rectangle([x1, y1, x2, y2], outline=(250, 200, 60), width=4)
        if plate:
            px, py = (x1 + x2) // 2 - 60, y2 - 40
            d.rectangle([px, py, px + 120, py + 28], fill=(245, 245, 245), outline=(20, 20, 20))
            d.text((px + 12, py + 8), plate, fill=(10, 10, 10))
    root = get_settings().evidence_dir
    p = root / path_rel
    p.parent.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    p.write_bytes(buf.getvalue())
    return hashlib.sha256(buf.getvalue()).hexdigest()


def _snapshot(camera_id: str, title: str) -> None:
    p = get_settings().snapshot_dir / f"{camera_id}.jpg"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp_rel = f"_snap_{camera_id}.jpg"
    _placeholder(tmp_rel, title)
    (get_settings().evidence_dir / tmp_rel).replace(p)


def cmd_seed(args) -> int:
    upgrade(get_engine())
    db = SessionLocal()
    rnd = random.Random(42)
    cams = [
        ("test-y-01", "yellow", "ТЕСТ · Камера Y1", "ТЕСТ · ул. Примерная, 1"),
        ("test-y-02", "yellow", "ТЕСТ · Камера Y2", "ТЕСТ · ул. Примерная, 2"),
        ("test-p-01", "parking", "ТЕСТ · Парковка P1", "ТЕСТ · пл. Примерная"),
    ]
    for cid, module, name, addr in cams:
        if not db.get(Camera, cid):
            db.add(Camera(id=cid, module=module, name=name, address=addr))
        _snapshot(cid, f"{name} — опорный кадр-заглушка")
    db.commit()

    def zone(cid, module, name, poly):
        z = db.query(Zone).filter_by(camera_id=cid, name=name).one_or_none()
        if z:
            return z
        z = Zone(id=f"zn_test_{cid[-4:]}_{len(name)}", camera_id=cid, module=module, name=name, kind="polygon",
                 points=poly, polygon=poly, version=1, address="")
        db.add(z)
        db.flush()
        db.add(ZoneVersion(zone_id=z.id, version=1, snapshot={"polygon": poly, "name": name}))
        db.commit()
        return z

    zy1 = zone("test-y-01", "yellow", "ТЕСТ · Зона A", [[0.05, 0.62], [0.55, 0.62], [0.55, 0.78], [0.05, 0.78]])
    zy2 = zone("test-y-02", "yellow", "ТЕСТ · Зона B", [[0.40, 0.55], [0.95, 0.55], [0.95, 0.70], [0.40, 0.70]])
    zp = zone("test-p-01", "parking", "ТЕСТ · Платная зона", [[0.1, 0.3], [0.9, 0.3], [0.9, 0.9], [0.1, 0.9]])
    pset = settings_store.get(db, "parking")
    free_ms, rate = round(pset.value["free_min"] * 60_000), pset.value["rate_kzt"]

    now = datetime.now(timezone.utc).replace(microsecond=0)
    plates = [f"{n:03d}TST{r:02d}" for n, r in [(101, 2), (202, 2), (303, 2), (404, 2), (505, 2)]]
    n_ok = 0
    seq = 0

    def ev(type_, cam, z, visit, at, plate, payload=None, frames=(), ts=1):
        nonlocal seq, n_ok
        seq += 1
        evidence = []
        for kind in frames:
            rel = f"test/{visit}/{type_}-{kind}-{seq}.jpg"
            sha = _placeholder(rel, f"{type_} · {at.isoformat()}", plate=plate if plate else None,
                               box=(0.2, 0.5, 0.45, 0.8))
            evidence.append({"evidence_id": f"ev_test_{seq}_{kind}", "kind": kind, "path": rel, "sha256": sha,
                             "captured_at": at.isoformat()})
        env = {
            "schema": "ulytau.event.v1", "event_id": f"evt_test_{visit}_{type_}", "type": type_,
            "camera_id": cam, "camera_epoch": 1, "zone_id": z.id, "zone_version": 1, "visit_id": visit,
            "observed_at": at.isoformat(), "source_kind": "file", "time_scale": ts,
            # рамка совпадает с прямоугольником, нарисованным на кадре-заглушке (тестовые данные, не ИИ)
            "track": {"track_id": seq, "bbox": [0.2, 0.5, 0.45, 0.8]},
            "plate": {"status": "read", "text": plate, "raw": plate, "confidence": 0.0, "votes": 0}
            if plate else {"status": "unreadable", "text": None, "raw": None, "confidence": 0.0, "votes": 0},
            "evidence": evidence, "payload": payload or {},
        }
        r = ingest.ingest_event(db, env, synthetic=True)
        n_ok += r.status in ("accepted", "duplicate")

    for i in range(args.count):
        cam, z = (("test-y-01", zy1) if i % 3 else ("test-y-02", zy2))
        start = now - timedelta(days=rnd.randint(0, 20), hours=rnd.randint(0, 23), minutes=rnd.randint(0, 59))
        plate = rnd.choice(plates) if rnd.random() > 0.15 else None
        visit = f"vis_test_y_{i}"
        outcome = rnd.choices(["passed", "resolved", "fixed"], [3, 2, 2])[0]
        ev("visit.entered", cam, z, visit, start, plate, {"entered_at": start.isoformat()}, ("frame",))
        if outcome == "passed":
            left = start + timedelta(seconds=rnd.randint(3, 40))
            ev("visit.left", cam, z, visit, left, plate, {"left_at": left.isoformat()})
            continue
        det = start + timedelta(seconds=121)
        ev("yellow.detected", cam, z, visit, det, plate, {"still_since": start.isoformat(), "threshold_s": 120},
           ("frame", "plate_crop"))
        if outcome == "resolved":
            left = det + timedelta(seconds=rnd.randint(10, 59))
            ev("yellow.resolved", cam, z, visit, left, plate, {"left_at": left.isoformat()})
        else:
            fix = det + timedelta(seconds=60)
            ev("yellow.fixed", cam, z, visit, fix, plate, {"fixed_at": fix.isoformat(), "fix_window_s": 60},
               ("frame", "plate_crop"))

    for i in range(args.count):
        start = now - timedelta(days=rnd.randint(0, 20), hours=rnd.randint(0, 23))
        dur_ms = rnd.choice([5, 12, 15, 16, 40, 75, 76, 135, 185, 300]) * 60_000 + rnd.randint(0, 59_000)
        end = start + timedelta(milliseconds=dur_ms)
        r = compute(dur_ms, free_ms, rate)
        plate = rnd.choice(plates) if rnd.random() > 0.1 else None
        visit = f"vis_test_p_{i}"
        ev("visit.entered", "test-p-01", zp, visit, start, plate, {"entered_at": start.isoformat()}, ("frame",))
        ev("parking.session_closed", "test-p-01", zp, visit, end, plate, {
            "entry_at": start.isoformat(), "exit_at": end.isoformat(), "duration_ms": dur_ms,
            "real_duration_ms": dur_ms, "paid_ms": r.paid_ms, "amount_kzt": r.amount_kzt,
            "tariff": {"free_ms": free_ms, "rate_kzt": rate, "version": pset.version}}, ("frame",))
    # пара открытых стоянок для «занято»
    for i in range(2):
        start = now - timedelta(minutes=10 + i * 7)
        ev("visit.entered", "test-p-01", zp, f"vis_test_p_open_{i}", start, plates[i], {}, ("frame",))
    print(f"Тестовые данные: {n_ok} событий принято (synthetic=True, помечены «ТЕСТ»).")
    return 0


def cmd_purge(_args) -> int:
    upgrade(get_engine())
    db = SessionLocal()
    test_sessions = [s.id for s in db.query(ParkingSession).filter(ParkingSession.synthetic.is_(True))]
    db.query(CabinetRecord).filter(CabinetRecord.session_id.in_(test_sessions)).delete(synchronize_session=False)
    test_ev = [e.id for e in db.query(Evidence).filter(Evidence.synthetic.is_(True))]
    db.query(EvidenceLink).filter(EvidenceLink.evidence_id.in_(test_ev)).delete(synchronize_session=False)
    for m in (Delivery, FeedItem, Evidence, Recognition, YellowViolation, YellowVisit, ParkingSession,
              IngestedEvent):
        db.query(m).filter(m.synthetic.is_(True)).delete(synchronize_session=False)
    test_zones = [z.id for z in db.query(Zone).filter(Zone.camera_id.like("test-%"))]
    db.query(ZoneVersion).filter(ZoneVersion.zone_id.in_(test_zones)).delete(synchronize_session=False)
    db.query(Zone).filter(Zone.id.in_(test_zones)).delete(synchronize_session=False)
    db.query(Camera).filter(Camera.id.like("test-%")).delete(synchronize_session=False)
    db.commit()
    import shutil

    shutil.rmtree(get_settings().evidence_dir / "test", ignore_errors=True)
    print("Тестовые данные удалены.")
    return 0


def cmd_purge_evidence(args) -> int:
    from .services import retention

    upgrade(get_engine())
    db = SessionLocal()
    print(retention.purge(db, args.days, dry_run=args.dry_run))
    return 0


def cmd_api_doc(_args) -> int:
    """docs/API.md из OpenAPI — таблица всегда совпадает с кодом."""
    from .main import create_app

    spec = create_app(run_delivery=False).openapi()
    out = [
        "# API ULYTAU VISION",
        "",
        "> Сгенерировано из OpenAPI: `cd api && .venv/bin/python -m app.cli api-doc > ../docs/API.md`.",
        "> Интерактивная схема в работающем приложении — `/api/docs` (снаружи закрыта Caddy).",
        "> `/internal/v1/*` — только для cv-worker (заголовок `X-Worker-Token`); согласование формы — "
        "[CONTRACT_GAPS.md](CONTRACT_GAPS.md).",
        "",
        "Все `/api/v1` требуют сессию (cookie `uv_session`, имя меняется `UV_SESSION_COOKIE`, HttpOnly); "
        "изменяющие запросы — заголовок "
        "`X-CSRF-Token` из ответа `/auth/login` или `/auth/me`. Ошибки — "
        '`{"error": {"code", "message_key", "details"?}}`, `message_key` переводится в UI (kk/ru). '
        "Время — ISO-8601 UTC с миллисекундами; даты фильтров `YYYY-MM-DD` — местные (Asia/Almaty), `to` "
        "включительно. Пагинация — `cursor` + `limit` (≤ 500), ответ `{items, next_cursor, total}`. "
        "Таблица журнала и её XLSX строятся одной серверной функцией фильтров.",
        "",
        "Кадры в `evidence[]` карточки, визита и стоянки содержат `annotation` (или `null`): "
        "`{event_id, event_type, same_frame, zone: {id, version, polygon} | null, "
        "vehicle: {bbox: [x1, y1, x2, y2] в долях кадра, track_id} | null, plate: {status, text, confidence} | null}`. "
        "Источник — принятое событие CV без изменений; рамка ТС и OCR — только если событие снято с этого же кадра "
        "(`same_frame`). Рамки номерной пластины и уверенности детектора ТС контракт v1 не передаёт "
        "(предложение — [CV_VISUAL_CONTRACT.md](CV_VISUAL_CONTRACT.md)).",
        "",
        "| Метод | Путь | Назначение |",
        "|---|---|---|",
    ]
    for path, ops in spec["paths"].items():
        for method, op in ops.items():
            doc = (op.get("description") or op.get("summary") or "").strip().splitlines()[0]
            out.append(f"| {method.upper()} | `{path}` | {doc} |")
    print("\n".join(out))
    return 0


def cmd_send_test_mail(args) -> int:
    import uuid
    from email.message import EmailMessage
    from email.utils import make_msgid

    from .services.delivery import smtp_transport

    s = get_settings()
    if not s.smtp_configured:
        print("SMTP не настроен: задайте UV_SMTP_HOST и UV_SMTP_FROM", file=sys.stderr)
        return 2
    if not s.recipient_allowed(args.address):
        print("Адрес не входит в UV_SMTP_ALLOWED_RECIPIENTS", file=sys.stderr)
        return 2
    msg = EmailMessage()
    msg["From"], msg["To"] = s.smtp_from, args.address
    msg["Subject"] = "Ulytau Vision: проверка канала оповещений"
    msg["Message-ID"] = make_msgid(idstring=uuid.uuid4().hex[:12])
    msg.set_content(f"Проверочное письмо экземпляра {s.ui_module}. Данных журналов и кадров не содержит.\n"
                    f"Адрес интерфейса: {s.public_base_url}\n")
    try:
        smtp_transport(msg)
    except Exception as e:  # noqa: BLE001
        print(f"Не отправлено: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    print(f"OK: отправлено на {args.address} через {s.smtp_host}:{s.smtp_port}")
    return 0


def cmd_set_password(args) -> int:
    from .models import AuthSession

    pw = os.environ.get("UV_NEW_PASSWORD") or getpass.getpass(f"Новый пароль {args.username} (≥10 символов): ")
    if len(pw) < 10:
        print("Пароль короче 10 символов", file=sys.stderr)
        return 2
    upgrade(get_engine())
    db = SessionLocal()
    u = db.query(User).filter_by(username=args.username).one_or_none()
    if u is None:
        print("Пользователь не найден", file=sys.stderr)
        return 1
    u.password_hash = hash_password(pw)
    n = db.query(AuthSession).filter(AuthSession.user_id == u.id).delete()
    db.add(AuditLog(user_id=None, action="user.password_reset_cli", object_type="user", object_id=str(u.id),
                    details={"sessions_revoked": n}))
    db.commit()
    print(f"OK: пароль {args.username} изменён, завершено сессий: {n}")
    return 0


def _db_path() -> Path:
    from . import backup

    return backup.sqlite_path(str(get_engine().url))


def cmd_backup(args) -> int:
    from . import backup

    s = get_settings()
    label = args.label or (s.ui_module if s.ui_module != "both" else "all")
    try:
        path = backup.create(s.data_dir, args.directory, label=label, keep=args.keep, db_path=_db_path())
    except backup.BackupError as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 1
    m = backup.verify(path)
    print(f"OK: {path} ({len(m['files'])} файлов, схема {m['db']['schema']}, {m['db']['counts']})")
    return 0


def cmd_verify_backup(args) -> int:
    from . import backup

    try:
        m = backup.verify(args.archive)
    except (backup.BackupError, OSError, ValueError) as e:
        print(f"Архив не прошёл проверку: {e}", file=sys.stderr)
        return 1
    print(f"OK: {m['label']} от {m['created_at']}, {len(m['files'])} файлов, схема {m['db']['schema']}, {m['db']['counts']}")
    return 0


def cmd_restore(args) -> int:
    from . import backup

    s = get_settings()
    try:
        m = backup.restore(args.archive, s.data_dir, force=args.force, db_path=_db_path())
    except (backup.BackupError, OSError, ValueError) as e:
        print(f"Восстановление не выполнено: {e}", file=sys.stderr)
        return 1
    upgrade(get_engine())  # архив старой версии схемы доводится до текущей
    print(f"OK: восстановлено {m['label']} от {m['created_at']} в {s.data_dir}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    cu = sub.add_parser("create-user")
    cu.add_argument("username")
    cu.add_argument("role", choices=ROLES)
    cu.add_argument("--display-name", default="")
    cu.add_argument("--locale", default="ru", choices=["ru", "kk"])
    sd = sub.add_parser("seed-test-data")
    sd.add_argument("--count", type=int, default=40)
    sub.add_parser("purge-test-data")
    sub.add_parser("api-doc")
    pe = sub.add_parser("purge-evidence")
    pe.add_argument("--days", type=int, required=True)
    pe.add_argument("--dry-run", action="store_true")
    tm = sub.add_parser("send-test-mail")
    tm.add_argument("address")
    sp = sub.add_parser("set-password")
    sp.add_argument("username")
    bk = sub.add_parser("backup")
    bk.add_argument("directory", type=Path)
    bk.add_argument("--keep", type=int, default=0, help="хранить N последних архивов этого экземпляра")
    bk.add_argument("--label", default="")
    vb = sub.add_parser("verify-backup")
    vb.add_argument("archive", type=Path)
    rs = sub.add_parser("restore")
    rs.add_argument("archive", type=Path)
    rs.add_argument("--force", action="store_true")
    args = p.parse_args(argv)
    if args.cmd == "migrate":
        upgrade(get_engine())
        print("OK")
        return 0
    return {"create-user": cmd_create_user, "seed-test-data": cmd_seed, "purge-test-data": cmd_purge,
            "api-doc": cmd_api_doc, "purge-evidence": cmd_purge_evidence, "backup": cmd_backup,
            "verify-backup": cmd_verify_backup, "restore": cmd_restore, "set-password": cmd_set_password, "send-test-mail": cmd_send_test_mail}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
