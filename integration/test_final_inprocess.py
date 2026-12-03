"""Real pinned file → unchanged models → events → API/DB, no listening sockets.
This is file integration, not live camera or independently labelled CV accuracy.
"""
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest
from api.tests.conftest import WORKER, make_zone
from cv.client import Backend, worker_config
from cv.sender import Outbox
from cv.worker import run


@pytest.mark.skipif(not os.getenv('ULYTAU_M1_CLIP') or not os.getenv('ULYTAU_MODELS'),
                    reason='requires permitted pinned clip and local weights')
@pytest.mark.parametrize('module,camera,endpoint', [
    ('yellow', 'cam-y-01', 'yellow'), ('parking', 'cam-p-01', 'parking')])
def test_real_file_to_api(clients, tmp_path, module, camera, endpoint):
    clip = Path(os.environ['ULYTAU_M1_CLIP'])
    assert hashlib.sha256(clip.read_bytes()).hexdigest() == 'f15a2299b70fe4f43b87e411ccc05641d34e4dd74139c3247acf61f630e3b3c0'
    admin = clients['admin']
    make_zone(admin, camera, points=[[.3,.54],[.6,.54],[.6,.85],[.3,.85]])

    class InProcessBackend(Backend):
        def __init__(self):
            self.acks = []
        def request(self, path, body=None, etag=None):
            response = (admin.get('/internal/v1/'+path, headers=WORKER) if body is None else
                        admin.post('/internal/v1/'+path, headers=WORKER, json=body))
            assert response.status_code == 200, response.text
            result = response.json()
            self.acks.extend(result.get('results', []))
            return result, response.headers.get('etag')

    backend = InProcessBackend()
    remote, _ = backend.config(camera)
    config = worker_config(remote, camera, dict(source_kind='file', interval_ms=400))
    output = tmp_path/'worker'
    stats = run(config, str(clip), datetime(2024,1,3,tzinfo=timezone.utc),
                Path(os.environ['ULYTAU_MODELS']), output)
    assert stats['frames'] == 38 and stats['tracked_observations'] > 0
    with sqlite3.connect(output/'worker.sqlite3') as db:
        queue = Outbox(db, camera, backend, output, tmp_path/'evidence')
        records = db.execute('SELECT body FROM records ORDER BY rowid').fetchall()
        for body, in records:
            queue.transmit(body)
        assert backend.acks and all(a['status'] == 'accepted' for a in backend.acks)
        backend.acks.clear()
        for body, in records:
            queue.transmit(body)
        assert all(a['status'] == 'duplicate' for a in backend.acks)
        events = [json.loads(body) for body, in records]
        assert any(e['type'] == 'visit.entered' for e in events)
        assert any(e['type'] == 'visit.left' for e in events)
        if module == 'parking':
            closed, = [e for e in events if e['type'] == 'parking.session_closed']
            assert closed['payload']['real_duration_ms'] == 3750
            assert closed['payload']['exit_at'] == '2024-01-03T00:00:10.417Z'
            assert closed['payload']['amount_kzt'] == 0
    path = '/api/v1/yellow/visits' if module == 'yellow' else '/api/v1/parking/sessions'
    journal = clients['operator'].get(path).json()['items']
    assert journal
    left, = [e for e in events if e['type'] == 'visit.left']
    detail = clients['operator'].get(path+'/'+left['visit_id']).json()
    assert detail['status'] == ('passed' if module == 'yellow' else 'closed')
    evidence = [e for e in detail['evidence'] if e['kind'] == 'frame']
    assert {e['captured_at'] for e in evidence} == {'2024-01-03T00:00:06.667Z', '2024-01-03T00:00:10.417Z'}
    assert all(e['integrity'] == 'ok' for e in evidence)
    result = clients['operator'].get('/api/v1/recognitions', params={'camera': camera}).json()
    assert result['total'] > 0
    assert clients['operator'].get(result['items'][0]['frame_url']).content.startswith(b'\xff\xd8')
