"""Manual edits in another window must outlive late AI responses."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event

from fastapi.testclient import TestClient
import pytest

from server.tests.test_direct_screenplay_approval import draft
from server.tests.test_longform import Model, app_for


def test_two_windows_can_only_save_one_revision_and_no_stale_request_is_charged(tmp_path):
    model = Model()
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, script = draft(client, 1)
        path = prefix+"/screenplay"
        params = {"expectedUpdatedAt":script["updatedAt"]}
        calls = len(model.calls)

        def edit(line):
            local = deepcopy(script)
            local["episodes"][0]["scenes"][0]["beats"][0]["text"] = line
            return client.put(path, json=local, params=params)

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(edit, ["手改甲","手改乙"]))
        assert sorted(r.status_code for r in results) == [200,409]
        winning = next(r for r in results if r.is_success).json()
        assert "未覆盖" in next(r for r in results if not r.is_success).json()["detail"]
        assert client.post(path+"/episodes/1/refine", params=params).status_code == 409
        assert client.post(path, params=params, json=dict(adaptationMode="faithful", targetSeconds=60, episodeCount=1)).status_code == 409
        assert client.post(path+"/approve", json={**params, "acceptCurrentDraft":True}).status_code == 409
        assert client.get(path).json() == winning
        assert len(model.calls) == calls
        revised = client.post(path+"/episodes/1/refine", params={"expectedUpdatedAt":winning["updatedAt"]})
        revised.raise_for_status()
        assert revised.json()["updatedAt"] != winning["updatedAt"]
        assert len(model.calls) == calls+1


@pytest.mark.parametrize("change", ["edit","approve","source"])
def test_late_refine_never_overwrites_a_newer_revision(tmp_path,change):
    active, release = Event(), Event()

    class SlowModel(Model):
        delayed = False
        def respond(self, request):
            reply = super().respond(request)
            if self.delayed:
                active.set()
                assert release.wait(6)
            return reply

    model = SlowModel()
    with TestClient(app_for(tmp_path,model)) as c:
        prefix,script = draft(c,1)
        path = prefix+"/screenplay"
        params = {"expectedUpdatedAt":script["updatedAt"]}
        model.delayed = True
        with ThreadPoolExecutor() as pool:
            future = pool.submit(c.post, path+"/episodes/1/refine", params=params)
            try:
                assert active.wait(4)
                if change=="edit":
                    script["episodes"][0]["scenes"][0]["beats"][0]["text"] = "手动改过的镜头"
                    c.put(path, json=script, params=params).raise_for_status()
                elif change=="approve":
                    c.post(path+"/approve", json={**params, "acceptCurrentDraft":True}).raise_for_status()
                else:
                    c.put(prefix+"/source",json=dict(title="站台",content="第一章 来信\n新版本。")).raise_for_status()
                saved=c.get(path).json()
            finally:
                release.set()
            response=future.result()
        assert response.status_code==409 and "可能已计费" in response.json()["detail"]
        assert c.get(path).json()==saved
