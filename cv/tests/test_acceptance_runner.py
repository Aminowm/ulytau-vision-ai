"""Acceptance orchestration safeguards. No network, model or public service calls."""
import json
import os
from pathlib import Path
import subprocess
import sys

from deploy.acceptance.run import environment, junit_status, GROUPS


def test_inherited_production_config_is_removed(tmp_path, monkeypatch):
    monkeypatch.setenv('UV_DATABASE_URL','production-db')
    monkeypatch.setenv('UV_WORKER_TOKEN','private')
    monkeypatch.setenv('HTTPS_PROXY','private-proxy')
    monkeypatch.setenv('PYTEST_ADDOPTS','--ignore=everything')
    env = environment(tmp_path,Path('/models'),Path('/clip'),Path('/mediamtx'))
    assert env['UV_DATABASE_URL'] == ''
    assert env['UV_DATA_DIR'] == str(tmp_path/'data')
    assert not {'UV_WORKER_TOKEN','HTTPS_PROXY','PYTEST_ADDOPTS'} & env.keys()
    assert env['UV_SMTP_HOST'] == ''


def test_skips_and_empty_collection_are_not_pass(tmp_path):
    path=tmp_path/'junit.xml'
    for xml, code, expected in [
        ('<testsuite><testcase /></testsuite>',0,'PASS'),
        ('<testsuite><testcase><skipped /></testcase></testsuite>',0,'FAIL'),
        ('<testsuite><testcase><failure /></testcase></testsuite>',1,'FAIL'),
        ('<testsuite />',0,'FAIL'),
        ('<testsuite><testcase /></testsuite>',1,'FAIL')]:
        path.write_text(xml)
        assert junit_status(path,code)['status'] == expected
    path.unlink()
    assert junit_status(path,0)['status'] == 'FAIL'


def test_plan_does_not_require_network_or_existing_assets():
    script=Path(__file__).resolve().parents[2]/'deploy/acceptance/run.py'
    result=subprocess.run([sys.executable,str(script),'--models','/absent/models',
        '--clip','/absent/clip','--mediamtx','/absent/mediamtx'],capture_output=True,text=True,check=True)
    plan=json.loads(result.stdout)
    assert plan['mode']=='PLAN_ONLY' and plan['live_camera']=='NOT_TESTED'
    assert set(plan['groups']) == set(GROUPS)


def test_checkout_env_file_blocks_execution(tmp_path, monkeypatch):
    import pytest
    from types import SimpleNamespace
    from deploy.acceptance import run
    monkeypatch.setattr(run, 'ROOT', tmp_path)
    monkeypatch.setattr(run.sys, 'platform', 'darwin')
    source = tmp_path/'api/app/services/sources.py'
    source.parent.mkdir(parents=True)
    source.touch()
    (tmp_path/'.env').write_text('DO_NOT_READ=private')
    with pytest.raises(ValueError, match='without .env'):
        run.preflight(SimpleNamespace())
