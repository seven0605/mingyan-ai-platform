"""Faulted tasks must never be paid for again on the strength of a stale screen."""
import pytest
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient

from server import hosted_assets
from server.app import connect, utc_now
from server.tests.test_film_h8 import Service, app
from server.tests.test_local_export import synthetic_media
from server.tests.test_production import prepare


@pytest.fixture
def queue(tmp_path, synthetic_media, monkeypatch):
    calls = []
    service = Service(synthetic_media)
    with TestClient(app(tmp_path, service)) as client:
        base, batch = prepare(client, tmp_path, 1)
        monkeypatch.setattr(BackgroundTasks, "add_task",
                            lambda self, func, *args, **kwargs: calls.append((func.__name__, args)))
        yield client, base + "/tasks", batch, tmp_path / "mingyan.sqlite3", calls
    assert not service.created


def listing(client, url):
    response = client.get(url)
    assert response.status_code == 200
    return {t["id"]: t for t in response.json()}


@pytest.mark.parametrize("change", ["partial", "extra", "newer", "now_queued", "now_pending"])
def test_stale_selection_rejected_as_a_unit(queue, change):
    c, url, batch, path, calls = queue
    versions = {key: t["updatedAt"] for key, t in listing(c, url).items()}
    key = next(iter(versions))
    with connect(path) as db:
        if change == "partial":
            del versions[key]
        elif change == "extra":
            versions["other"] = "time"
        elif change == "newer":
            db.execute("UPDATE video_generation_jobs SET updated_at=? WHERE id=?", (utc_now(), key))
        elif change == "now_queued":
            db.execute("UPDATE video_generation_jobs SET status='queued' WHERE id=?", (key,))
        else:
            db.execute("UPDATE api_video_requests SET pending=1 WHERE job_id=?", (key,))
    before = listing(c, url)
    response = c.post(url + "/resume", json={"expectedInterrupted": versions})
    assert response.status_code == 409 and "未恢复" in response.text
    assert listing(c, url) == before and not calls


@pytest.mark.parametrize("legacy", [False, True])
def test_unconfirmed_order_does_not_block_independent_sibling(queue, legacy):
    c, url, batch, path, calls = queue
    key, other = listing(c, url)
    with connect(path) as db:
        db.execute("UPDATE video_generation_jobs SET status='failed' WHERE id=?", (key,))
        db.execute("UPDATE api_video_requests SET pending=1 WHERE job_id=?", (key,))
    rows = listing(c, url)
    assert rows[key]["recoveryBlock"] == "unknown" and "recoveryBlock" not in rows[other]
    assert c.post(f"{url}/{key}/retry").status_code == 409
    assert not calls
    payload = {"expectedInterrupted": {other: rows[other]["updatedAt"]}}
    response = c.post(url + "/resume", **({} if legacy else {"json": payload}))
    assert response.status_code == 200
    assert [t["id"] for t in response.json()] == [other]
    assert listing(c, url)[key] == rows[key]
    assert calls == [("process_video_batch", (batch,))]
    assert c.post(url + "/resume", json=payload).status_code == 409
    assert len(calls) == 1


def test_ordered_batch_waits_for_predecessor(queue):
    c, url, batch, path, calls = queue
    key, other = listing(c, url)
    with connect(path) as db:
        db.execute("UPDATE video_generation_jobs SET backend='comfyui'")
        db.execute("UPDATE video_generation_jobs SET status='failed' WHERE id=?", (key,))
    rows = listing(c, url)
    assert rows[other]["recoveryBlock"] == "predecessor"
    assert c.post(url + "/resume").status_code == 409 and not calls


def test_refund_and_pending_have_distinct_actions(queue, monkeypatch):
    c, url, batch, path, calls = queue
    monkeypatch.setattr(hosted_assets, "enabled", lambda root: True)
    key, other = listing(c, url)
    with connect(path) as db:
        db.execute("UPDATE video_generation_jobs SET status='failed'")
        db.execute("INSERT INTO prepared_films VALUES(?,?,?)", (url.split("/")[3], "{}", batch))
        db.execute("UPDATE api_video_requests SET pending=1 WHERE job_id=?", (key,))
    rows = listing(c, url)
    assert rows[key]["recoveryBlock"] == "unknown"
    assert rows[other]["recoveryBlock"] == "refund"
    assert c.post(f"{url}/{other}/retry").status_code == 409
    assert listing(c, url) == rows and not calls


def test_image_guard_and_expired_retry(queue):
    c, url, batch, path, calls = queue
    pid = url.split("/")[3]
    with connect(path) as db:
        db.execute("""INSERT INTO asset_generation_jobs
            (id,project_id,batch_id,asset_id,asset_kind,title,prompt,aspect_ratio,model,status,created_at,updated_at)
            VALUES('image',?,'images','a','character','测试','test','1:1','mock','failed',?,?)""",
            (pid, utc_now(), utc_now()))
        db.execute("INSERT INTO image_submission_guard VALUES('image',?,'a')", (pid,))
    rows = listing(c, url)
    retry = url + "/image/retry"
    assert rows["image"]["recoveryBlock"] == "unknown"
    assert c.post(retry).status_code == 409
    with connect(path) as db:
        db.execute("DELETE FROM image_submission_guard WHERE job_id='image'")
    before = listing(c, url)
    assert c.post(retry, json={"expectedUpdatedAt": "expired"}).status_code == 409
    assert listing(c, url) == before and not calls
    response = c.post(retry, json={"expectedUpdatedAt": before["image"]["updatedAt"]})
    assert response.status_code == 200
    assert response.json()["attemptCount"] == before["image"]["attemptCount"] + 1
    assert len(calls) == 1
