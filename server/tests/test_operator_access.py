import hashlib
import secrets
import httpx
from fastapi.testclient import TestClient
from server.app import create_app
from server.tests.test_api import MemoryCredentialStore


def test_closed_user_and_separate_owner(tmp_path):
    def deny(_):
        raise AssertionError("unexpected network")
    key = secrets.token_hex(32)
    api = create_app(data_dir=tmp_path, credential_store=MemoryCredentialStore(),
                     operator_digest=hashlib.sha256(key.encode()).hexdigest(),
                     model_transport=httpx.MockTransport(deny))
    with TestClient(api) as c:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert c.get(path).status_code == 404
        for path in ("text-model", "image-model", "video-model", "video-backend", "comfyui-video", "video-catalog"):
            url = "/api/settings/" + path
            assert c.get(url).status_code == 403
            assert c.put(url, json={}).status_code == 403
            assert c.post(url+"/test").status_code == 403
        for path in ("/api/projects/example/asset-tunnel",
                     "/api/projects/example/hosted-assets", "/__canvas__/connect"):
            assert c.post(path).status_code == 403
        assert c.get("/api/sync/status").status_code == 200
        assert c.put("/api/sync/settings", json={}).status_code != 403
        assert c.get("/api/projects").status_code == 200
        unavailable = c.get("/api/runtime/availability")
        assert unavailable.status_code == 409 and "管理员" in unavailable.text
        assert "API 设置" not in unavailable.text
        assert c.get("/api/projects", headers={"Host":"foreign.invalid"}).status_code == 403
        for path in ("media", "models", "catalog"):
            response = c.get("/api/runtime/"+path)
            assert response.status_code == 200
            assert "baseUrl" not in response.text and "workflowJson" not in response.text
        route = "/api/operator/session"
        assert c.post(route, headers={"X-Mingyan-Key":"a"*64}).status_code == 403
        login = {"X-Mingyan-Key":key}
        assert c.post(route, headers={**login, "Origin":"https://foreign.invalid"}).status_code == 403
        session = c.post(route, headers=login)
        assert session.status_code == 200 and key not in session.text
        headers = {"X-Mingyan-Operator":session.json()["token"]}
        url = "/api/settings/text-model"
        assert c.put(url,headers=headers,json={"baseUrl":"https://synthetic.invalid", "model":"test", "apiKey":"synthetic"}).status_code == 200
        assert "synthetic" not in c.get("/api/runtime/models").text
        assert c.get(url).status_code == 403
        assert c.get(url,headers=headers).status_code == 200
        assert c.get("/api/sync/status",headers=headers).status_code == 200
        assert c.delete(route,headers=headers).status_code == 200
        assert c.get(url,headers=headers).status_code == 403
        token = c.post(route,headers=login).json()["token"]
        api.state.operator.sessions[token] = 0
        assert c.get(url,headers={"X-Mingyan-Operator":token}).status_code == 403


def test_no_default_owner(tmp_path):
    with TestClient(create_app(data_dir=tmp_path, credential_store=MemoryCredentialStore())) as c:
        assert c.post("/api/operator/session",headers={"X-Mingyan-Key":"0"*64}).status_code == 403


def test_private_session_status_is_read_only_and_ends_on_logout(tmp_path):
    key = secrets.token_hex(32)
    api = create_app(data_dir=tmp_path, credential_store=MemoryCredentialStore(),
                     operator_digest=hashlib.sha256(key.encode()).hexdigest())
    with TestClient(api) as client:
        session = "/api/operator/session"
        denied = client.get(session)
        assert denied.status_code == 403
        assert denied.headers["cache-control"] == "no-store"
        assert denied.headers["x-mingyan-session"] == "expired"
        login = client.post(session, headers={"X-Mingyan-Key": key})
        token = login.json()["token"]
        headers = {"X-Mingyan-Operator": token}
        before = api.state.operator.sessions[token]
        response = client.get(session, headers=headers)
        assert 0 < response.json()["seconds"] <= login.json()["seconds"]
        assert set(response.json()) == {"seconds"}
        assert api.state.operator.sessions[token] == before
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert client.delete(session, headers=headers).is_success
        assert client.get(session, headers=headers).status_code == 403
        assert token not in api.state.operator.sessions


def test_operator_validation_does_not_echo_credentials_or_workflows(tmp_path):
    store = MemoryCredentialStore()
    api = create_app(data_dir=tmp_path, credential_store=store)
    with TestClient(api) as client:
        headers = {"X-Mingyan-Operator": api.state.operator.issue()}
        private = "synthetic-private-field"
        for base in (f"https://{private}@example.invalid", f"https://example.invalid/v1?key={private}",
                     f"https://example.invalid/#{private}", "https://example.invalid:65536"):
            result = client.put("/api/settings/text-model", headers=headers,
                                json=dict(baseUrl=base, model="draft", apiKey=private))
            assert result.status_code == 422 and private not in result.text
            assert isinstance(result.json()["detail"], str)
            assert result.headers["cache-control"] == "no-store"
        result = client.put("/api/settings/image-model", headers=headers, json=dict(
            baseUrl="https://example.invalid", model="draft", apiKey=private * 90))
        assert result.status_code == 422 and private not in result.text
        result = client.put("/api/settings/comfyui-video", headers=headers,
                            json=dict(baseUrl="https://example.invalid", workflowName="test", workflowJson=private))
        assert result.status_code == 422 and private not in result.text
        assert not store.values


def test_all_models_require_a_fresh_key_after_endpoint_change(tmp_path):
    store = MemoryCredentialStore()
    api = create_app(data_dir=tmp_path, credential_store=store)
    with TestClient(api) as client:
        headers = {"X-Mingyan-Operator": api.state.operator.issue()}
        for kind in ("text", "image", "video"):
            route = f"/api/settings/{kind}-model"
            settings = dict(baseUrl="https://one.invalid/v1", model="a")
            assert client.put(route, headers=headers, json=dict(settings, apiKey="synthetic-A")).is_success
            same = client.put(route, headers=headers, json=dict(baseUrl=settings["baseUrl"]+"/", model="b"))
            assert same.json()["configured"]
            other = dict(settings, baseUrl="https://two.invalid/v1")
            assert client.put(route, headers=headers, json=other).status_code == 409
            assert client.get(route, headers=headers).json() == same.json()
            assert store.values[f"{kind}-model-api-key"] == "synthetic-A"
            switched = client.put(route, headers=headers, json=dict(other, apiKey="synthetic-B"))
            assert switched.json()["configured"] and switched.json()["baseUrl"] == other["baseUrl"]
            assert store.values[f"{kind}-model-api-key"] == "synthetic-B"
            assert "synthetic" not in switched.text
        assert b"synthetic-" not in (tmp_path / "mingyan.sqlite3").read_bytes()


def test_interrupted_provider_change_blocks_use_until_rebound_after_restart(tmp_path):
    from keyring.errors import KeyringError

    class Interrupted(MemoryCredentialStore):
        def set(self, name, value):
            super().set(name, value)
            if value == "synthetic-failed":
                raise KeyringError("simulated interruption after write")

    store = Interrupted()
    calls = []
    def create():
        return create_app(data_dir=tmp_path, credential_store=store, model_transport=httpx.MockTransport(
            lambda request: calls.append(request) or httpx.Response(500)))
    route = "/api/settings/text-model"
    first = dict(baseUrl="https://one.invalid/v1", model="draft")
    second = dict(first, baseUrl="https://two.invalid/v1")
    with TestClient(create()) as client:
        headers = {"X-Mingyan-Operator": client.app.state.operator.issue()}
        assert client.put(route, headers=headers, json=dict(first, apiKey="synthetic-A")).is_success
        result = client.put(route, headers=headers, json=dict(second, apiKey="synthetic-failed"))
        assert result.status_code == 503 and "synthetic-" not in result.text
    with TestClient(create()) as client:
        headers = {"X-Mingyan-Operator": client.app.state.operator.issue()}
        assert not client.get(route, headers=headers).json()["configured"]
        assert not client.put(route, headers=headers, json=first).json()["configured"]
        assert client.post(route+"/test", headers=headers).status_code == 409
        assert not calls
        assert client.put(route, headers=headers, json=dict(second, apiKey="synthetic-B")).json()["configured"]
    # A new project database must not adopt a previous installation's key.
    with TestClient(create_app(data_dir=tmp_path / "fresh", credential_store=store)) as client:
        headers = {"X-Mingyan-Operator": client.app.state.operator.issue()}
        assert not client.put(route, headers=headers, json=first).json()["configured"]
