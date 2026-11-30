"""Зоны (Y1, P1): CRUD на нормированных координатах, версии, If-Match, запрет пересечений Y."""
from app import geometry
from tests.conftest import WORKER, make_zone


def test_zone_crud_with_versions(clients):
    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01", name="Перед школой")
    assert z["version"] == 1 and z["polygon"] == z["points"]
    # без If-Match → 428, со старой версией → 409
    body = {"name": "Перед школой", "kind": "polygon", "points": [[0.1, 0.1], [0.3, 0.1], [0.3, 0.3]]}
    assert admin.put(f"/api/v1/zones/{z['id']}", json=body).status_code == 428
    r = admin.put(f"/api/v1/zones/{z['id']}", json=body, headers={"If-Match": "1"})
    assert r.status_code == 200 and r.json()["version"] == 2
    r = admin.put(f"/api/v1/zones/{z['id']}", json=body, headers={"If-Match": "1"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "version_conflict"
    # несколько зон на одну камеру
    make_zone(admin, "cam-y-01", points=[[0.6, 0.6], [0.9, 0.6], [0.9, 0.9]])
    assert len(admin.get("/api/v1/cameras/cam-y-01/zones").json()["items"]) == 2
    # удаление
    assert admin.delete(f"/api/v1/zones/{z['id']}", headers={"If-Match": "2"}).status_code == 200
    assert len(admin.get("/api/v1/cameras/cam-y-01/zones").json()["items"]) == 1


def test_yellow_zones_must_not_overlap_but_parking_ok(clients):
    admin = clients["admin"]
    make_zone(admin, "cam-y-01")
    r = admin.post("/api/v1/cameras/cam-y-01/zones",
                   json={"name": "x", "kind": "polygon", "points": [[0.3, 0.3], [0.6, 0.3], [0.6, 0.6]]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "zone_overlap"
    # неактивная зона может пересекаться (черновик)
    r = admin.post("/api/v1/cameras/cam-y-01/zones",
                   json={"name": "x", "kind": "polygon", "points": [[0.3, 0.3], [0.6, 0.3], [0.6, 0.6]],
                         "is_active": False})
    assert r.status_code == 201


def test_line_zone_builds_band_polygon(clients):
    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01", kind="line", points=[[0.1, 0.8], [0.9, 0.8]], line_width=0.05,
                  line_side="left", frame_aspect=16 / 9)
    assert len(z["polygon"]) == 4
    ys = sorted(p[1] for p in z["polygon"])
    # «слева» при движении вправо (y вниз) — это выше линии
    assert abs(ys[0] - 0.75) < 1e-6 and abs(ys[-1] - 0.8) < 1e-6


def test_parking_zone_must_be_polygon(clients):
    r = clients["admin"].post("/api/v1/cameras/cam-p-01/zones", json={
        "name": "P", "kind": "line", "points": [[0.1, 0.1], [0.5, 0.5]], "line_width": 0.05, "line_side": "left"})
    assert r.status_code == 422


def test_invalid_geometry_rejected(clients):
    admin = clients["admin"]
    bowtie = [[0.1, 0.1], [0.5, 0.5], [0.5, 0.1], [0.1, 0.5]]
    r = admin.post("/api/v1/cameras/cam-y-01/zones", json={"name": "b", "kind": "polygon", "points": bowtie})
    assert r.status_code == 422 and r.json()["error"]["message_key"] == "errors.zone.polygon_self_intersects"
    r = admin.post("/api/v1/cameras/cam-y-01/zones",
                   json={"name": "o", "kind": "polygon", "points": [[0.1, 0.1], [1.5, 0.1], [0.5, 0.5]]})
    assert r.status_code == 422


def test_worker_config_reflects_zones_and_settings_with_etag(clients, anon):
    admin = clients["admin"]
    z = make_zone(admin, "cam-y-01")
    r = anon.get("/internal/v1/cameras/cam-y-01/config", headers=WORKER)
    assert r.status_code == 200
    cfg, etag = r.json(), r.headers["etag"]
    assert cfg["zones"][0]["zone_id"] == z["id"] and cfg["settings"]["threshold_s"] == 120
    assert cfg["settings"]["fix_window_s"] == 60
    assert anon.get("/internal/v1/cameras/cam-y-01/config", headers={**WORKER, "If-None-Match": etag}).status_code == 304
    admin.put("/api/v1/settings/yellow", json={"threshold_s": 30, "fix_window_s": 20})
    r2 = anon.get("/internal/v1/cameras/cam-y-01/config", headers={**WORKER, "If-None-Match": etag})
    assert r2.status_code == 200 and r2.json()["settings"] == {"version": 2, "threshold_s": 30, "fix_window_s": 20}


def test_settings_validation_and_versioning(clients):
    admin = clients["admin"]
    r = admin.get("/api/v1/settings/parking").json()
    assert r["value"] == {"free_min": 15, "rate_kzt": 100, "time_scale": 1, "capacity": None}
    assert admin.put("/api/v1/settings/parking", json={"free_min": -1, "rate_kzt": 100}).status_code == 422
    r = admin.put("/api/v1/settings/parking", json={"free_min": 15, "rate_kzt": 150, "time_scale": 60})
    assert r.json()["version"] == 2


def test_snapshot_upload_and_get(clients):
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (320, 180), (10, 20, 30)).save(buf, "PNG")
    admin = clients["admin"]
    assert admin.get("/api/v1/cameras/cam-y-01/snapshot").status_code == 404
    r = admin.post("/api/v1/cameras/cam-y-01/snapshot", files={"file": ("f.png", buf.getvalue(), "image/png")})
    assert r.json() == {"ok": True, "width": 320, "height": 180}
    assert clients["operator"].get("/api/v1/cameras/cam-y-01/snapshot").headers["content-type"] == "image/jpeg"
    r = admin.post("/api/v1/cameras/cam-y-01/snapshot", files={"file": ("x.png", b"not an image", "image/png")})
    assert r.status_code == 422


def test_geometry_helpers():
    a = [(0, 0), (1, 0), (1, 1), (0, 1)]
    assert geometry.polygons_intersect(a, [(0.5, 0.5), (2, 0.5), (2, 2)])
    assert geometry.polygons_intersect(a, [(0.2, 0.2), (0.3, 0.2), (0.3, 0.3)])  # вложенный
    assert not geometry.polygons_intersect(a, [(2, 2), (3, 2), (3, 3)])
