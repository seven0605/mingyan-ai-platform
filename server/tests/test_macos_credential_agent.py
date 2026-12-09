import sys
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from keyring.errors import KeyringError
from server.macos_credential_agent import MacCredentialAgentStore

pytestmark = pytest.mark.skipif(sys.platform == 'win32', reason='macOS credential-agent ownership and POSIX mode checks do not apply to Windows')


def fixture(tmp_path):
    agent=tmp_path/'agent';agent.write_bytes(b'synthetic-executable');agent.chmod(0o500)
    return agent,MacCredentialAgentStore(agent,hashlib.sha256(agent.read_bytes()).hexdigest())


def test_concurrent_reads_use_one_verified_agent_and_never_put_key_in_arguments(tmp_path,monkeypatch):
    path,store=fixture(tmp_path);calls=[]
    def run(args,**kwargs):
        calls.append((args,kwargs))
        return SimpleNamespace(returncode=0,stdout=json.dumps(dict(ok=True,value='synthetic-secret')))
    monkeypatch.setattr('server.macos_credential_agent.subprocess.run',run)
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert list(pool.map(lambda _:store.get('text-model-api-key'),range(8)))==['synthetic-secret']*8
    assert len(calls)==1 and calls[0][0]==[str(path)]
    assert json.loads(calls[0][1]['input'])==dict(operation='get',name='text-model-api-key')
    assert calls[0][1]['capture_output'] is True


def test_save_uses_pipe_and_preserves_cache_if_rejected(tmp_path,monkeypatch):
    path,store=fixture(tmp_path);calls=[]
    def run(args,**kwargs):
        calls.append((args,kwargs));request=json.loads(kwargs['input'])
        return SimpleNamespace(returncode=1 if request.get('value')=='synthetic-denied' else 0,stdout='{"ok":true}')
    monkeypatch.setattr('server.macos_credential_agent.subprocess.run',run)
    store.set('text-model-api-key','synthetic-success')
    assert store.get('text-model-api-key')=='synthetic-success'
    with pytest.raises(KeyringError):store.set('text-model-api-key','synthetic-denied')
    assert store.get('text-model-api-key')=='synthetic-success'
    assert calls[0][0]==[str(path)] and 'synthetic-success' not in repr(calls[0][0])
    assert json.loads(calls[0][1]['input'])['value']=='synthetic-success'


@pytest.mark.parametrize('mode',['missing','tampered','symlink','writable'])
def test_missing_or_untrusted_agent_never_runs_or_falls_back(tmp_path,monkeypatch,mode):
    path,store=fixture(tmp_path);calls=[]
    if mode=='missing':path.unlink()
    elif mode=='tampered':path.chmod(0o700);path.write_bytes(b'changed')
    elif mode=='symlink':
        moved=path.with_name('other');path.rename(moved);path.symlink_to(moved)
    else:path.chmod(0o777)
    monkeypatch.setattr('server.macos_credential_agent.subprocess.run',lambda *a,**k:calls.append(a))
    with pytest.raises(KeyringError,match='校验失败'):store.get('text-model-api-key')
    assert calls==[]


def test_failure_does_not_expose_response_or_repeat_authorization(tmp_path,monkeypatch):
    path,store=fixture(tmp_path);calls=[]
    def run(*args,**kwargs):
        calls.append(args);return SimpleNamespace(returncode=1,stdout='synthetic-response-secret')
    monkeypatch.setattr('server.macos_credential_agent.subprocess.run',run)
    for _ in range(4):
        with pytest.raises(KeyringError) as failure:store.get('text-model-api-key')
        assert 'synthetic-response-secret' not in str(failure.value)
    assert len(calls)==1
    store.retry_failed('text-model-api-key')
    with pytest.raises(KeyringError):store.get('text-model-api-key')
    assert len(calls)==2
