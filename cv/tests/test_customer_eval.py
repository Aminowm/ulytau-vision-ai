"""Hand-computed metric oracle; generated records are not CV accuracy results."""
import json
import sqlite3
import pytest
from cv.eval.customer import score


def database():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE records(camera TEXT, visit TEXT, body TEXT)')
    return db


def put(db, visit, kind, ms, plate=None, evidence=None):
    db.execute('INSERT INTO records VALUES (?,?,?)', ('own',visit,json.dumps(dict(type=kind,media_time_ms=ms,
        observed_at=str(ms), plate=dict(status='read' if plate else 'unreadable',text=plate), evidence=evidence or []))))


def label(ref, visit, plate, **extra):
    return dict(reference_id=ref,vehicle_id=ref,visit_id=visit,plate=plate,**extra)


def manifest(refs):
    return dict(schema='ulytau.customer-eval.v1',complete=True,authorization_reference='test only',camera_id='own',references=refs)


def test_errors_misses_wrong_owner_and_spurious_events_remain_visible():
    with database() as db:
        put(db,'a','visit.entered',110,'222BB20')
        put(db,'a','visit.left',1100,'222BB20')
        put(db,'extra','yellow.fixed',800)
        refs = [label('car-a','a','111AA20',entry_ms=100,exit_ms=1000,yellow_outcome='fixed'),
                label('car-b',None,'222BB20',entry_ms=200,exit_ms=800,yellow_outcome='passed')]
        result = score(db,manifest(refs),50)
        assert result['counts']['wrong_owner_known'] == 1
        assert result['counts']['fixed_fp'] == result['counts']['fixed_fn'] == 1
        assert result['plate_metrics']['exact_readable'] == 0
        assert result['plate_metrics']['no_output_readable'] == .5
        assert result['entry_recall_within_tolerance'] == .5
        assert result['exit_recall_within_tolerance'] == 0
        assert result['time_errors']['duration']['mae_ms'] == 90
        assert result['two_frame_quality'] is None
        assert result['latency']['capture_to_preview']['n'] == 0
        assert '222BB20' not in json.dumps(result)


def test_two_frame_quality_requires_actual_timed_refs_and_manual_labels():
    with database() as db:
        put(db,'v','yellow.detected',120001,evidence=[dict(evidence_id='a',kind='frame',captured_at='120001')])
        put(db,'v','yellow.fixed',180001,evidence=[dict(evidence_id='b',kind='frame',captured_at='180001')])
        refs = [label('car','v','123ABC20',yellow_outcome='fixed',
                      evidence_review=dict(evidence_ids=['a','b'],readable=[True,True],same_vehicle=True))]
        data = manifest(refs)
        data['latency_samples'] = [dict(basis='capture_to_preview',ms=500)]
        assert score(db,data)['two_frame_quality'] == 1
        refs[0]['evidence_review']['readable'][1] = False
        assert score(db,data)['two_frame_quality'] == 0
        assert score(db,data)['latency']['capture_to_preview']['mean_ms'] == 500


def test_incomplete_labels_and_mixed_cameras_are_refused():
    with database() as db:
        data = manifest([])
        assert score(db,data)['fixed_precision'] is None
        data['complete'] = False
        with pytest.raises(ValueError): score(db,data)
        data['complete'] = True
        db.execute('INSERT INTO records VALUES (?,?,?)',('other',None,'{}'))
        with pytest.raises(ValueError): score(db,data)


def test_later_correct_read_does_not_hide_earlier_wrong_vehicle_assignment():
    with database() as db:
        put(db,'a','visit.entered',100,'222BB20')
        put(db,'a','visit.left',200,'111AA20')
        refs = [label('car-a','a','111AA20'), label('car-b',None,'222BB20')]
        result = score(db,manifest(refs))
        assert result['counts']['exact_on_readable'] == 1
        assert result['counts']['wrong_owner_known'] == 0  # final read is correct
        assert result['counts']['known_wrong_owner_observations'] == 1
        assert result['plate_metrics']['wrong_plate_event_fraction'] == .5
        assert result['plate_metrics']['visits_with_any_wrong_plate_fraction'] == .5
