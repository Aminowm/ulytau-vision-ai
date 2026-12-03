"""Delivery safety. All transports are in-memory; no real mail or SMTP connection."""
from datetime import timedelta
from app.config import get_settings
from app.db import SessionLocal
from app.models import Delivery, Recipient
from app.services import delivery
from tests.conftest import T0
from tests.test_yellow import _setup, _fixed_episode


def test_old_event_cannot_send_after_smtp_enable_or_manual_retry(clients, monkeypatch):
    admin, zone = _setup(clients)
    _fixed_episode(admin, zone, visit='old')
    _fixed_episode(admin, zone, visit='new', t0=T0+timedelta(days=1))
    monkeypatch.setenv('UV_DELIVERY_NOT_BEFORE', (T0+timedelta(hours=12)).isoformat())
    get_settings.cache_clear()
    sent = []
    delivery.set_transport(sent.append)
    with SessionLocal() as db:
        assert delivery.process_due(db) == 2
        old = db.query(Delivery).order_by(Delivery.id).first()
        assert old.status == 'failed' and old.last_error == 'event_before_delivery_window'
        assert len(sent) == 1
        admin.post(f'/api/v1/deliveries/{old.id}/retry')
        delivery.process_due(db)
        assert len(sent) == 1


def test_revoked_recipient_does_not_receive_queued_mail(clients):
    admin, zone = _setup(clients)
    _fixed_episode(admin, zone)
    sent = []
    delivery.set_transport(sent.append)
    with SessionLocal() as db:
        db.query(Recipient).first().is_active = False
        db.commit()
        delivery.process_due(db)
        assert sent == []
        assert db.query(Delivery).first().last_error == 'recipient_changed_or_disabled'


def test_wrong_camera_cannot_send_in_controlled_acceptance(clients, monkeypatch):
    admin, zone = _setup(clients)
    _fixed_episode(admin, zone)
    monkeypatch.setenv('UV_DELIVERY_CAMERA_IDS', 'controlled-y,controlled-p')
    get_settings.cache_clear()
    sent = []
    delivery.set_transport(sent.append)
    with SessionLocal() as db:
        delivery.process_due(db)
        assert sent == []
        assert db.query(Delivery).first().last_error == 'camera_outside_delivery_window'
