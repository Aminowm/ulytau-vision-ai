"""Review/send protocol with a captured transport only; never real SMTP."""
import pytest
from app.config import get_settings
from app.db import SessionLocal
from app.models import Delivery
from app.services import delivery
from app.delivery_acceptance import initialize, preview, send_reviewed
from tests.test_yellow import _setup, _fixed_episode


def test_init_refuses_existing_data_and_never_modifies_it(tmp_path):
    existing = tmp_path/'existing'
    existing.mkdir()
    with pytest.raises(FileExistsError):
        initialize(existing, ['own-y'], 'controlled recording')
    assert list(existing.iterdir()) == []
    marker = initialize(tmp_path/'new', ['own-y'], 'controlled recording')
    assert marker['cameras'] == ['own-y'] and marker['not_before']


def test_reviewed_send_is_exact_scoped_and_idempotent(clients, monkeypatch, tmp_path):
    monkeypatch.setenv('UV_SMTP_HOST', 'smtp.example.test')
    monkeypatch.setenv('UV_SMTP_FROM', 'team@example.com')
    get_settings.cache_clear()
    admin, z = _setup(clients)
    _fixed_episode(admin, z, visit='one')
    _fixed_episode(admin, z, visit='unselected')
    captured = []
    monkeypatch.setattr(delivery, 'smtp_transport', captured.append)
    marker = dict(run_id='test', capture_reference='fixture, not a camera')
    with SessionLocal() as db:
        ids = [d.id for d in db.query(Delivery).order_by(Delivery.id)]
        plan = tmp_path/'review'
        sha = preview(db, ids[:1], plan, marker)
        assert captured == []
        with pytest.raises(ValueError):
            send_reviewed(db, plan, '0'*64, marker)
        result = send_reviewed(db, plan, sha, marker)
        assert result[0]['status'] == 'sent' and len(captured) == 1
        assert db.get(Delivery,ids[1]).status == 'pending'
        send_reviewed(db, plan, sha, marker)
        assert len(captured) == 1


def test_changed_message_after_review_is_not_sent(clients, monkeypatch, tmp_path):
    monkeypatch.setenv('UV_SMTP_HOST', 'smtp.example.test')
    get_settings.cache_clear()
    admin, z = _setup(clients)
    _fixed_episode(admin, z)
    captured = []
    monkeypatch.setattr(delivery, 'smtp_transport', captured.append)
    marker = dict(run_id='test', capture_reference='fixture')
    with SessionLocal() as db:
        row = db.query(Delivery).first()
        sha = preview(db, [row.id], tmp_path/'review', marker)
        monkeypatch.setenv('UV_SMTP_FROM', 'changed@example.com')
        get_settings.cache_clear()
        result = send_reviewed(db, tmp_path/'review', sha, marker)
        assert result[0]['status'] == 'failed'
        assert 'message_changed_since_review' in result[0]['error'] and not captured


def test_pausing_mail_keeps_camera_supervision_running(app_env, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.services import sources
    monkeypatch.setenv('UV_DELIVERY_ENABLED', 'false')
    get_settings.cache_clear()
    started = []
    async def source_task(stop):
        started.append('sources')
        await stop.wait()
    async def mail_task(stop):
        started.append('mail')
        await stop.wait()
    monkeypatch.setattr(sources, 'supervisor', source_task)
    monkeypatch.setattr(delivery, 'runner', mail_task)
    with TestClient(create_app()) as client:
        assert client.get('/healthz').status_code == 200
    assert started == ['sources']
