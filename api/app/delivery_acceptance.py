"""Controlled mail acceptance: init fresh storage → preview exact messages → explicit send.
Never schedules the whole outbox. Requires background delivery disabled and a reviewed digest.
"""
import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path
from uuid import uuid4

from .config import get_settings
from .db import SessionLocal
from .models import Delivery, IngestedEvent
from .services import delivery

MARKER = 'customer-mail-acceptance.json'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def private_write(path, data):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'wb') as f:
        f.write(data)


def fingerprint(msg):
    parts = [dict(name=p.get_filename(), sha256=digest(p.get_payload(decode=True)))
             for p in msg.iter_attachments()]
    return digest(json.dumps(dict(headers={k:str(msg[k]) for k in ('To','From','Subject','Message-ID')},
                                  body=msg.get_body(('plain',)).get_content(), attachments=parts),
                             sort_keys=True, ensure_ascii=False).encode())


def initialize(root, cameras, capture_reference):
    # Refuse all existing directories, including a public data directory.
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    marker = dict(run_id=uuid4().hex, not_before=datetime.now(timezone.utc).isoformat(),
                  cameras=sorted(set(cameras)), capture_reference=capture_reference)
    private_write(root/MARKER, json.dumps(marker, indent=2).encode())
    return marker


def scope():
    s = get_settings()
    if not os.environ.get('UV_DATA_DIR') or s.database_url or s.delivery_enabled:
        raise ValueError('explicit isolated UV_DATA_DIR, default SQLite and delivery_enabled=false required')
    root = s.data_dir.resolve()
    if root.stat().st_mode & 0o077:
        raise ValueError('data directory must be private')
    marker = json.loads((root/MARKER).read_text())
    if not s.delivery_not_before or s.delivery_not_before != datetime.fromisoformat(marker['not_before']):
        raise ValueError('delivery cutoff must match the acceptance marker')
    if set(filter(None, (c.strip() for c in s.delivery_camera_ids.split(',')))) != set(marker['cameras']):
        raise ValueError('camera allowlist must match the acceptance marker')
    if not s.smtp_allowed_recipients.strip() or s.deliver_synthetic:
        raise ValueError('explicit recipients required; synthetic delivery must remain disabled')
    if not s.public_base_url.startswith('https://'):
        raise ValueError('reviewed HTTPS card URL required')
    return marker


def preview(db, ids, directory, marker):
    if not ids or len(set(ids)) != len(ids):
        raise ValueError('select distinct delivery IDs explicitly')
    prepared = []
    for id_ in ids:
        row = db.get(Delivery, id_)
        if not row or row.status == 'sent' or row.synthetic or delivery._demo_object(db, row):
            raise ValueError('delivery is absent, already sent or demo/synthetic')
        reason = delivery.blocked_reason(db, row)
        if reason:
            raise ValueError(reason)
        event = db.get(IngestedEvent, row.event_id)
        if not event or event.status != 'accepted':
            raise ValueError('accepted source event required')
        msg = delivery.build_message(db, row)
        data = msg.as_bytes(policy=policy.SMTP)
        # Parse the wire format before fingerprinting: MIME newline normalization matters.
        key = fingerprint(BytesParser(policy=policy.default).parsebytes(data))
        prepared.append((row.id, data, dict(id=row.id, event_id=row.event_id, to=row.address,
                        subject=str(msg['Subject']), message_id=str(msg['Message-ID']), fingerprint=key,
                        eml_sha256=digest(data))))
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    for id_, data, _ in prepared:
        private_write(directory/f'{id_}.eml', data)
    manifest = dict(run_id=marker['run_id'], capture_reference=marker['capture_reference'],
                    messages=[info for _, _, info in prepared])
    raw = json.dumps(manifest, ensure_ascii=False, indent=2).encode()
    private_write(directory/'plan.json', raw)
    return digest(raw)


def send_reviewed(db, directory, confirmation, marker):
    raw = (directory/'plan.json').read_bytes()
    if digest(raw) != confirmation:
        raise ValueError('reviewed plan digest mismatch')
    plan = json.loads(raw)
    if plan['run_id'] != marker['run_id']:
        raise ValueError('plan belongs to another isolated run')
    s = get_settings()
    if not s.smtp_configured or not (s.smtp_ssl or s.smtp_starttls):
        raise ValueError('configured verified TLS SMTP required')
    expected = {}
    ids = []
    for info in plan['messages']:
        raw_message = (directory/f"{info['id']}.eml").read_bytes()
        if digest(raw_message) != info['eml_sha256']:
            raise ValueError('reviewed attachment/message changed')
        msg = BytesParser(policy=policy.default).parsebytes(raw_message)
        if fingerprint(msg) != info['fingerprint']:
            raise ValueError('reviewed message fingerprint mismatch')
        expected[info['message_id']] = info['fingerprint']
        ids.append(info['id'])

    def checked_transport(current):
        parsed = BytesParser(policy=policy.default).parsebytes(current.as_bytes(policy=policy.SMTP))
        if expected.get(str(current['Message-ID'])) != fingerprint(parsed):
            raise ValueError('message_changed_since_review')
        delivery.smtp_transport(current)

    # All normal gates, leases, status tracking and retry rules remain active.
    if delivery._transport is not None:
        raise ValueError('another transport is installed')
    delivery.set_transport(checked_transport)
    try:
        delivery.process_due(db, limit=len(ids), delivery_ids=ids)
    finally:
        delivery.set_transport(None)
    return [{'id':i, 'status':db.get(Delivery,i).status, 'error':db.get(Delivery,i).last_error} for i in ids]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='cmd', required=True)
    init = sub.add_parser('init')
    init.add_argument('directory', type=Path)
    init.add_argument('--camera', action='append', required=True)
    init.add_argument('--capture-reference', required=True)
    plan = sub.add_parser('plan')
    plan.add_argument('directory', type=Path)
    plan.add_argument('--id', type=int, action='append', required=True)
    send = sub.add_parser('send')
    send.add_argument('directory', type=Path)
    send.add_argument('--confirm-sha256', required=True)
    a = p.parse_args()
    try:
        if a.cmd == 'init':
            m = initialize(a.directory, a.camera, a.capture_reference)
            print('not_before='+m['not_before'])
            return 0
        marker = scope()
        if not (get_settings().data_dir/'ulytau.sqlite3').is_file():
            raise ValueError('initialize the isolated API database first')
        with SessionLocal() as db:
            if a.cmd == 'plan':
                print('review_sha256='+preview(db, a.id, a.directory, marker))
                print('PREPARED_ONLY: review local plan.json and .eml; no mail sent')
                return 0
            result = send_reviewed(db, a.directory, a.confirm_sha256, marker)
            print(json.dumps(result))
            return 0 if all(r['status']=='sent' for r in result) else 1
    except (ValueError, OSError, KeyError):
        # No SMTP credentials, plate strings or message body in console diagnostics.
        print('REFUSED: check private data scope, approved plan, evidence and delivery settings')
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
