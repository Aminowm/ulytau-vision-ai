"""Isolated macOS acceptance runner. Default: plan only; --run opens loopback test sockets.
Never starts/stops a deployed stand. Automatic PASS is not physical LIVE acceptance.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
CLIP_SHA = 'f15a2299b70fe4f43b87e411ccc05641d34e4dd74139c3247acf61f630e3b3c0'
GROUPS = {
    'rtsp': ['cv/tests/test_rtsp.py', 'integration/test_two_cameras.py'],
    'gateway': ['integration/test_live_gateway.py'],
    'smtp': ['api/tests/test_smtp_local.py',
        'api/tests/test_m14_synthetic.py::test_synthetic_letter_blocked_by_default_and_marked_when_allowed',
        'api/tests/test_m19_demo.py::test_demo_camera_never_sends_mail_even_after_retry',
        'api/tests/test_m19_demo.py::test_non_demo_camera_still_delivers',
        'api/tests/test_m19_demo.py::test_demo_suffix_camera_blocked_without_scenarios'],
    'process_control': ['api/tests/test_m18_live.py'],
}


def environment(root, models, clip, mediamtx):
    # No inherited UV_*, credentials, proxies, pytest options or PYTHONPATH.
    env = {k: os.environ[k] for k in ('PATH','HOME','USER','LOGNAME','LANG','LC_CTYPE') if k in os.environ}
    env.update(PYTHONPATH=os.pathsep.join((str(ROOT), str(ROOT/'api'))),
        TMPDIR=str(root/'tmp'), MPLCONFIGDIR=str(root/'mpl'),
        PYTHONPYCACHEPREFIX=str(root/'pycache'), PYTHONUNBUFFERED='1',
        UV_DATA_DIR=str(root/'data'), UV_DATABASE_URL='', UV_SMTP_HOST='',
        UV_SERVE_WEB_DIST='false', ULYTAU_MODELS=str(models), ULYTAU_M1_CLIP=str(clip),
        ULYTAU_TEST_CLIP=str(clip), ULYTAU_TEST_MEDIAMTX=str(mediamtx),
        ULYTAU_TEST_ANPR='baseline', ULYTAU_ACCEPTANCE_GATEWAY='1')
    return env


def junit_status(path, returncode):
    try:
        doc = ET.parse(path).getroot()
        cases = list(doc.iter('testcase'))
        failed = sum(c.find('failure') is not None or c.find('error') is not None for c in cases)
        skipped = sum(c.find('skipped') is not None for c in cases)
        ok = returncode == 0 and bool(cases) and failed == skipped == 0
        return dict(status='PASS' if ok else 'FAIL', tests=len(cases), failed=failed,
                    skipped=skipped, exit_code=returncode)
    except (OSError, ET.ParseError):
        return dict(status='FAIL', reason='missing_or_invalid_junit', exit_code=returncode)


def preflight(args):
    if sys.platform != 'darwin': raise ValueError('This acceptance entry point requires macOS')
    if not (ROOT/'api/app/services/sources.py').is_file():
        raise ValueError('Run from the integrated checkout containing the Claude gateway')
    if any(p.exists() for p in (ROOT/'.env', ROOT/'api/.env')):
        raise ValueError('Use a dedicated checkout without .env files; do not remove deployment configuration')
    for module in ('pytest','av','cv2','onnxruntime','supervision','aiosmtpd','fastapi'):
        if importlib.util.find_spec(module) is None: raise ValueError('Missing dependency: '+module)
    for key in ('vehicle.onnx','text_detector.onnx','text_reader.onnx','dictionary.yml'):
        if not (args.models/key).is_file(): raise ValueError('Missing model asset: '+key)
    if not args.mediamtx.is_file() or not os.access(args.mediamtx, os.X_OK):
        raise ValueError('MediaMTX executable missing')
    with args.clip.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != CLIP_SHA:
            raise ValueError('Expected the pinned permitted test recording')
    openssl = shutil.which('openssl')
    if not openssl: raise ValueError('openssl missing')
    help_result = subprocess.run([openssl,'req','-help'], capture_output=True, text=True, timeout=10)
    if '-addext' not in help_result.stdout+help_result.stderr:
        raise ValueError('openssl req lacks -addext; use a compatible local OpenSSL on PATH')
    with socket.socket() as s: s.bind(('127.0.0.1',0))
    proc = subprocess.run(['pgrep','-a','-f',Path(__file__).name.replace('.', '[.]')],
                          capture_output=True, text=True, timeout=10)
    if str(os.getpid()) not in proc.stdout.split():
        raise ValueError('pgrep cannot see runner process; run in ordinary macOS Terminal')


def run_group(name, nodes, root, env):
    work = root/name
    work.mkdir(mode=0o700)
    xml = work/'junit.xml'
    command = [sys.executable,'-m','pytest',*[str(ROOT/n) for n in nodes],
        '-q','-s','--tb=short',f'--basetemp={work / "pytest"}',f'--junitxml={xml}',
        '-o',f'cache_dir={work / "cache"}']
    proc = None
    try:
        with (work/'run.log').open('w') as log:
            proc = subprocess.Popen(command, cwd=work, env=env, stdout=log,
                                    stderr=subprocess.STDOUT, start_new_session=True)
            code = proc.wait(timeout=360)
        return junit_status(xml, code)
    except subprocess.TimeoutExpired:
        return dict(status='FAIL', reason='timeout')
    finally:
        # Only the process group created by this runner; never killall/pkill.
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try: proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=10)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--models', type=Path, required=True)
    p.add_argument('--clip', type=Path, required=True)
    p.add_argument('--mediamtx', type=Path, required=True)
    p.add_argument('--run', action='store_true', help='execute; otherwise print a plan without sockets')
    p.add_argument('--group', choices=list(GROUPS), action='append', help='rerun only named failed group(s)')
    args = p.parse_args()
    for key in ('models','clip','mediamtx'): setattr(args,key,getattr(args,key).resolve())
    names = list(dict.fromkeys(args.group or GROUPS))
    if not args.run:
        print(json.dumps(dict(mode='PLAN_ONLY', groups={k:GROUPS[k] for k in names},
                              live_camera='NOT_TESTED'), indent=2))
        return 0
    os.umask(0o077)
    root = Path(tempfile.mkdtemp(prefix='ulytau-acceptance-'))
    (root/'tmp').mkdir(mode=0o700)
    env = environment(root,args.models,args.clip,args.mediamtx)
    report = dict(automatic_tests='FAIL', live_camera='NOT_TESTED',
                  source_kind='permitted_file_over_local_rtsp_rtmp',
                  requested_groups=names, all_groups_requested=set(names)==set(GROUPS), groups={})
    rev = subprocess.run(['git','-C',str(ROOT),'rev-parse','HEAD'], capture_output=True,text=True)
    report['code_commit'] = rev.stdout.strip()
    try:
        preflight(args)
        report['preflight'] = 'PASS'
        for name in names:
            result = run_group(name,GROUPS[name],root,env)
            report['groups'][name] = result
            print(name+': '+result['status'],flush=True)
        report['automatic_tests'] = ('PASS' if all(r['status']=='PASS' for r in report['groups'].values()) else 'FAIL')
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        report.setdefault('preflight', 'FAIL')
        report['reason'] = str(exc)
    except KeyboardInterrupt:
        report['reason'] = 'interrupted_by_operator'
    finally:
        (root/'report.json').write_text(json.dumps(report,indent=2))
        checks = ('freshness','receipt_vs_capture_time','reconnect','multiple_vehicles','plate_binding',
                  'yellow_pass','yellow_resolved','yellow_fixed','parking_free','parking_paid','evidence_integrity')
        (root/'manual-template.json').write_text(json.dumps(dict(
            source_type=None, authorization_reference=None, camera_id=None, operator=None,
            checks={k:dict(status='NOT_RUN',observed_at=None,evidence_ids=[],notes='') for k in checks}),indent=2))
        print('GROUPS: '+', '.join(names))
        print('AUTOMATIC_TESTS: '+report['automatic_tests'])
        print('REAL_LIVE_CAMERA: NOT_TESTED')
        print('Private report: '+str(root/'report.json'))
    return 0 if report['automatic_tests']=='PASS' else 1

if __name__ == '__main__':
    raise SystemExit(main())
