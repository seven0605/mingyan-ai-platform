"""Runs on source on both OSes. Uses no real EXE, account, credential or model."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from uuid import uuid4
import zipfile

import certifi
import httpx
import pytest

from scripts import windows_payload as payload
from server import director, windows_launcher as launcher


ROOT = Path(__file__).resolve().parents[2]


def synthetic_package(tmp_path):
    source = tmp_path / '源代码'
    portable = tmp_path / '便携应用 副本'
    for name in payload.RUNTIME + ('dist/assets/index-QA012345.js',):
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith('.zip'):
            with zipfile.ZipFile(path, 'w') as z:
                for edition in ('studio', 'classic'):
                    z.writestr(edition + '/index.html', 'sample')
        elif name == 'dist/index.html':
            path.write_text('<script src="/assets/index-QA012345.js"></script>', encoding='utf-8')
        else:
            path.write_bytes(b'offline')
        target = portable / '_internal' / name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(path.read_bytes())
    (portable / 'MingyanAI.exe').write_bytes(b'placeholder, never executed')
    (portable / 'WindowsBuild.json').write_text(
        json.dumps({'platform':'windows-x64', 'buildId':'offline', 'testBuild':True}), 'utf-8-sig')
    ffmpeg = portable / '_internal/imageio_ffmpeg/binaries/ffmpeg-win-x64.exe'
    ffmpeg.parent.mkdir(parents=True)
    ffmpeg.write_bytes(b'ffmpeg-placeholder')
    return portable, source


def test_windows_packaging_and_non_recursive_uninstall(tmp_path):
    portable, source = synthetic_package(tmp_path)
    out, commands = tmp_path/'sample.zip', tmp_path/'files.nsh'
    payload.package(portable, source, 'offline', out, commands)
    with zipfile.ZipFile(out) as z:
        assert z.testzip() is None
        assert 'MingyanAI/_internal/server/canvas/editor.zip' in z.namelist()
    remove = commands.read_text('utf-8-sig').splitlines()
    assert all(line.startswith(('Delete "$INSTDIR\\', 'RMDir "$INSTDIR\\')) for line in remove)
    assert all('*' not in line and '/r ' not in line and 'MingyanAI.exe' not in line for line in remove)
    assert remove[-1] == 'RMDir "$INSTDIR\\_internal"'
    (portable / 'MingyanAI.exe').write_bytes(b'different')
    with pytest.raises(ValueError, match='content differs'):
        payload.verify_archive(payload.entries(portable), out)
    installer = (ROOT/'packaging/windows/installer.nsi').read_text('utf-8-sig')
    assert 'taskkill' not in installer.lower() and 'rmdir /r' not in installer.lower()
    assert '!include "${UNINSTALL_LIST}"' in installer
    compile((ROOT/'packaging/mingyan-ai.spec').read_text('utf-8'), 'mingyan-ai.spec', 'exec')


@pytest.mark.parametrize('name', [
    'server/asset-library.json', 'sync-device.json', '.env.local', 'mingyan.sqlite3', 'generated/one.wav',
    'secret.PEM', '../outside', 'a//b', 'aux.txt', 'a/CON', 'a/BAD.', 'a/test ', 'x:meta', 'a/*.png',
    'a/$INSTDIR', 'a/q"uote', 'a/b\\c', 'a/file.js.map', 'a/credentials.json',
])
def test_disallowed_windows_names(name):
    with pytest.raises(ValueError):
        payload.checked_name(name)


def test_windows_payload_trusts_only_the_installed_ca_bundle(tmp_path):
    portable, source = synthetic_package(tmp_path)
    name = '_internal/certifi/cacert.pem'
    bundle = portable / name
    bundle.parent.mkdir()
    bundle.write_bytes(Path(certifi.where()).read_bytes())
    archive, uninstall = tmp_path / 'portable.zip', tmp_path / 'files.nsh'
    payload.package(portable, source, 'offline', archive, uninstall)
    assert name.replace('/', '\\') in uninstall.read_text('utf-8-sig')
    with zipfile.ZipFile(archive) as z:
        assert z.read('MingyanAI/' + name) == bundle.read_bytes()
    extra = bundle.with_name('other.pem')
    extra.write_bytes(bundle.read_bytes())
    with pytest.raises(ValueError, match='disallowed'):
        payload.inventory(portable, source, 'offline')
    extra.unlink()
    bundle.write_bytes(bundle.read_bytes() + b'unexpected data')
    with pytest.raises(ValueError, match='CA bundle'):
        payload.inventory(portable, source, 'offline')


def test_unexpected_runtime_and_wrong_build_block_packaging(tmp_path):
    portable, source = synthetic_package(tmp_path)
    with pytest.raises(ValueError, match='identity'):
        payload.inventory(portable, source, 'other')
    (portable / '_internal/server/prompts/extra.md').write_bytes(b'extra')
    with pytest.raises(ValueError, match='differs'):
        payload.inventory(portable, source, 'offline')
    (source / 'dist/assets/untracked.txt').write_bytes(b'extra')
    with pytest.raises(ValueError, match='frontend'):
        payload.runtime_files(source)
    (source / 'dist/assets/untracked.txt').unlink()
    with zipfile.ZipFile(source/'server/canvas/editor.zip','w') as z:
        z.writestr('studio/index.html', 'only_one')
    with pytest.raises(ValueError, match='canvas'):
        payload.runtime_files(source)


def test_wrong_qa_profile_never_opens_data(tmp_path, monkeypatch):
    monkeypatch.setenv('MINGYAN_NO_BROWSER','1')
    monkeypatch.setenv('MINGYAN_VERIFY_ID', uuid4().hex)
    with pytest.raises(ValueError):
        launcher.run(tmp_path/'other', 8000, tmp_path)
    assert not (tmp_path / 'other').exists()
    for port in ('0', '-1', '65536', ''):
        monkeypatch.setenv('MINGYAN_PORT', port)
        with pytest.raises(ValueError):
            launcher.server_port()
    monkeypatch.setattr(sys,'platform','win32')
    assert not director.local_voice_available()


def test_occupied_port_never_opens_arbitrary_site(tmp_path, monkeypatch):
    monkeypatch.delenv('MINGYAN_VERIFY_ID', raising=False)
    monkeypatch.delenv('MINGYAN_NO_BROWSER', raising=False)
    monkeypatch.setattr(launcher.webbrowser, 'open', lambda *_: pytest.fail('unexpected navigation'))
    with socket.socket() as server:
        server.bind((launcher.HOST, 0))
        server.listen()
        port = server.getsockname()[1]
        assert launcher.run(tmp_path, port, tmp_path) == 1
        assert not (tmp_path/'mingyan.sqlite3').exists()


def test_windows_launcher_source_restart_and_review(tmp_path, monkeypatch):
    run_id = uuid4().hex
    profile = tmp_path / ('Mingyan-Windows-QA-' + run_id) / '明琰-QA-Data'
    working = tmp_path / '无关 目录'
    working.mkdir()
    static = tmp_path / '网页'
    static.mkdir()
    (static / 'index.html').write_text('<div id="root">明琰</div>', encoding='utf-8')
    with socket.socket() as sock:
        sock.bind((launcher.HOST, 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, MINGYAN_PORT=str(port), MINGYAN_DATA_DIR=str(profile), MINGYAN_NO_BROWSER='1',
               MINGYAN_VERIFY_ID=run_id, TMPDIR=str(tmp_path), PYTHONPATH=str(ROOT), PYTHONUTF8='1')
    # Load the actual launcher with a minimal frontend. No dependency on an existing Vite build.
    entry = ('from server import windows_launcher as w; import sys; '
             'raise SystemExit(w.run(w.data_dir(),w.server_port(),w.Path(sys.argv[1])))')
    base = f'http://127.0.0.1:{port}'
    projects = {}
    marker = profile/f'.desktop-{port}.id'
    monkeypatch.delenv('MINGYAN_VERIFY_ID', raising=False)
    monkeypatch.setenv('MINGYAN_NO_BROWSER', '1')
    previous = None
    for attempt in range(2):
        with (working/f'run{attempt}.log').open('wb') as logs:
            proc = subprocess.Popen([sys.executable, '-c', entry, str(static)], cwd=working, env=env,
                                    stdout=logs, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic()+25
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        pytest.fail((working/f'run{attempt}.log').read_text('utf-8')[-1200:])
                    if marker.is_file() and launcher.health_ready(port, marker.read_text('ascii')):
                        break
                    time.sleep(.1)
                else:
                    pytest.fail('isolated Windows entry point did not start')
                current = marker.read_text('ascii')
                assert current != previous and not launcher.health_ready(port,'0'*32)
                previous = current
                # Only a second launch of the same profile can reuse the server.
                assert launcher.run(profile, port, static) == 0
                assert launcher.run(working, port, static) == 1
                with httpx.Client(base_url=base, trust_env=False) as client:
                    health = client.get('/api/health')
                    assert health.headers['X-Mingyan-Pid'] == str(proc.pid)
                    assert health.headers['X-Mingyan-Verify'] == run_id
                    assert '明琰' in client.get('/').text
                    assert len(client.get('/api/projects').json()) == 2*attempt
                    if not attempt:
                        for title in ('短篇甲','短篇乙'):
                            pid = client.post('/api/projects',json={'name':title,'description':'QA'}).json()['id']
                            path = '/api/projects/'+pid
                            text = '第一章 夜雨\n'+title+'的原文。'
                            assert client.put(path+'/source',json={'title':title,'content':text}).is_success
                            assert client.post(path+'/analysis').json()['projectId'] == pid
                            state = client.get(path+'/director').json()
                            request = dict(action='confirm',step=0,revision=state['revision'],
                                           version=state['steps'][0]['version'],note=title)
                            assert client.post(path+'/director',json=request).json()['current']==1
                            assert client.post(path+'/director',json=request).status_code==409
                            projects[path]=(title,text)
                    for path,(title,text) in projects.items():
                        assert client.get(path+'/source').json()['content'] == text
                        state=client.get(path+'/director').json()
                        assert state['current']==1 and state['steps'][0]['note']==title
                        assert client.get(path+'/tasks').json() == []
                        assert client.get(path+'/assets').json() is None
                    sync=client.get('/api/sync/status')
                    assert sync.status_code==200 and 'apiKey' not in sync.text and 'baseUrl' not in sync.text
                    assert sync.json()['enabled'] is False
                    for path in ['operator/session','settings/text-model','settings/image-model','settings/video-model']:
                        forbidden=client.get('/api/'+path)
                        assert forbidden.status_code==403 and forbidden.headers['Cache-Control']=='no-store'
                    ports={port,18631,18632}
                    for edition in ('studio','classic'):
                        url=httpx.URL(client.get('/api/creative-canvas/'+edition).json()['url'])
                        assert url.host==launcher.HOST and url.port not in ports
                        ports.add(url.port)
                        page=client.get(str(url),headers={'Accept':'text/html'})
                        assert "connect-src 'self'" in page.headers['Content-Security-Policy']
                        cached=client.get(str(url),headers={'Accept':'text/html','If-None-Match':page.headers['etag']})
                        assert cached.status_code==304 and not cached.content
                    assert client.get('/api/health').headers['X-Mingyan-Blocked']=='0'
            finally:
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=10)


@pytest.mark.parametrize(('status','header','body','ready'), [
    (302,'a'*32,b'{"status":"ok","version":"1"}',False),
    (200,None,b'{"status":"ok","version":"1"}',False),
    (200,'a'*32,b'not json',False),
    (200,'a'*32,b'{"status":"busy","version":"1"}',False),
    (200,'a'*32,b'{"status":"ok","version":"1"}',True),
])
def test_only_matching_desktop_can_open_browser(monkeypatch,status,header,body,ready):
    attempts=[]
    class LocalReply:
        def __init__(self,host,port,timeout):
            assert host=='127.0.0.1' and port==8123
            self.status=status
        def request(self,method,path):
            attempts.append((method,path))
        def getresponse(self):
            return self
        def __enter__(self):
            return self
        def __exit__(self,*args):
            return False
        def getheader(self,key):
            assert key=='X-Mingyan-Instance'
            return header
        def read(self,n):
            return body[:n]
        def close(self):
            pass
    monkeypatch.setattr(launcher,'HTTPConnection',LocalReply)
    assert launcher.health_ready(8123,'a'*32) is ready
    assert attempts==[('GET','/api/health')]


def test_windows_build_uses_same_verified_payload_locally_and_in_workflow():
    build=(ROOT/'scripts/build-windows-test.ps1').read_text('utf-8-sig')
    workflow=(ROOT/'.github/workflows/windows-installer.yml').read_text('utf-8')
    for entry in (build,workflow):
        assert entry.index('scripts.windows_payload') < entry.index('Expand-Archive') < entry.index('test-windows-offline.ps1')
        assert '/DUNINSTALL_LIST=' in entry
    assert workflow.count('test-windows-offline.ps1') == 2
    assert 'Compress-Archive' not in build
    assert build.index('test-windows-offline.ps1') < build.index('Rename-Item -LiteralPath $ReleaseDir')
    assert 'server.windows_launcher' in (ROOT/'scripts/start-windows.ps1').read_text('utf-8-sig')
    for script in (ROOT/'scripts').glob('*windows*.ps1'):
        assert script.read_bytes().startswith(b'\xef\xbb\xbf')
    test=(ROOT/'scripts/test-windows-offline.ps1').read_text('utf-8-sig')
    assert 'UseProxy = $false' in test and 'AllowAutoRedirect = $false' in test
    assert 'X-Mingyan-Pid' in test and 'X-Mingyan-Verify' in test and 'X-Mingyan-Blocked' in test
    assert '127.0.0.1' in test and 'Invoke-RestMethod' not in test


def test_offline_verification_never_reads_or_writes_keyring(tmp_path, monkeypatch):
    run_id=uuid4().hex
    monkeypatch.setenv('MINGYAN_VERIFY_ID',run_id)
    monkeypatch.setenv('MINGYAN_NO_BROWSER','1')
    monkeypatch.setattr(launcher.tempfile,'gettempdir',lambda:str(tmp_path))
    store=launcher.verification_store(tmp_path/('Mingyan-Windows-QA-'+run_id)/'明琰-QA-Data')
    assert store.get('offline') is None
    with pytest.raises(RuntimeError):
        store.set('offline','sample')
    with pytest.raises(RuntimeError):
        store.reject(None)
    assert store.blocked_requests==1
