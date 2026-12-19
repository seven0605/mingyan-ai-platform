"""Integrity checks use temporary projects, local fixtures and mock transports only."""
import base64
import hashlib
import io
import json
import os
import sqlite3
import wave
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from server import director, hosted_assets
from server.tests.link_support import make_test_link
from server.tests.owner import owner_headers
from server.tests.test_director import post, setup
from server.tests.test_film_cut import setup_cut
from server.tests.test_film_h8 import Service, app, video
from server.tests.test_hosted_assets import setup as library
from server.tests.test_local_export import synthetic_media
from server.tests.test_one_click_video import VideoModel, app_for, deferred, request
from server.tests.test_prepared_film import bundle


def first_image(root, url, plan):
    ref = plan["items"][0]["assetReferences"][0]
    path = root / "generated" / url.split("/")[3] / ref["assetId"] / (ref["imageId"] + ".png")
    return ref, path


def approve_pictures(client, url):
    for stage in range(4):
        assert post(client, url).json()["current"] == stage + 1


def replace_bytes(path):
    content = path.read_bytes()
    path.write_bytes(bytes([content[0] ^ 1]) + content[1:])
    return content


@pytest.mark.parametrize("failure", ["empty", "file", "folder", "hardlink"])
def test_unavailable_picture_blocks_all_readers(tmp_path, failure):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as c:
        url, plan = setup(c, tmp_path)
        prefix = url.removesuffix("/director")
        ref, path = first_image(tmp_path, url, plan)
        approve_pictures(c, url)
        if failure == "empty":
            path.write_bytes(b"")
        elif failure == "folder":
            moved = path.parent.rename(tmp_path / "outside")
            make_test_link(path.parent, moved)
        else:
            moved = path.rename(tmp_path / "other.png")
            if failure == "hardlink":
                os.link(moved, path)
            else:
                make_test_link(path, moved)
        assert c.get(url).json()["current"] == 3
        assert post(c, url).status_code == 409
        image = f"{prefix}/assets/{ref['assetId']}/images/{ref['imageId']}"
        assert c.get(image).status_code == 404
        assert c.get(prefix + "/media-library/image-" + ref["imageId"]).status_code == 404
        assert not c.get(prefix + "/video-plan").json()["items"][0]["ready"]
        model.network.clear()
        assert c.post(prefix + "/video-plan/queue", json=request(plan)).status_code == 409
        assert not model.network


def test_jpeg_and_image_specific_identity_master(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as c:
        url, plan = setup(c, tmp_path)
        ref, path = first_image(tmp_path, url, plan)
        prefix = url.removesuffix("/director")
        jpeg = path.rename(path.with_suffix(".jpeg"))
        image = f"{prefix}/assets/{ref['assetId']}/images/{ref['imageId']}"
        assert c.get(image).content == jpeg.read_bytes()
        keys = [str(uuid4()), str(uuid4())]
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            data = json.loads(db.execute("SELECT payload FROM project_assets").fetchone()[0])
            item = next(i for i in data["items"] if i["id"] == ref["assetId"])
            item["identityMasters"] = [dict(id=k, url="local", sourceImageId=ref["imageId"],
                                             createdAt="2026-01-01T00:00:00Z") for k in keys]
            item["identityMasterId"] = keys[0]
            item["referenceImages"][0]["identityReferenceImageId"] = keys[1]
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(data),))
        master = jpeg.parent / ("identity-" + keys[1] + ".png")
        master.write_bytes(b"")
        assert "身份母版" in c.get(url).json()["steps"][3]["reason"]
        assert not c.get(prefix + "/video-plan").json()["items"][0]["ready"]
        master.write_bytes(jpeg.read_bytes())
        approve_pictures(c, url)
        raw = replace_bytes(master)
        assert c.get(url).json()["current"] == 3
        master.write_bytes(raw)
        assert c.get(url).json()["current"] == 4


def test_confirmed_image_replaced_under_same_name_and_size(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as c:
        url, plan = setup(c, tmp_path)
        _, path = first_image(tmp_path, url, plan)
        approve_pictures(c, url)
        assert post(c, url, "original").is_success
        state = post(c, url).json()
        assert state["current"] == 5
        version = state["steps"][3]["version"]
        replace_bytes(path)
        changed = c.get(url).json()
        assert changed["current"] == 3 and changed["steps"][3]["ready"]
        assert c.post(url, json=dict(revision=state["revision"], step=3, version=version,
                                     action="confirm")).status_code == 409
        assert post(c, url).json()["current"] == 4
        assert post(c, url).json()["current"] == 5


def test_legacy_database_approval_preserved_until_explicit_reconfirmation(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as c:
        url, plan = setup(c, tmp_path)
        _, path = first_image(tmp_path, url, plan)
        approve_pictures(c, url)
        previous = c.get(url).json()["steps"][2]["version"]
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            revision = db.execute("SELECT updated_at FROM project_assets").fetchone()[0]
            data = json.loads(db.execute("SELECT payload FROM director_reviews").fetchone()[0])
            data["checks"]["3"] = director.digest(previous, revision)
            db.execute("UPDATE director_reviews SET payload=?", (json.dumps(data),))
        status = c.get(url).json()
        assert status["current"] == 4
        assert c.post(url, json=dict(revision=status["revision"], step=3,
                                     version=status["steps"][3]["version"], action="confirm")).is_success
        replace_bytes(path)
        assert c.get(url).json()["current"] == 3


def test_changed_take_never_plays_or_qualifies_for_progress(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as c:
        url, _ = setup(c, tmp_path)
        approve_pictures(c, url)
        line = c.get(url).json()["tracks"][0]
        buf = io.BytesIO()
        with wave.open(buf, "wb") as sound:
            sound.setparams((1, 2, 24000, 0, "NONE", ""))
            sound.writeframes(bytes(48000))
        result = post(c, url, "upload", line=line["id"], text=line["text"],
                      audio=base64.b64encode(buf.getvalue()).decode())
        key = result.json()["tracks"][0]["key"]
        assert post(c, url).json()["current"] == 5
        media = url.removesuffix("/director") + "/media-library"
        entry = f"{media}/voice-{line['id']}-{key}"
        assert c.get(entry).is_success
        replace_bytes(director.audio_path(tmp_path, url.split("/")[3], key))
        assert c.get(entry).status_code == c.get(url + "/audio/" + key).status_code == 404
        assert not next(i for i in c.get(media).json()["items"] if i["kind"] == "voice")["bytes"]
        assert c.get(url).json()["current"] == 4
        assert post(c, url).status_code == 409


@pytest.mark.parametrize("backend", ["h3", "api"])
def test_deferred_job_cannot_submit_replaced_picture(tmp_path, monkeypatch, backend):
    class Model(VideoModel):
        def respond(self, req):
            if req.url.path == "/v1/models":
                self.network.append(req.url.path)
                return httpx.Response(200, json={"data": [{"id": "user-video"}]})
            return super().respond(req)

    work = deferred(monkeypatch)
    model = Model(tmp_path)
    with TestClient(app(tmp_path, model) if backend == "api" else app_for(tmp_path, model)) as c:
        url, plan = setup(c, tmp_path)
        prefix = url.removesuffix("/director")
        _, path = first_image(tmp_path, url, plan)
        if backend == "api":
            video(c)
        selected = [plan["items"][0]["id"]]
        queued = c.post(prefix + "/video-plan/queue", json=request(plan, itemIds=selected))
        assert queued.is_success, queued.text
        replace_bytes(path)
        model.network.clear()
        fn, args, kwargs = work[-1]
        fn(*args, **kwargs)
        assert not model.prompts and not model.compilations and not model.network
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            status, error = db.execute("SELECT status,error FROM video_generation_jobs").fetchone()
            assert status in ("failed", "interrupted") and "参考图" in error, (status, error)


def test_changed_quote_selection_and_library_version(tmp_path):
    model = VideoModel(tmp_path)
    library(tmp_path, "https://video.invalid")
    with TestClient(app(tmp_path, model)) as c:
        url, plan = setup(c, tmp_path)
        video(c)
        _, path = first_image(tmp_path, url, plan)
        prefix = url.removesuffix("/director")
        selected = [i["id"] for i in plan["items"]]
        route = prefix + "/video-plan"
        preview = c.post(route + "/preview-api", json={"selectedItemIds": selected}).json()
        assert c.post(route, json={"itemIds": selected}).is_success
        links = prefix + "/hosted-assets"
        owner = owner_headers(c)
        original = c.get(links, headers=owner).json()["version"]
        replace_bytes(path)
        model.network.clear()
        assert "参考图内容已变化" in c.get(links, headers=owner).json()["message"]
        assert c.post(route + "/queue").status_code == 409
        assert c.post(route, json={"itemIds": selected}).is_success
        assert c.get(links, headers=owner).json()["version"] != original
        assert c.get(links + "/missing?version=" + original, headers=owner).status_code == 409
        assert c.post(links + "?version=" + original, headers=owner, json={"urls": ["ignored"]}).status_code == 409
        body = request(plan, requestId=str(uuid4()), quoteVersion=preview["quoteVersion"])
        result = c.post(route + "/queue", json=body)
        assert result.status_code == 409 and "重新预检" in result.text
        assert not model.network


def test_provider_verification_rechecks_local_content(tmp_path):
    base = "https://video.invalid"
    library(tmp_path, base)
    path = tmp_path / "file.png"
    path.write_bytes(b"local")
    link = base + "/media/" + hashlib.sha256(b"local").hexdigest() + ".png"

    def service(req):
        assert req.method == "GET"
        replace_bytes(path)
        return httpx.Response(200, content=b"local")

    with pytest.raises(RuntimeError):
        hosted_assets.bind(tmp_path, str(uuid4()), base, {"image": path}, [link],
                           transport=httpx.MockTransport(service))
    assert not (tmp_path / "asset-links").exists()


def test_prepared_media_corruption_and_changed_take_reuse(tmp_path, synthetic_media):
    service = Service(synthetic_media)
    with TestClient(app(tmp_path, service)) as c:
        base, plan, _, cut = setup_cut(c, tmp_path)
        _, path = first_image(tmp_path, base + "/director", plan)
        replace_bytes(path)
        changed = c.get(base + "/film/cut").json()
        assert changed["fingerprint"] != cut["fingerprint"] and not changed["clips"][0]["takeId"]
        pid = c.post("/api/projects", json={"name": "自备"}).json()["id"]
        route = f"/api/projects/{pid}/film/prepared"
        result = c.post(route + "/import", content=bundle(synthetic_media),
                        headers={"Content-Type": "application/zip"}).json()
        key = result["media"]["0.wav"]["key"]
        assert c.get(route + "/media/" + key).is_success
        replace_bytes(tmp_path / "generated" / pid / "prepared" / key)
        assert c.get(route + "/media/" + key).status_code == 409


def test_h3_receipt_recovers_with_no_reference_files_or_uploads(tmp_path, monkeypatch):
    work = deferred(monkeypatch)
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as c:
        url, plan = setup(c, tmp_path)
        prefix = url.removesuffix("/director")
        _, path = first_image(tmp_path, url, plan)
        queued = c.post(prefix + "/video-plan/queue", json=request(plan, itemIds=[plan["items"][0]["id"]]))
        assert queued.is_success
        work.clear()
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            db.execute("UPDATE video_generation_jobs SET status='interrupted',provider_task_id='existing'")
        path.unlink()
        model.network.clear()
        result = c.post(prefix + "/tasks/resume")
        assert result.is_success, result.text
        for fn, args, kwargs in work:
            fn(*args, **kwargs)
        assert model.network == ["/history/existing", "/view"]
        assert not model.compilations and not model.prompts
        assert c.get(prefix + "/videos/" + queued.json()[0]["id"] + "/content").content == b"synthetic-mp4"


def test_snapshot_reports_changed_approved_picture_and_previous_voice(tmp_path):
    from server import local_snapshot

    live = tmp_path / "live"
    live.mkdir()
    with TestClient(app_for(live, VideoModel(live))) as c:
        url, plan = setup(c, live)
        _, image = first_image(live, url, plan)
        approve_pictures(c, url)
        pid = url.split("/")[3]
        key = hashlib.sha256(b"voice").hexdigest()
        line = c.get(url).json()["tracks"][0]["id"]
        with sqlite3.connect(live / "mingyan.sqlite3") as db:
            review = json.loads(db.execute("SELECT payload FROM director_reviews").fetchone()[0])
            review["previousTakes"] = {line: {"key": key}}
            db.execute("UPDATE director_reviews SET payload=?", (json.dumps(review),))
        replace_bytes(image)
    archive = tmp_path / "copy"
    report = local_snapshot.create(live, archive)
    assert sum(report["changed"].values()) == 1
    assert report["missing"] == {"previousVoice": 1}
    with pytest.raises(local_snapshot.SnapshotError, match="缺失素材"):
        local_snapshot.restore(archive, tmp_path / "restored", report["sha256"])


def test_prepared_count_and_legacy_snapshot_recheck(tmp_path, synthetic_media):
    from server import local_snapshot

    live = tmp_path / "live"
    live.mkdir()
    with TestClient(app(live, Service(synthetic_media))) as c:
        video(c)
        pid = c.post("/api/projects", json={"name": "自备"}).json()["id"]
        route = f"/api/projects/{pid}/film/prepared"
        result = c.post(route + "/import", content=bundle(synthetic_media),
                        headers={"Content-Type": "application/zip"}).json()
        path = live / "generated" / pid / "prepared" / result["media"]["0.wav"]["key"]
    archive = tmp_path / "copy"
    report = local_snapshot.create(live, archive)
    assert report["media"]["prepared"] == len({v["key"] for v in result["media"].values()})
    assert local_snapshot.restore(archive, tmp_path / "restored", report["sha256"]) == report
    replace_bytes(path)
    old = tmp_path / "legacy"
    assert local_snapshot.create(live, old)["changed"]["prepared"] == 1
    manifest = old / "snapshot.json"
    data = json.loads(manifest.read_bytes())
    data["format"] = "mingyan-local-1"
    data["audit"] = local_snapshot._audit(old, data["files"])
    manifest.write_text(json.dumps(data))
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    assert local_snapshot.verify(old, digest)["changed"]["prepared"] == 1
    with pytest.raises(local_snapshot.SnapshotError, match="缺失素材"):
        local_snapshot.restore(old, tmp_path / "rejected", digest)
    assert hashlib.sha256(manifest.read_bytes()).hexdigest() == digest


def test_invalid_selected_state_cannot_be_saved(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as c:
        url, plan = setup(c, tmp_path)
        ref, path = first_image(tmp_path, url, plan)
        alt = str(uuid4())
        route = url.removesuffix("/director") + "/video-plan"
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            data = json.loads(db.execute("SELECT payload FROM project_assets").fetchone()[0])
            item = next(i for i in data["items"] if i["id"] == ref["assetId"])
            item["referenceImages"].append(dict(item["referenceImages"][0], id=alt, role="state", stateLabel="夜晚"))
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(data),))
        first = plan["items"][0]["id"]
        choice = {"itemIds": [first], "referenceImageIds": {first: {ref["assetId"]: alt}}}
        assert c.post(route, json=choice).status_code == 409
        (path.parent / (alt + ".png")).write_bytes(path.read_bytes())
        assert c.post(route, json=choice).is_success


@pytest.mark.parametrize("link", ["hardlink", "empty"])
def test_invalid_clip_cannot_play_or_export(tmp_path, synthetic_media, link):
    from server.tests.test_local_export import app as offline_app, seed

    with TestClient(offline_app(tmp_path)) as c:
        prefix, batch, jobs = seed(c, tmp_path, synthetic_media)
        clip = tmp_path / "generated" / prefix.split("/")[-1] / "videos" / (jobs[0] + ".mp4")
        if link == "hardlink":
            os.link(clip, tmp_path / "other.mp4")
        else:
            clip.write_bytes(b"")
        assert c.get(prefix + "/videos/" + jobs[0] + "/content").status_code == 404
        assert c.get(prefix + "/media-library/clip-" + jobs[0]).status_code == 404
        assert not c.get(prefix + "/exports/batches").json()[0]["ready"]
        assert c.post(prefix + "/exports", json={"batchId": batch}).status_code == 409


def test_replaced_export_not_reused_or_returned(tmp_path, synthetic_media):
    from server.tests.test_local_export import app as offline_app, seed

    with TestClient(offline_app(tmp_path)) as c:
        prefix, batch, _ = seed(c, tmp_path, synthetic_media, items=("e1-g1", "e2-g1"))
        route = prefix + "/exports"
        assert c.post(route, json={"batchId": batch}).is_success
        first = c.get(route).json()[0]
        assert len(first["episodes"]) == 2
        media = prefix + "/media-library"
        rows = [r for r in c.get(media).json()["items"] if r["kind"] == "export"]
        assert len(rows) == 3
        for url in [first["downloadUrl"], first["episodes"][0]["downloadUrl"]]:
            assert c.get(url, headers={"Range": "bytes=0-9"}).status_code == 206
        folder = tmp_path / "generated" / first["projectId"] / "exports"
        for path in folder.glob("*.mp4"):
            replace_bytes(path)
        assert c.get(first["downloadUrl"]).status_code == 404
        assert c.get(first["episodes"][0]["downloadUrl"]).status_code == 404
        assert all(c.get(media + "/" + item["key"]).status_code == 404 for item in rows)
        again = c.post(route, json={"batchId": batch})
        assert again.is_success and again.json()["id"] != first["id"]
        recovered = c.get(route).json()[0]
        assert recovered["status"] == "completed" and c.get(recovered["downloadUrl"]).is_success


def test_package_rechecks_copied_bytes_and_removes_partial_zip(tmp_path, monkeypatch):
    model = VideoModel(tmp_path)
    library(tmp_path, "https://video.invalid")
    with TestClient(app(tmp_path, model)) as c:
        url, plan = setup(c, tmp_path)
        video(c)
        prefix = url.removesuffix("/director")
        assert c.post(prefix + "/video-plan", json={"itemIds": [plan["items"][0]["id"]]}).is_success
        links = prefix + "/hosted-assets"
        owner = owner_headers(c)
        version = c.get(links, headers=owner).json()["version"]
        original = hosted_assets.inventory

        def change_while_packing(*args, **kwargs):
            indexed, missing = original(*args, **kwargs)
            replace_bytes(next(iter(missing.values())))
            return indexed, missing

        monkeypatch.setattr(hosted_assets, "inventory", change_while_packing)
        reply = c.get(links + "/missing?version=" + version, headers=owner)
        assert reply.status_code == 409 and "打包时素材内容已变化" in reply.text
        assert not list(tmp_path.rglob("references.zip"))


def test_operator_binding_rechecks_saved_selection_after_slow_link_check(tmp_path):
    class Model(VideoModel):
        def respond(self, req):
            if not req.url.path.startswith("/media/"):
                return super().respond(req)
            with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
                db.execute("DELETE FROM video_production_plans")
            return httpx.Response(200, content=self.raw)

    model = Model(tmp_path)
    library(tmp_path, "https://video.invalid")
    with TestClient(app(tmp_path, model)) as c:
        url, plan = setup(c, tmp_path)
        video(c)
        prefix = url.removesuffix("/director")
        _, image = first_image(tmp_path, url, plan)
        model.raw = image.read_bytes()
        assert c.post(prefix + "/video-plan", json={"itemIds": [plan["items"][0]["id"]]}).is_success
        links = prefix + "/hosted-assets"
        owner = owner_headers(c)
        version = c.get(links, headers=owner).json()["version"]
        link = "https://video.invalid/media/" + hashlib.sha256(model.raw).hexdigest() + ".png"
        response = c.post(links + "?version=" + version, json={"urls": [link]}, headers=owner)
        assert response.status_code == 409 and not (tmp_path / "asset-links").exists()
