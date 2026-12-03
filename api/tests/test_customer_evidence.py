"""Customer Y4: independent timed evidence and consistent vehicle number; no network."""
import pytest
from tests.conftest import T0, event, evidence, make_zone, minutes, post_events


@pytest.mark.parametrize('defect', ['reused_frame', 'wrong_time', 'changed_plate', 'late_plate_change'])
def test_incomplete_yellow_evidence_requires_review(clients, defect):
    admin = clients['admin']
    zone = make_zone(admin, 'cam-y-01')['id']
    first = evidence(at=T0+minutes(2))
    last = first if defect == 'reused_frame' else evidence(at=T0+minutes(2 if defect == 'wrong_time' else 3))
    plate = '456DEF20' if defect == 'changed_plate' else '123ABC20'
    events = [event('visit.entered', zone=zone, visit='customer-y'),
              event('yellow.detected', zone=zone, visit='customer-y', at=T0+minutes(2),
                    text='123ABC20', evidence_list=[first]),
              event('yellow.fixed', zone=zone, visit='customer-y', at=T0+minutes(3),
                    text=plate, evidence_list=[last])]
    if defect == 'late_plate_change':
        events.append(event('plate.updated', zone=zone, visit='customer-y', at=T0+minutes(4), text='456DEF20'))
    assert all(r['status'] == 'accepted' for r in post_events(admin, *events))
    card = admin.get('/api/v1/yellow/violations').json()['items'][0]
    assert card['evidence_complete'] is False
    visit = admin.get('/api/v1/yellow/visits/customer-y').json()
    assert visit['needs_review'] is True


def test_existing_evidence_cannot_be_borrowed_by_another_camera(clients):
    admin = clients['admin']
    y = make_zone(admin, 'cam-y-01')['id']
    p = make_zone(admin, 'cam-p-01')['id']
    frame = evidence()
    assert post_events(admin, event('visit.entered', zone=y, visit='owner-y', evidence_list=[frame]))[0]['status'] == 'accepted'
    result = post_events(admin, event('visit.entered', camera='cam-p-01', zone=p, visit='borrow-p', evidence_list=[frame]))[0]
    assert result['status'] == 'rejected' and result['reason'] == 'evidence_identity_conflict'
    assert admin.get('/api/v1/parking/sessions/borrow-p').status_code == 404
