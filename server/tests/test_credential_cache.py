from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest
from fastapi.testclient import TestClient
from server.tests.owner import owner_headers
from keyring.errors import KeyringError

from server.app import create_app
from server.credential_store import SystemCredentialStore


def test_concurrent_and_repeated_reads_lookup_once_per_item(monkeypatch):
    calls = []; entered = Event(); release = Event()
    def read(service, name):
        calls.append((service, name)); entered.set(); assert release.wait(3)
        return 'synthetic-value'
    monkeypatch.setattr('server.credential_store.keyring.get_password', read)
    store = SystemCredentialStore('test-only')
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(store.get, 'text') for _ in range(12)]
        assert entered.wait(3); release.set()
        assert [f.result() for f in futures] == ['synthetic-value'] * 12
    assert store.get('text') == 'synthetic-value'
    assert calls == [('test-only', 'text')]


def test_missing_item_is_cached_but_successful_save_updates_it(monkeypatch):
    reads = []; writes = []
    monkeypatch.setattr('server.credential_store.keyring.get_password', lambda service, name: reads.append(name))
    monkeypatch.setattr('server.credential_store.keyring.set_password', lambda *args: writes.append(args))
    store = SystemCredentialStore('test-only')
    assert store.get('image') is None and store.get('image') is None
    store.set('image', 'synthetic-new')
    assert store.get('image') == 'synthetic-new'
    assert reads == ['image'] and len(writes) == 1


def test_denied_read_does_not_repeat_until_explicit_retry(monkeypatch):
    calls = []
    def denied(*args):
        calls.append(1); raise KeyringError('synthetic denial')
    monkeypatch.setattr('server.credential_store.keyring.get_password', denied)
    store = SystemCredentialStore('test-only')
    for _ in range(8):
        with pytest.raises(KeyringError): store.get('text')
    assert len(calls) == 1
    store.retry_failed('text')
    with pytest.raises(KeyringError): store.get('text')
    assert len(calls) == 2


def test_denied_save_keeps_previous_working_value(monkeypatch):
    monkeypatch.setattr('server.credential_store.keyring.get_password', lambda *args: 'synthetic-old')
    def denied(*args): raise KeyringError('synthetic denial')
    monkeypatch.setattr('server.credential_store.keyring.set_password', denied)
    store = SystemCredentialStore('test-only'); assert store.get('text') == 'synthetic-old'
    with pytest.raises(KeyringError): store.set('text', 'synthetic-new')
    assert store.get('text') == 'synthetic-old'


def test_new_store_does_not_reuse_previous_process_cache(monkeypatch):
    calls = []
    monkeypatch.setattr('server.credential_store.keyring.get_password', lambda service, name: calls.append(service) or service)
    one = SystemCredentialStore('one'); two = SystemCredentialStore('two')
    assert one.get('text') == 'one' and two.get('text') == 'two'
    assert SystemCredentialStore('one').get('text') == 'one'
    assert calls == ['one', 'two', 'one']


def test_settings_refreshes_do_not_repeat_denied_keychain_prompts_and_test_can_retry(tmp_path, monkeypatch):
    calls = []; network = []
    def denied(service, name):
        calls.append(name); raise KeyringError('synthetic denial')
    monkeypatch.setattr('server.credential_store.keyring.get_password', denied)
    app = create_app(data_dir=tmp_path, static_dir=tmp_path / 'missing',
        credential_store=SystemCredentialStore('test-only'), model_transport=httpx.MockTransport(
            lambda request: network.append(request) or httpx.Response(200, json={})))
    with TestClient(app) as client:
        # Saving only addresses/model IDs must not repeatedly invoke keychain.
        assert client.put('/api/settings/text-model', headers=owner_headers(client), json={'baseUrl': 'https://synthetic.invalid', 'model': 'test-model'}).status_code == 503
        for _ in range(5): assert client.get('/api/settings/text-model', headers=owner_headers(client)).status_code == 503
        assert calls == ['text-model-api-key']
        assert client.post('/api/settings/text-model/test', headers=owner_headers(client)).status_code == 503
        assert calls == ['text-model-api-key', 'text-model-api-key']
        assert network == []
