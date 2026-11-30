"""M6: резервное копирование и восстановление экземпляра (данные — интеграционные фикстуры контракта v1)."""
import io
import json
import stat
import tarfile
from datetime import timedelta

import pytest

from app import backup
from app.config import get_settings
from app.db import SessionLocal, get_engine
from app.models import Evidence
from tests.conftest import T0, event, evidence, make_zone, post_events


ORIGINAL: dict[str, bytes] = {}


def _db():
    return backup.sqlite_path(str(get_engine().url))


def _populate(clients):
    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01")["id"]
    fr = evidence(at=T0 + timedelta(minutes=2))
    post_events(admin, event("visit.entered", zone=z, visit="bk-1"),
                event("yellow.detected", zone=z, visit="bk-1", at=T0 + timedelta(minutes=2), evidence_list=[fr]),
                event("yellow.fixed", zone=z, visit="bk-1", at=T0 + timedelta(minutes=3)))
    snap = get_settings().snapshot_dir
    snap.mkdir(parents=True, exist_ok=True)
    (snap / "cam-y-01.jpg").write_bytes(b"\xff\xd8reference\xff\xd9")
    (snap / "preview").mkdir(exist_ok=True)
    (snap / "preview" / "cam-y-01.sqlite3").write_bytes(b"transient")
    (get_settings().data_dir / "run").mkdir(exist_ok=True)
    (get_settings().data_dir / "run" / "worker_token").write_text("secret-token-not-for-backup")
    ORIGINAL[fr["path"]] = (get_settings().evidence_dir / fr["path"]).read_bytes()
    return fr


def test_backup_restore_roundtrip_while_api_runs(clients, tmp_path, monkeypatch):
    fr = _populate(clients)
    out = tmp_path / "backups"
    arch = backup.create(get_settings().data_dir, db_path=_db(), out_dir=out, label="yellow")
    assert stat.S_IMODE(arch.stat().st_mode) == 0o600 and stat.S_IMODE(out.stat().st_mode) == 0o700
    m = backup.verify(arch)
    assert m["db"]["integrity"] == "ok" and m["db"]["counts"]["yellow_violations"] == 1
    names = set(m["files"])
    assert "db/ulytau.sqlite3" in names and f"evidence/{fr['path']}" in names and "snapshots/cam-y-01.jpg" in names
    assert not any(n.startswith(("run/", "snapshots/preview")) for n in names)  # без секретов и превью
    with tarfile.open(arch) as tar:
        assert all(b"secret-token" not in tar.extractfile(x).read() for x in tar.getmembers() if x.isfile())

    # восстановление на «новый сервер»
    target = tmp_path / "restored"
    monkeypatch.setenv("UV_DATA_DIR", str(target))
    get_settings.cache_clear()
    backup.restore(arch, target)
    assert (target / "evidence" / fr["path"]).read_bytes() == ORIGINAL[fr["path"]]
    import sqlite3

    with sqlite3.connect(target / "ulytau.sqlite3") as c:
        assert c.execute("SELECT COUNT(*) FROM yellow_violations").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] >= 1
    assert stat.S_IMODE(target.stat().st_mode) == 0o700


def test_restore_over_existing_data_requires_force_and_keeps_previous(clients, tmp_path):
    _populate(clients)
    data = get_settings().data_dir
    arch = backup.create(data, tmp_path / "b", label="yellow", db_path=_db())
    with pytest.raises(backup.BackupError, match="--force"):
        backup.restore(arch, data, db_path=_db())
    get_engine().dispose()  # «стенд остановлен»
    backup.restore(arch, data, force=True, db_path=_db())
    kept = list(data.glob("pre-restore-*"))
    assert len(kept) == 1 and (kept[0] / _db().name).is_file()  # прежние данные не удалены  # прежние данные не удалены


def test_corrupted_or_malicious_archive_is_rejected(clients, tmp_path):
    _populate(clients)
    arch = backup.create(get_settings().data_dir, db_path=_db(), out_dir=tmp_path / "b", label="yellow")
    # 1) подмена кадра
    bad = tmp_path / "bad.tar.gz"
    with tarfile.open(arch) as src, tarfile.open(bad, "w:gz") as dst:
        for m in src.getmembers():
            data = src.extractfile(m).read()
            if m.name.startswith("evidence/"):
                data = b"tampered"
                m.size = len(data)
            dst.addfile(m, io.BytesIO(data))
    with pytest.raises(backup.BackupError, match="контрольная сумма"):
        backup.verify(bad)
    # 2) попытка записи за пределы каталога данных
    evil = tmp_path / "evil.tar.gz"
    payload = b"x"
    with tarfile.open(evil, "w:gz") as dst:
        manifest = {"format": backup.FORMAT, "label": "y", "created_at": "x", "db": {},
                    "files": {"../../outside.txt": __import__("hashlib").sha256(payload).hexdigest()}}
        body = json.dumps(manifest).encode()
        ti = tarfile.TarInfo("manifest.json"); ti.size = len(body); dst.addfile(ti, io.BytesIO(body))
        ti = tarfile.TarInfo("../../outside.txt"); ti.size = 1; dst.addfile(ti, io.BytesIO(payload))
    with pytest.raises(backup.BackupError, match="недопустимый"):
        backup.restore(evil, tmp_path / "victim")
    assert not (tmp_path / "outside.txt").exists()


def test_rotation_keeps_last_n(clients, tmp_path, monkeypatch):
    _populate(clients)
    stamps = iter(["20261201T000001Z", "20261201T000002Z", "20261201T000003Z"])

    class FakeDT:
        @staticmethod
        def now(tz=None):
            class D:
                def strftime(self, _):
                    return next(stamps)
            return D()

    monkeypatch.setattr(backup, "datetime", FakeDT)
    for _ in range(3):
        backup.create(get_settings().data_dir, db_path=_db(), out_dir=tmp_path / "rot", label="parking", keep=2)
    names = sorted(p.name for p in (tmp_path / "rot").glob("*.tar.gz"))
    assert names == ["ulytau-parking-20261201T000002Z.tar.gz", "ulytau-parking-20261201T000003Z.tar.gz"]


def test_cli_backup_and_verify(clients, tmp_path, capsys):
    from app.cli import main

    _populate(clients)
    assert main(["backup", str(tmp_path / "c"), "--label", "yellow"]) == 0
    arch = next((tmp_path / "c").glob("*.tar.gz"))
    assert main(["verify-backup", str(arch)]) == 0
    assert "OK" in capsys.readouterr().out
    assert db_evidence_count() >= 1


def db_evidence_count():
    db = SessionLocal()
    try:
        return db.query(Evidence).count()
    finally:
        db.close()
