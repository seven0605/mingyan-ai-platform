"""Only temporary projects and simulated providers are used."""
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from server import app
from server.tests.test_longform import app_for
from server.tests.test_one_click_video import VideoModel, seed_video


def ready(client, root):
    prefix, _, _, lib = seed_video(client, root)
    # seed_video creates image records directly without finishing the card text.
    for item in lib["items"]:
        item.update(description="已保存资料", visualAnchor="手写特征")
    saved = client.put(prefix + "/assets", json=lib)
    saved.raise_for_status()
    return prefix, saved.json()


def stamps(lib):
    return dict(expectedUpdatedAt=lib["updatedAt"],
                expectedScreenplayUpdatedAt=lib["screenplayUpdatedAt"],
                expectedStoryboardUpdatedAt=lib["storyboardUpdatedAt"] or "")


def test_refresh_is_idempotent_and_rejects_unseen_revisions(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, lib = ready(client, tmp_path)
        calls = list(model.network)
        url = prefix + "/assets/extract"
        initial = client.get(prefix + "/assets").json()
        for key in stamps(lib):
            for other in ("", "earlier"):
                response = client.post(url, params={**stamps(lib), key: other})
                assert response.status_code == 409 and "未覆盖" in response.text
        fresh = client.post(url, params=stamps(lib))
        assert fresh.status_code == 200 and fresh.json() == initial
        assert client.get(prefix + "/assets").json() == initial
        assert model.network == calls


@pytest.mark.parametrize("change", ["manual", "board", "new", "script"])
def test_extract_must_not_overwrite_a_racing_change(tmp_path, monkeypatch, change):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, lib = ready(client, tmp_path)
        calls = list(model.network)
        database = tmp_path / "mingyan.sqlite3"
        if change == "new":
            with sqlite3.connect(database) as db:
                db.execute("DELETE FROM project_assets")
        build = app.build_asset_library

        def race(*args):
            result = build(*args)
            # Simulate a tab or worker finishing after the read, before commit.
            with sqlite3.connect(database) as db:
                if change == "board":
                    db.execute("UPDATE project_storyboards SET updated_at='new-board' WHERE episode_number=1")
                elif change == "script":
                    db.execute("UPDATE project_screenplays SET status='draft'")
                else:
                    lib["items"][0]["description"] = "另一个窗口的手改"
                    db.execute("INSERT OR REPLACE INTO project_assets "
                               "(project_id,payload,screenplay_updated_at,storyboard_updated_at,updated_at) "
                               "VALUES (?,?,?,?,?)", (prefix.split("/")[-1], json.dumps(lib),
                               lib["screenplayUpdatedAt"], lib["storyboardUpdatedAt"], lib["updatedAt"]))
            return result

        monkeypatch.setattr(app, "build_asset_library", race)
        refresh = client.post(prefix + "/assets/extract")
        assert refresh.status_code == 409 and "未覆盖" in refresh.text
        saved = client.get(prefix + "/assets").json()
        assert saved["updatedAt"] == lib["updatedAt"]
        assert saved["items"][0]["description"] == lib["items"][0]["description"]
        assert saved["items"][0]["referenceImages"] == lib["items"][0]["referenceImages"]
        assert model.network == calls
