import hashlib
import json
import sqlite3
from uuid import uuid4

from fastapi.testclient import TestClient

from server.tests.test_director import VideoModel, app_for, setup
from server.tests.test_asset_automation import PNG


def test_inventory_files_are_local_and_current(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as c:
        url, _ = setup(c, tmp_path)
        prefix = url.removesuffix("/director")
        pid = prefix.split("/")[-1]
        other = c.post("/api/projects", json={"name": "独立项目"}).json()["id"]
        empty = f"/api/projects/{other}/media-library"
        assert c.get(empty).json()["items"] == []
        path = prefix + "/media-library"
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            data = json.loads(db.execute("SELECT payload FROM project_assets").fetchone()[0])
            asset = data["items"][0]
            ref = asset["referenceImages"][0]
            ref["url"] = "https://example.invalid/ignored"
            missing = str(uuid4())
            asset["referenceImages"].append({**ref, "id": missing, "role": "state", "stateLabel": "雨天"})
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(data),))
        result = c.get(path)
        assert result.status_code == 200 and "example.invalid" not in result.text
        assert "no-store" in result.headers["cache-control"]
        items = result.json()["items"]
        assert len(items) == 4
        assert any(i["bytes"] == 0 and "雨天" in i["detail"] for i in items)
        assert c.get(f"{path}/image-{missing}").status_code == 404
        target = "/image-" + ref["id"]
        assert c.get(path + target).content == PNG
        assert "attachment" in c.get(path + target + "?download=true").headers["content-disposition"]
        assert c.get(empty + target).status_code == 404
        assert c.delete(prefix).is_success
        for suffix in ("", target, target + "?thumbnail=true"):
            assert c.get(path + suffix).status_code == 404
        assert c.post(f"/api/project-trash/{pid}/restore").is_success
        assert c.get(path + target).content == PNG
        original = tmp_path / "generated" / pid / asset["id"] / (ref["id"] + ".png")
        moved = original.rename(tmp_path / "outside.png")
        try:
            original.symlink_to(moved)
        except OSError:
            # Windows without link creation permission still exercises a missing file.
            pass
        assert c.get(path + target).status_code == 404
        assert c.get(path + target + "?thumbnail=true").status_code == 404


def test_completed_media_range_and_partial_index(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as c:
        prefix, _ = setup(c, tmp_path)
        path = prefix.removesuffix("/director") + "/media-library"
        pid = prefix.split("/")[3]
        folder = tmp_path / "generated" / pid / "videos"
        folder.mkdir(exist_ok=True)
        vid, pending = str(uuid4()), str(uuid4())
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            for identifier, state in [(vid, "completed"), (pending, "failed")]:
                db.execute("""INSERT INTO video_generation_jobs(id,project_id,batch_id,plan_item_id,
                    title,prompt,seconds,aspect_ratio,reference_assets,model,status,created_at,updated_at)
                    VALUES(?,?,'batch','item','站台','private',10,'16:9','[]','model',?,'date','date')""",
                    (identifier, pid, state))
                (folder / (identifier + ".mp4")).write_bytes(b"0123456789")
            db.execute("UPDATE project_assets SET payload='broken'")
        response = c.get(path).json()
        assert response["warnings"] == ["图片"] and len(response["items"]) == 1
        assert response["items"][0]["key"] == "clip-" + vid
        part = c.get(f"{path}/clip-{vid}", headers={"Range": "bytes=2-5"})
        assert part.status_code == 206 and part.content == b"2345"
        assert c.get(f"{path}/clip-{pending}").status_code == 404


def test_media_tracks_follow_current_script_and_exports(tmp_path):
    from server.director import audio_path
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as c:
        director, _ = setup(c, tmp_path)
        pid = director.split("/")[3]
        route = director.removesuffix("/director") + "/media-library"
        line = c.get(director).json()["tracks"][0]
        key = hashlib.sha256(b"ID3-local-only").hexdigest()
        audio = audio_path(tmp_path, pid, key)
        audio.parent.mkdir(exist_ok=True)
        audio.write_bytes(b"ID3-local-only")
        batch, episode = str(uuid4()), str(uuid4())
        folder = tmp_path / "generated" / pid / "exports"
        folder.mkdir(exist_ok=True)
        (folder / (batch + ".mp4")).write_bytes(b"whole")
        (folder / (episode + ".mp4")).write_bytes(b"part")
        data = dict(clips=[{}], episodes=[dict(episodeNumber=1, clipCount=1, fileId=episode)])
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            takes = {line["id"]: {"mode": "upload", "key": key, "text": "新对白"}}
            db.execute("INSERT OR REPLACE INTO director_reviews VALUES(?,?,?)",
                       (pid, 1, json.dumps({"takes": takes})))
            db.execute("""INSERT INTO local_video_exports
                    VALUES(?,?,'b','f','completed',?,'created','updated')""", (batch, pid, json.dumps(data)))
        rows = c.get(route).json()["items"]
        voice = next(item for item in rows if item["kind"] == "voice")
        assert voice["detail"] == "新对白"
        address = route + "/" + voice["key"]
        assert c.get(address).content == b"ID3-local-only"
        assert c.get(address + "?thumbnail=true").status_code == 404
        videos = [c.get(route + "/" + item["key"]).content for item in rows if item["kind"] == "export"]
        assert videos == [b"whole", b"part"]
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            db.execute("UPDATE director_reviews SET payload='{}'")
        assert c.get(address).status_code == 404 and audio.exists()
