"""Read-only scoring of own recordings against independent, exhaustive vehicle/visit labels.
No plate strings in output. Missing labels/measurements never become perfect scores.
"""
import argparse
import hashlib
import json
import math
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from statistics import mean

from .plates import evaluate, metrics, ratio


def distribution(values):
    if not values:
        return {'n': 0, 'mae_ms': None, 'p95_abs_ms': None, 'bias_ms': None}
    ordered = sorted(abs(v) for v in values)
    return {'n':len(values), 'mae_ms':mean(ordered),
            'p95_abs_ms':ordered[max(0, math.ceil(.95*len(ordered))-1)], 'bias_ms':mean(values)}


def score(db, labels, tolerance_ms=500):
    if (labels.get('schema') != 'ulytau.customer-eval.v1' or labels.get('complete') is not True
            or not labels.get('authorization_reference') or not labels.get('camera_id')):
        raise ValueError('exhaustive independent labels, camera and permission reference required')
    if type(tolerance_ms) is not int or tolerance_ms < 0:
        raise ValueError('nonnegative tolerance required')
    cameras = {r[0] for r in db.execute('SELECT DISTINCT camera FROM records')}
    if cameras - {labels['camera_id']}:
        raise ValueError('use one camera database per evaluation')
    refs = labels['references']
    if any(not isinstance(r.get('vehicle_id'), str) or not r['vehicle_id'] for r in refs):
        raise ValueError('independent vehicle IDs required for ownership evaluation')
    c = evaluate(db, refs)  # validates reference IDs, one-to-one mapping and plate alphabet
    events = {}
    for visit, body in db.execute('SELECT visit, body FROM records WHERE visit IS NOT NULL ORDER BY rowid'):
        events.setdefault(visit, []).append(json.loads(body))
    counter = Counter(fixed_tp=0, fixed_fp=0, fixed_fn=0, entry_expected=0, exit_expected=0,
                      entry_within_tolerance=0, exit_within_tolerance=0, missing_entry=0, missing_exit=0,
                      wrong_owner_known=0, evidence_pairs_reviewed=0, evidence_pairs_qualified=0,
                      extra_closed_sessions=0, entry_predictions=0, exit_predictions=0,
                      plate_observations_on_readable=0, wrong_plate_observations=0,
                      known_wrong_owner_observations=0, visits_with_wrong_plate_observation=0)
    errors = {k:[] for k in ('entry','exit','duration')}
    outcomes = Counter()
    matched = set()
    for ref in refs:
        rows = events.get(ref['visit_id'], [])
        if ref['visit_id'] is not None:
            matched.add(ref['visit_id'])
        by_type = {e['type']:e for e in rows}
        expected_outcome = ref.get('yellow_outcome')
        if expected_outcome not in (None, 'passed', 'resolved', 'fixed'):
            raise ValueError('unknown yellow outcome')
        actual_outcome = ('fixed' if 'yellow.fixed' in by_type else 'resolved' if 'yellow.resolved' in by_type
                          else 'passed' if 'visit.left' in by_type else 'unknown')
        if expected_outcome is not None:
            outcomes[f'{expected_outcome}->{actual_outcome}'] += 1
            actual, expected = actual_outcome == 'fixed', expected_outcome == 'fixed'
            counter['fixed_tp'] += actual and expected
            counter['fixed_fp'] += max(0, sum(e['type']=='yellow.fixed' for e in rows) - int(actual and expected))
            counter['fixed_fn'] += expected and not actual
        elif 'yellow.fixed' in by_type:
            raise ValueError('yellow outcome label required for matched yellow violation')
        predicted = rows[-1].get('plate') if rows else None
        text = predicted.get('text') if predicted and predicted.get('status') == 'read' else None
        # Only call it a known ownership error if the text belongs to a different labelled vehicle.
        if text and text != ref['plate']:
            counter['wrong_owner_known'] += any(r.get('vehicle_id') != ref.get('vehicle_id')
                                               and r.get('plate') == text for r in refs)
        # Final OCR alone conceals transient wrong assignments corrected later in the visit.
        wrong_during_visit = False
        for event in rows:
            reading = event.get('plate') or {}
            issued = reading.get('text') if reading.get('status') == 'read' else None
            if issued and ref['plate'] is not None:
                counter['plate_observations_on_readable'] += 1
                wrong = issued != ref['plate']
                counter['wrong_plate_observations'] += wrong
                wrong_during_visit |= wrong
                if wrong:
                    counter['known_wrong_owner_observations'] += any(
                        r['vehicle_id'] != ref['vehicle_id'] and r['plate'] == issued for r in refs)
        counter['visits_with_wrong_plate_observation'] += wrong_during_visit
        actual_ms = {}
        for name, kinds in (('entry', ('visit.entered',)), ('exit', ('visit.left','parking.session_closed'))):
            expected = ref.get(name+'_ms')
            if expected is None:
                continue
            if type(expected) is not int or expected < 0:
                raise ValueError('reference times must be nonnegative integer media milliseconds')
            counter[name+'_expected'] += 1
            counter[name+'_predictions'] += any(k in by_type for k in kinds)
            event = next((by_type[k] for k in kinds if k in by_type), None)
            if event is None:
                counter['missing_'+name] += 1
                continue
            at = event.get('media_time_ms')
            if type(at) is not int or at < 0:
                raise ValueError('prediction media time missing')
            actual_ms[name] = at
            error = at - expected
            errors[name].append(error)
            counter[name+'_within_tolerance'] += abs(error) <= tolerance_ms
        if ref.get('entry_ms') is not None and ref.get('exit_ms') is not None:
            expected_duration = ref['exit_ms']-ref['entry_ms']
            if expected_duration < 0:
                raise ValueError('negative reference duration')
            if len(actual_ms) == 2:
                errors['duration'].append(actual_ms['exit']-actual_ms['entry']-expected_duration)
        review = ref.get('evidence_review')
        if review is not None:
            if not expected_outcome == 'fixed':
                raise ValueError('two-frame Y review belongs to a fixed reference episode')
            ids, readable, same = review['evidence_ids'], review['readable'], review['same_vehicle']
            if (len(ids) != 2 or len(readable) != 2 or any(type(x) is not bool for x in readable)
                    or type(same) is not bool):
                raise ValueError('explicit independent review of both frames required')
            if any(readable) and ref['plate'] is None:
                raise ValueError('readable evidence requires a reference plate transcription')
            pair_matches = []
            for kind, id_ in zip(('yellow.detected','yellow.fixed'),ids):
                event = by_type.get(kind, {})
                pair_matches.append(any(e['evidence_id']==id_ and e['kind']=='frame'
                                        and e.get('captured_at')==event.get('observed_at')
                                        for e in event.get('evidence',[])))
            counter['evidence_pairs_reviewed'] += 1
            counter['evidence_pairs_qualified'] += len(set(ids))==2 and all(readable) and same and all(pair_matches)
    for visit, rows in events.items():
        if visit not in matched:
            counter['fixed_fp'] += sum(e['type']=='yellow.fixed' for e in rows)
            counter['extra_closed_sessions'] += sum(e['type']=='parking.session_closed' for e in rows)
            counter['entry_predictions'] += sum(e['type']=='visit.entered' for e in rows)
            counter['exit_predictions'] += any(e['type'] in ('visit.left','parking.session_closed') for e in rows)
    latency = {}
    for basis in ('capture_to_preview','receipt_to_commit'):
        samples = [x['ms'] for x in labels.get('latency_samples',[]) if x.get('basis')==basis]
        if any(type(x) not in (int,float) or not math.isfinite(x) or x < 0 for x in samples):
            raise ValueError('invalid measured latency')
        measured = distribution(samples)
        latency[basis] = {'n':measured['n'], 'mean_ms':measured['mae_ms'], 'p95_ms':measured['p95_abs_ms']}
    if any(x.get('basis') not in latency for x in labels.get('latency_samples',[])):
        raise ValueError('unknown latency clock basis')
    return {'counts':{**c, **counter}, 'plate_metrics':{**metrics(c),
            'wrong_text_on_issued_readable':ratio(c['issued_on_readable']-c['exact_on_readable'],c['issued_on_readable']),
            'known_wrong_owner_per_reference':ratio(counter['wrong_owner_known'],c['visits']),
            'wrong_plate_event_fraction':ratio(counter['wrong_plate_observations'],counter['plate_observations_on_readable']),
            'known_wrong_owner_event_fraction':ratio(counter['known_wrong_owner_observations'],counter['plate_observations_on_readable']),
            'visits_with_any_wrong_plate_fraction':ratio(counter['visits_with_wrong_plate_observation'],c['readable'])},
            'fixed_precision':ratio(counter['fixed_tp'],counter['fixed_tp']+counter['fixed_fp']),
            'fixed_recall':ratio(counter['fixed_tp'],counter['fixed_tp']+counter['fixed_fn']),
            'yellow_outcomes':dict(outcomes), 'tolerance_ms':tolerance_ms,
            'entry_recall_within_tolerance':ratio(counter['entry_within_tolerance'],counter['entry_expected']),
            'exit_recall_within_tolerance':ratio(counter['exit_within_tolerance'],counter['exit_expected']),
            'entry_precision_within_tolerance':ratio(counter['entry_within_tolerance'],counter['entry_predictions']),
            'exit_precision_within_tolerance':ratio(counter['exit_within_tolerance'],counter['exit_predictions']),
            'time_errors':{k:distribution(v) for k,v in errors.items()},
            'two_frame_quality':ratio(counter['evidence_pairs_qualified'],counter['evidence_pairs_reviewed']),
            'latency':latency, 'source':'independently_labelled_recording_not_live_acceptance'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('database',type=Path)
    p.add_argument('labels',type=Path)
    p.add_argument('--clip',type=Path,required=True)
    p.add_argument('--tolerance-ms',type=int,default=500)
    a = p.parse_args()
    labels = json.loads(a.labels.read_text())
    with a.clip.open('rb') as f:
        sha = hashlib.file_digest(f,'sha256').hexdigest()
    if labels.get('clip_sha256') != sha:
        raise ValueError('labels belong to another recording')
    wal = Path(str(a.database)+'-wal')
    if wal.exists() and wal.stat().st_size:
        raise ValueError('use a finalized database or a consistent SQLite backup, not an active WAL')
    with a.database.open('rb') as f:
        database_sha = hashlib.file_digest(f,'sha256').hexdigest()
    if labels.get('worker_database_sha256') != database_sha:
        raise ValueError('labels must pin the evaluated database snapshot')
    with closing(sqlite3.connect(a.database.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        result = score(db,labels,a.tolerance_ms)
    result['clip_sha256'] = sha
    result['worker_database_sha256'] = database_sha
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
