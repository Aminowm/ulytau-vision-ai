"""Full domain-event cycles at PDF thresholds. Hand-labelled generated observations,
not AI recognition or real LIVE. No wall-time acceleration is sent to production.
"""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest
from cv.events import Sample, ZoneVisit
from cv.evidence.store import Store
from cv.ingest.video import Frame
from domain.geometry import polygon


class Scenario:
    def __init__(self, root, module):
        self.store = Store(root)
        self.cfg = dict(source_kind='file', synthetic=True, settings_version=1, module=module)
        self.state = ZoneVisit('test', 1, self.cfg, dict(id='z',version=1),
            polygon(((.2,.2),(.8,.2),(.8,.8),(.2,.8))), 1, self.store)
        self.start = datetime(2026,12,3,tzinfo=timezone.utc)
    def see(self, ms, x=.5):
        image = np.full((40,40,3), (ms//100)%255, np.uint8)
        frame = Frame(ms, self.start+timedelta(milliseconds=ms), image, source_pts_ms=ms)
        r = SimpleNamespace(raw='', confidence=0., sharpness=0., crop=None)
        self.state.observe(Sample(frame, 1, (x-.03,.4,x+.03,.6), r, None, 0))
    def events(self, kind):
        return [json.loads(body) for body, in self.store.db.execute('SELECT body FROM records WHERE type=?', (kind,))]
    def evidence(self, e):
        for ref in e['evidence']:
            assert hashlib.sha256((self.store.images/ref['path']).read_bytes()).hexdigest() == ref['sha256']
        assert e['synthetic'] is True


@pytest.fixture
def scenario(tmp_path):
    created=[]
    def make(module):
        s=Scenario(tmp_path/module, module); created.append(s); return s
    yield make
    for s in created: s.store.db.close()


@pytest.mark.parametrize('outcome', ['resolved','fixed'])
def test_yellow_exact_threshold_and_two_outcomes(scenario, outcome):
    s=scenario('yellow')
    s.see(0,.1)
    for ms in (100,200,120100): s.see(ms)
    assert not s.events('yellow.detected')  # exactly 120 s is not >120 s
    s.see(120101)
    detected, = s.events('yellow.detected')
    assert detected['media_time_ms'] == 120101
    if outcome == 'resolved':
        s.see(180101,.1); s.see(180201,.1)
        e, = s.events('yellow.resolved')
        assert not s.events('yellow.fixed')
    else:
        s.see(180100)
        assert not s.events('yellow.fixed')
        s.see(180101)
        e, = s.events('yellow.fixed')
        assert {r['captured_at'] for r in e['evidence']} == {
            '2026-12-03T00:02:00.101Z','2026-12-03T00:03:00.101Z'}
        assert e['payload']['evidence_incomplete'] is True  # no invented readable plate
    s.evidence(e)


def test_long_movement_is_not_stationary_violation(scenario):
    s=scenario('yellow')
    for ms in range(0,240001,200):
        x=.3 + .35*((ms//200)%30)/30
        s.see(ms,x)
    assert not s.events('yellow.detected') and not s.events('yellow.fixed')


@pytest.mark.parametrize('minutes,amount', [(15,0),(16,100),(75,100),(76,200),(135,200),(185,300)])
def test_parking_pdf_tariffs_from_observed_entry_and_exit(scenario,minutes,amount):
    s=scenario('parking')
    s.see(0,.1); s.see(100); s.see(200)
    end=100+minutes*60000
    s.see(end-200); s.see(end,.1); s.see(end+200,.1)
    event, = s.events('parking.session_closed')
    assert event['media_time_ms'] == end
    assert event['payload']['real_duration_ms'] == minutes*60000
    assert event['payload']['amount_kzt'] == amount
    assert event['payload']['exit_at'] == event['observed_at']
    assert event['evidence'][-1]['captured_at'] == event['observed_at']
    s.evidence(event)


@pytest.mark.parametrize('reason',['identity_lost','stream_gap','pts_jump'])
def test_missing_observation_never_causes_bill(scenario,reason):
    s=scenario('parking')
    s.see(0,.1); s.see(100); s.see(200)
    s.state.interrupt(reason)
    s.see(3600000); s.see(3600200,.1); s.see(3600400,.1)
    assert s.events('visit.uncertain')
    assert not s.events('parking.session_closed')


def test_yellow_gap_before_detection_restarts_continuous_stillness(scenario):
    s=scenario('yellow')
    s.see(0); s.see(200); s.see(119800)
    s.state.suspend('identity_lost', Frame(120000,s.start+timedelta(milliseconds=120000),np.zeros((40,40,3),np.uint8)))
    s.see(120200)
    assert not s.events('yellow.detected')
    s.see(240200)
    assert not s.events('yellow.detected')
    s.see(240201)
    detected, = s.events('yellow.detected')
    assert detected['media_time_ms'] == 240201


def test_two_parking_visits_keep_separate_plates_times_and_charges(scenario):
    s = scenario('parking')
    other = ZoneVisit('test', 1, s.cfg, dict(id='z', version=1),
                      s.state.shape, 2, s.store)

    def see(state, ms, x, text):
        frame = Frame(ms, s.start+timedelta(milliseconds=ms),
                      np.full((40, 40, 3), ms % 255, np.uint8), source_pts_ms=ms)
        reading = SimpleNamespace(raw=text, confidence=.99, sharpness=10, crop=None)
        state.observe(Sample(frame, 1 if state is s.state else 2,
                             (x-.03, .4, x+.03, .6), reading, None, 0))

    a, b = '123ABC20', '456DEF20'
    for at, x in ((0, .1), (100, .35), (200, .35)):
        see(s.state, at, x, a)
    for at, x in ((300, .1), (400, .65), (500, .65)):
        see(other, at, x, b)
    # Both visits coexist. Each vehicle has its own observed departure.
    for at in (960100, 960300):
        see(s.state, at, .1, a)
        see(other, at, .65, b)
    for at in (4560400, 4560600, 4560800):
        see(other, at, .1, b)
        see(s.state, at, .1, a)
    closed = s.events('parking.session_closed')
    assert len(closed) == len({e['visit_id'] for e in closed}) == 2
    assert [(e['plate']['text'], e['payload']['real_duration_ms'], e['payload']['amount_kzt'])
            for e in closed] == [(a, 960000, 100), (b, 4560000, 200)]
    for e, entry, exit_ in zip(closed, (100, 400), (960100, 4560400)):
        assert e['payload']['entry_at'] == (s.start+timedelta(milliseconds=entry)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        assert e['media_time_ms'] == exit_
        assert {r['captured_at'] for r in e['evidence']} == {e['payload']['entry_at'], e['payload']['exit_at']}
        s.evidence(e)
