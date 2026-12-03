"""Validate exact attachment bytes and boundaries; no real transport."""
import pytest
from app.db import SessionLocal
from app.models import Delivery, Evidence
from app.services import delivery
from app.config import get_settings
from tests.test_yellow import _setup, _fixed_episode
from tests.test_parking import _setup as parking_setup, _close
from tests.conftest import T0, event, evidence, minutes, post_events


@pytest.mark.parametrize('damage', ['missing', 'changed'])
def test_attachment_damage_after_ingest_blocks_transport(clients, damage):
    admin, zone = _setup(clients)
    _fixed_episode(admin, zone)
    sent = []
    delivery.set_transport(sent.append)
    with SessionLocal() as db:
        ev = db.query(Evidence).filter(Evidence.event_type == 'yellow.fixed').first()
        path = get_settings().evidence_dir/ev.path
        path.unlink() if damage == 'missing' else path.write_bytes(b'changed')
        delivery.process_due(db)
        assert sent == []
        assert db.query(Delivery).first().status == 'failed'


def test_parking_mail_uses_entry_exit_not_later_observation(clients):
    admin, zone = parking_setup(clients)
    _close(admin, zone, 'p-evidence', 76)
    extra = evidence(at=T0+minutes(80))
    assert post_events(admin, event('plate.updated', camera='cam-p-01', zone=zone['id'],
                                   visit='p-evidence', at=T0+minutes(80), evidence_list=[extra]))[0]['status'] == 'accepted'
    with SessionLocal() as db:
        msg = delivery.build_message(db, db.query(Delivery).first())
        names = [p.get_filename() for p in msg.iter_attachments()]
        assert len(names) == 2 and not any(extra['evidence_id'] in n for n in names)
