"""Собственные записи владельца (резервная демонстрация): только администратор, формат, размер, проверка чтения."""
from app.services import demo


def up(client, name="clip.mp4", data=b"\x00" * 2048, module="yellow", title="Жезказган"):
    return client.post("/api/v1/demo/uploads", data={"module": module, "title": title},
                       files={"file": (name, data, "video/mp4")})


def test_upload_registers_recorded_scenario_on_reserved_camera(app_env, clients, monkeypatch):
    monkeypatch.setattr(demo, "probe_ms", lambda p: 12_000)
    admin = clients["admin"]
    r = up(admin)
    assert r.status_code == 201, r.text
    sid, cam = r.json()["id"], r.json()["camera"]
    assert cam == "cam-y-video"
    st = admin.get("/api/v1/demo").json()
    sc = next(s for s in st["scenarios"] if s["id"] == sid)
    assert sc["kind"] == "video" and sc["uploaded"] is True
    c = admin.get(f"/api/v1/cameras/{cam}").json()
    assert c["demo"] is True                                   # не попадает в LIVE-мониторинг
    assert admin.get(f"/api/v1/cameras/{cam}/source").status_code == 409   # не может стать LIVE-источником
    f = next(demo.uploads_dir().glob(f"{sid}.*"))
    assert oct(f.stat().st_mode & 0o777) == "0o600"
    assert admin.delete(f"/api/v1/demo/uploads/{sid}").status_code == 200
    assert not f.exists()
    assert all(s["id"] != sid for s in admin.get("/api/v1/demo").json()["scenarios"])


def test_upload_rejects_non_admin_bad_format_and_unreadable(app_env, clients, monkeypatch):
    monkeypatch.setattr(demo, "probe_ms", lambda p: None)
    assert up(clients["operator"]).status_code == 403
    assert up(clients["admin"], name="x.exe").status_code == 415
    assert up(clients["admin"]).status_code == 422             # не видео
    assert list(demo.uploads_dir().glob(".incoming-*")) == []  # временный файл удалён


def test_upload_size_limit(app_env, clients, monkeypatch):
    monkeypatch.setattr(demo, "UPLOAD_MAX_BYTES", 1000)
    monkeypatch.setattr(demo, "probe_ms", lambda p: 1000)
    assert up(clients["admin"], data=b"\x00" * 5000).status_code == 413


def test_chunked_upload_through_size_limited_proxy(app_env, clients, monkeypatch):
    monkeypatch.setattr(demo, "probe_ms", lambda p: 5000)
    admin = clients["admin"]
    data = bytes(range(256)) * 400          # ~100 КБ, частями по 40 КБ
    uid, off = "test-upload-0001", 0
    for i in range(0, len(data), 40_000):
        r = admin.post("/api/v1/demo/uploads/parts", content=data[i:i + 40_000],
                       headers={"X-Upload-Id": uid, "X-Offset": str(off), "Content-Type": "application/octet-stream"})
        assert r.status_code == 200 and r.json()["accepted"], r.text
        off = r.json()["size"]
    # повтор уже принятой части (обрыв сети) не дублирует данные
    r = admin.post("/api/v1/demo/uploads/parts", content=data[:40_000],
                   headers={"X-Upload-Id": uid, "X-Offset": "0", "Content-Type": "application/octet-stream"})
    assert r.json() == {"size": len(data), "accepted": False}
    r = admin.post("/api/v1/demo/uploads/complete", json={"upload_id": uid, "module": "yellow", "title": "Частями", "filename": "a.MP4"})
    assert r.status_code == 201, r.text
    f = next(demo.uploads_dir().glob(f"{r.json()['id']}.*"))
    assert f.read_bytes() == data and oct(f.stat().st_mode & 0o777) == "0o600"
    assert not list(demo.uploads_dir().glob(".part-*")) and not list(demo.uploads_dir().glob(".incoming-*"))
    assert clients["operator"].post("/api/v1/demo/uploads/parts", content=b"x",
                                    headers={"X-Upload-Id": "other-upload-1", "X-Offset": "0"}).status_code == 403
    assert admin.post("/api/v1/demo/uploads/complete", json={"upload_id": "missing-upload", "module": "yellow",
                                                            "filename": "a.mp4"}).status_code == 404


def test_chunked_upload_limits_abandoned_parts_and_storage(app_env, clients, monkeypatch):
    import os
    import time
    from app.routers import demo as router
    admin = clients["admin"]
    hdr = lambda uid, off=0: {"X-Upload-Id": uid, "X-Offset": str(off), "Content-Type": "application/octet-stream"}
    assert admin.post("/api/v1/demo/uploads/parts", content=b"a" * 10, headers=hdr("upload-aaaa-1")).status_code == 200
    assert admin.post("/api/v1/demo/uploads/parts", content=b"a" * 10, headers=hdr("upload-aaaa-2")).status_code == 200
    r = admin.post("/api/v1/demo/uploads/parts", content=b"a" * 10, headers=hdr("upload-aaaa-3"))
    assert r.status_code == 429 and r.json()["error"]["code"] == "upload_in_progress"
    old = time.time() - router.PART_TTL_S - 10              # брошенные загрузки старше часа удаляются
    for f in demo.uploads_dir().glob(".part-*"):
        os.utime(f, (old, old))
    assert admin.post("/api/v1/demo/uploads/parts", content=b"a" * 10, headers=hdr("upload-aaaa-3")).status_code == 200
    assert len(list(demo.uploads_dir().glob(".part-*"))) == 1
    monkeypatch.setattr(router, "STORAGE_MAX_BYTES", 15)    # общий лимит хранилища
    r = admin.post("/api/v1/demo/uploads/parts", content=b"a" * 10, headers=hdr("upload-aaaa-3", 10))
    assert r.status_code == 413
    assert admin.post("/api/v1/demo/uploads/parts", content=b"x", headers=hdr("../../etc-passwd")).status_code == 422
