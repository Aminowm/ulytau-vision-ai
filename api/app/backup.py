"""Резервное копирование и восстановление одного экземпляра (Y или P).

Архив `ulytau-<экземпляр>-<UTC>.tar.gz` (права 0600) содержит:
  db/ulytau.sqlite3   — согласованная копия через online-backup SQLite (API может работать, WAL учтён);
  evidence/…          — кадры-доказательства (то, что подтверждает карточки и суммы);
  snapshots/*.jpg     — опорные кадры камер для разметки зон;
  manifest.json       — версия схемы, число записей, SHA-256 каждого файла.
Не входят: токен воркера и прочие секреты (data/run), журналы, временное превью CV (snapshots/preview).
Архив содержит персональные данные (ГРНЗ, кадры) — хранить зашифрованным, см. docs/BACKUP.md.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

FORMAT = "ulytau-backup-1"
DB_NAME = "ulytau.sqlite3"
COUNT_TABLES = ("yellow_violations", "yellow_visits", "parking_sessions", "evidence", "deliveries", "users", "zones")


class BackupError(Exception):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _db_copy(src: Path, dst: Path) -> None:
    with sqlite3.connect(f"{src.as_uri()}?mode=ro", uri=True) as s, sqlite3.connect(dst) as d:
        s.backup(d)
    with sqlite3.connect(dst) as d:
        d.execute("PRAGMA journal_mode=DELETE")  # один файл без -wal/-shm


def _db_info(db: Path) -> dict:
    with sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True) as c:
        ok = c.execute("PRAGMA integrity_check").fetchone()[0]
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        rev = c.execute("SELECT version_num FROM alembic_version").fetchone()[0] if "alembic_version" in tables else None
        counts = {t: c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in COUNT_TABLES if t in tables}
    return {"integrity": ok, "schema": rev, "counts": counts}


def sqlite_path(db_url: str) -> Path:
    if not db_url.startswith("sqlite:///"):
        raise BackupError("резервное копирование этой командой поддерживает только SQLite")
    return Path(db_url[len("sqlite:///"):])


def create(data_dir: Path, out_dir: Path, *, label: str, keep: int = 0, db_path: Path | None = None) -> Path:
    data_dir, out_dir = data_dir.resolve(), out_dir.resolve()
    db = db_path or data_dir / DB_NAME
    if not db.is_file():
        raise BackupError(f"нет базы данных {db}")
    for sub in ("evidence", "snapshots"):  # иначе архивы попали бы в следующие архивы
        if out_dir == data_dir / sub or (data_dir / sub) in out_dir.parents:
            raise BackupError(f"каталог копий не может находиться внутри {sub}/")
    out_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(out_dir, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    name = f"ulytau-{label}-{stamp}.tar.gz"
    files: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="uv-backup-") as tmp:
        snap = Path(tmp) / DB_NAME
        _db_copy(db, snap)
        info = _db_info(snap)
        if info["integrity"] != "ok":
            raise BackupError(f"копия БД не прошла integrity_check: {info['integrity']}")
        members: list[tuple[Path, str]] = [(snap, f"db/{DB_NAME}")]
        for sub in ("evidence", "snapshots"):
            root = data_dir / sub
            if not root.is_dir():
                continue
            for p in sorted(root.rglob("*")):
                rel = p.relative_to(data_dir)
                if p.is_symlink() or not p.is_file() or (sub == "snapshots" and rel.parts[1:2] == ("preview",)):
                    continue  # симлинки не следуем; превью CV — временный буфер
                members.append((p, rel.as_posix()))
        for p, arc in members:
            files[arc] = _sha256(p)
        manifest = {"format": FORMAT, "label": label, "created_at": stamp, "db": info, "files": files}
        part = out_dir / (name + ".part")
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz") as tar:
            body = json.dumps(manifest, ensure_ascii=False, indent=1).encode()
            ti = tarfile.TarInfo("manifest.json")
            ti.size, ti.mode, ti.mtime = len(body), 0o600, int(time.time())
            tar.addfile(ti, io.BytesIO(body))
            for p, arc in members:
                tar.add(p, arcname=arc, recursive=False, filter=_strip_owner)
        part.replace(out_dir / name)
    if keep > 0:
        olds = sorted(out_dir.glob(f"ulytau-{label}-*.tar.gz"))
        for p in olds[:-keep]:
            p.unlink()
    return out_dir / name


def _strip_owner(ti: tarfile.TarInfo) -> tarfile.TarInfo:
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = ""
    ti.mode = 0o600 if ti.isfile() else 0o700
    return ti


def verify(archive: Path) -> dict:
    """Проверить архив без распаковки на место: формат, состав, SHA-256, целостность БД."""
    with tarfile.open(archive, "r:gz") as tar, tempfile.TemporaryDirectory(prefix="uv-verify-") as tmp:
        try:
            manifest = json.load(tar.extractfile("manifest.json"))
        except KeyError as e:
            raise BackupError("в архиве нет manifest.json") from e
        if manifest.get("format") != FORMAT:
            raise BackupError("неизвестный формат архива")
        names = {m.name for m in tar.getmembers() if m.isfile()} - {"manifest.json"}
        if names != set(manifest["files"]):
            raise BackupError("состав архива не совпадает с манифестом")
        for m in tar.getmembers():
            if m.name == "manifest.json":
                continue
            if not m.isfile() or m.name.startswith("/") or ".." in Path(m.name).parts \
                    or Path(m.name).parts[0] not in ("db", "evidence", "snapshots"):
                raise BackupError(f"недопустимый элемент архива: {m.name}")
            h = hashlib.sha256(tar.extractfile(m).read()).hexdigest()
            if h != manifest["files"][m.name]:
                raise BackupError(f"контрольная сумма не совпадает: {m.name}")
        tar.extract(f"db/{DB_NAME}", tmp, filter="data")
        info = _db_info(Path(tmp) / "db" / DB_NAME)
        if info["integrity"] != "ok":
            raise BackupError("БД в архиве повреждена")
    return manifest


def restore(archive: Path, data_dir: Path, *, force: bool = False, db_path: Path | None = None) -> dict:
    """Восстановить в каталог данных. Стенд должен быть остановлен. Текущие данные не удаляются,
    а переносятся в data/pre-restore-<UTC> (откат — переименованием обратно)."""
    manifest = verify(archive)
    data_dir = data_dir.resolve()
    db_target = (db_path or data_dir / DB_NAME).resolve()
    if data_dir not in db_target.parents:
        raise BackupError("база данных должна находиться в каталоге данных экземпляра")
    has_data = db_target.exists() or (data_dir / "evidence").exists()
    if has_data and not force:
        raise BackupError("в каталоге уже есть данные; остановите стенд и повторите с --force")
    data_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(data_dir, 0o700)
    stage = Path(tempfile.mkdtemp(prefix=".restore-", dir=data_dir))
    try:
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(stage, members=[m for m in tar.getmembers() if m.name != "manifest.json"], filter="data")
        if has_data:
            keep = data_dir / ("pre-restore-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
            keep.mkdir(mode=0o700)
            for name in (db_target.name, db_target.name + "-wal", db_target.name + "-shm", "evidence", "snapshots"):
                if (data_dir / name).exists():
                    (data_dir / name).replace(keep / name)
        (stage / "db" / DB_NAME).replace(db_target)
        for sub in ("evidence", "snapshots"):
            if (stage / sub).exists():
                (stage / sub).replace(data_dir / sub)
                os.chmod(data_dir / sub, 0o700)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return manifest
