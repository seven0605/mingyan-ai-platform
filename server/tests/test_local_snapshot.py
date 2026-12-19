from contextlib import closing
import hashlib
import json
import os
import sqlite3

import pytest
from fastapi.testclient import TestClient

from server import local_snapshot as snapshots
from server.app import initialize_database
from server.tests.test_director import app_for, VideoModel, setup, post


def empty(tmp_path):
    live = tmp_path / '原目录 #100%'
    initialize_database(live / snapshots.DATABASE)
    return live, tmp_path / "快照", tmp_path / "恢复"


def test_offline_recover_director_checkpoints_trash_and_uncheckpointed_wal(tmp_path):
    live, archive, restored = empty(tmp_path)
    with TestClient(app_for(live, VideoModel(live))) as client:
        url, _ = setup(client, live)
        for _ in range(4):
            assert post(client, url, note="保留这份人工批注").is_success
        assert post(client, url, 'original').is_success
        checkpoint = post(client, url).json()
        assert checkpoint["current"] == 5
        media = url.removesuffix("/director") + "/media-library"
        previous = client.get(media).json()["items"]
        deleted = client.post('/api/projects', json={"name": "临时删除"}).json()["id"]
        assert client.delete('/api/projects/' + deleted).is_success
    (live / 'operator.key').write_text("test-only")
    (live / 'sync.json').write_text("test-only")
    with closing(sqlite3.connect(live / snapshots.DATABASE)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("UPDATE projects SET name='未合并的内容' WHERE id=?", (deleted,))
        db.commit()
        assert (live / (snapshots.DATABASE + '-wal')).stat().st_size > 0
        report = snapshots.create(live, archive)
    assert report['projects'] == 2 and report['trashed'] == 1 and not report['missing']
    assert sum(report['media'].values()) == 3
    digest = report['sha256']
    assert snapshots.verify(archive, digest) == report
    assert snapshots.restore(archive, restored, digest) == report
    assert {p.name for p in restored.iterdir()} == {snapshots.DATABASE, 'generated'}
    with TestClient(app_for(restored, VideoModel(restored))) as client:
        assert len(client.get("/api/projects").json()) == 1
        assert client.get(url).json() == checkpoint
        assert client.get(media).json()["items"] == previous
        assert client.post('/api/project-trash/' + deleted + '/restore').json()['name'] == '未合并的内容'
        assert len(client.get("/api/projects").json()) == 2
    assert snapshots.verify(archive, digest) == report
    with closing(sqlite3.connect(live / snapshots.DATABASE)) as db:
        assert db.execute('SELECT COUNT(*) FROM project_trash').fetchone()[0] == 1


def test_source_missing_media_requires_explicit_restore(tmp_path):
    live, archive, restored = empty(tmp_path)
    with TestClient(app_for(live, VideoModel(live))) as client:
        setup(client, live)
    next((live / 'generated').rglob('*.png')).unlink()
    report = snapshots.create(live, archive)
    assert sum(report['missing'].values()) == 1
    with pytest.raises(snapshots.SnapshotError, match='缺失素材'):
        snapshots.restore(archive, restored, report['sha256'])
    assert not restored.exists()
    assert snapshots.restore(archive, restored, report['sha256'], allow_incomplete=True) == report


@pytest.mark.parametrize("fault", ["changed", "absent", "extra", "database", "manifest", "unexpected", "unsafe"])
def test_restore_refuses_changes_even_if_allow_incomplete(tmp_path, fault):
    live, archive, restored = empty(tmp_path)
    (live / "generated").mkdir()
    (live / "generated/data").write_bytes(b'123')
    digest = snapshots.create(live, archive)['sha256']
    media = archive / "generated/data"
    manifest = archive / snapshots.MANIFEST
    if fault == "changed":
        media.write_bytes(b'321')
    elif fault == "absent":
        media.unlink()
    elif fault == "extra":
        (archive / 'generated/extra').touch()
    elif fault == "database":
        (archive / snapshots.DATABASE).write_bytes(b'not a database')
    elif fault == "manifest":
        manifest.write_bytes(manifest.read_bytes() + b' ')
    elif fault == "unexpected":
        (archive / 'mingyan.sqlite3-wal').touch()
    elif fault == "unsafe":
        data = json.loads(manifest.read_bytes())
        data["files"]["../outside"] = data["files"].pop("generated/data")
        manifest.write_text(json.dumps(data))
        digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    with pytest.raises(snapshots.SnapshotError):
        snapshots.restore(archive, restored, digest, allow_incomplete=True)
    assert not restored.exists() and not (tmp_path / "outside").exists()


def test_refuse_active_jobs_and_unconfirmed_receipts(tmp_path):
    live, archive, _ = empty(tmp_path)
    with closing(sqlite3.connect(live / snapshots.DATABASE)) as db:
        for sql, table in [
            ("INSERT INTO film_runs VALUES('project','{\"status\":\"running\"}')", 'film_runs'),
            ("INSERT INTO api_video_requests VALUES('test','mock',10,1,1)", 'api_video_requests'),
            ("INSERT INTO image_submission_guard VALUES('id','project','asset')", 'image_submission_guard'),
        ]:
            db.execute(sql)
            db.commit()
            with pytest.raises(snapshots.SnapshotError, match="活动任务"):
                snapshots.create(live, archive)
            assert not archive.exists()
            db.execute('DELETE FROM ' + table)
            db.commit()


@pytest.mark.parametrize("failure", ["database", "media", "disk", "destination"])
def test_concurrent_changes_or_disk_failure_do_not_publish_partial_archives(tmp_path, monkeypatch, failure):
    live, archive, _ = empty(tmp_path)
    (live / "generated").mkdir()
    image = live / "generated/image"
    image.write_bytes(b'abc')
    copy = snapshots._hash
    def simulate(path, destination=None):
        result = copy(path, destination)
        if destination and path == image:
            if failure == "database":
                with closing(sqlite3.connect(live / snapshots.DATABASE)) as db:
                    db.execute("PRAGMA user_version=401")
            if failure == "media":
                image.write_bytes(b'def')
            if failure == "disk":
                raise OSError("injected disk failure")
            if failure == "destination":
                archive.mkdir()
                (archive / 'unrelated').write_text("not ours")
        return result
    monkeypatch.setattr(snapshots, "_hash", simulate)
    with pytest.raises(OSError if failure == "disk" else snapshots.SnapshotError):
        snapshots.create(live, archive)
    if failure == "destination":
        assert (archive / 'unrelated').read_text() == "not ours"
    else:
        assert not archive.exists()
    assert not list(tmp_path.glob(".mingyan-snapshot-*"))


def test_refuses_linked_media_nested_destinations_and_existing_profiles(tmp_path):
    live, archive, _ = empty(tmp_path)
    digest = snapshots.create(live, archive)['sha256']
    for dest in (live, archive, archive / 'nested'):
        with pytest.raises(snapshots.SnapshotError):
            snapshots.restore(archive, dest, digest)
    with pytest.raises(snapshots.SnapshotError):
        snapshots.create(live, live / "nested")
    (live / "generated").mkdir()
    original = tmp_path / "elsewhere"
    original.write_bytes(b"test")
    linked = live / "generated/link"
    os.link(original, linked)
    with pytest.raises(snapshots.SnapshotError):
        snapshots.create(live, tmp_path / "copy")
    linked.unlink()
    try:
        linked.symlink_to(original)
    except OSError:
        return
    with pytest.raises(snapshots.SnapshotError):
        snapshots.create(live, tmp_path / "copy")


def test_drift_before_snapshot_is_reported_separately_from_archive_tamper(tmp_path):
    live, archive, restored = empty(tmp_path)
    with TestClient(app_for(live, VideoModel(live))) as client:
        url, _ = setup(client, live)
        prefix = url.removesuffix('/director')
        pid = prefix.split('/')[-1]
        line = client.get(url).json()['tracks'][0]['id']
    from uuid import uuid4
    key = hashlib.sha256(b'original').hexdigest()
    eid, vid, ep = (str(uuid4()) for _ in range(3))
    folder = live / "generated" / pid
    for name in ['director/' + key + '.mp3', 'exports/' + eid + '.mp4',
                 'videos/' + vid + '.mp4', 'exports/' + ep + '.mp4']:
        path = folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b'altered')
    payload = dict(result=dict(sha256=key), clips=[dict(id=vid, sha256=key)],
                   episodes=[dict(fileId=ep, episodeNumber=1, clipCount=1, sha256=key)])
    with closing(sqlite3.connect(live / snapshots.DATABASE)) as db:
        db.execute("""INSERT INTO video_generation_jobs
            (id,project_id,batch_id,plan_item_id,title,prompt,seconds,aspect_ratio,
             reference_assets,model,status,created_at,updated_at)
            VALUES (?,?,'test','e1-g1','明琰测试','',1,'16:9','[]','mock','completed','','')""", (vid, pid))
        takes = {line: dict(key=key, mode='render')}
        db.execute('INSERT OR REPLACE INTO director_reviews VALUES (?,1,?)', (pid, json.dumps(dict(takes=takes))))
        db.execute("INSERT INTO local_video_exports VALUES (?,?,'test','mock','completed',?,'','')",
                   (eid, pid, json.dumps(payload)))
        db.commit()
    report = snapshots.create(live, archive)
    assert report['changed'] == dict(voice=1, clip=1, export=2)
    assert not report['missing']
    with pytest.raises(snapshots.SnapshotError, match='内容与制作记录不符'):
        snapshots.restore(archive, restored, report['sha256'])
    assert not restored.exists()


def test_folder_view_metadata_does_not_break_snapshot(tmp_path):
    live, archive, restored = empty(tmp_path)
    (live / 'generated').mkdir()
    (live / 'generated' / '.DS_Store').write_bytes(b'ignored')
    report = snapshots.create(live, archive)
    assert report['files'] == 1
    (archive / '.DS_Store').touch()
    (archive / 'generated').mkdir()
    (archive / 'generated' / 'Thumbs.db').touch()
    assert snapshots.restore(archive, restored, report['sha256']) == report
    assert list(restored.iterdir()) == [restored / snapshots.DATABASE]


def test_broken_foreign_key_or_oversized_manifest_never_published(tmp_path, monkeypatch):
    live, archive, _ = empty(tmp_path)
    with closing(sqlite3.connect(live / snapshots.DATABASE)) as db:
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("INSERT INTO project_trash VALUES('orphan','test')")
        db.commit()
        with pytest.raises(snapshots.SnapshotError, match="引用检查"):
            snapshots.create(live, archive)
        db.execute("DELETE FROM project_trash")
        db.commit()
    monkeypatch.setattr(snapshots, 'MAX_MANIFEST_BYTES', 32)
    with pytest.raises(snapshots.SnapshotError, match="清单过大"):
        snapshots.create(live, archive)
    assert not archive.exists()


def test_changes_during_verification_detected(tmp_path, monkeypatch):
    live, archive, restored = empty(tmp_path)
    (live / "generated").mkdir()
    (live / "generated/data").write_bytes(b'123')
    digest = snapshots.create(live, archive)['sha256']
    original = snapshots._audit
    def simulate(folder, files):
        result = original(folder, files)
        (folder / 'generated/data').write_bytes(b'456')
        return result
    monkeypatch.setattr(snapshots, '_audit', simulate)
    with pytest.raises(snapshots.SnapshotError, match='校验期间'):
        snapshots.restore(archive, restored, digest)
    assert not restored.exists()


@pytest.mark.parametrize("paths", [
    ["generated/CON.txt"], ["generated/NUL .mp4"], ["generated/COM¹.png"],
    ["generated/invalid:stream"], ["generated/name."], ["generated/name "],
    ["generated/image\\track.mp3"], ["generated/甲/one", "generated/甲/ONE"],
    ["generated/A/1.png", "generated/a/2.png"], ["generated/image", "generated/IMAGE/item"],
    ["generated/é.png", "generated/e\u0301.png"], ["generated/" + "🌊" * 128],
])
def test_windows_snapshot_names_refuse_lossy_transfer(paths):
    with pytest.raises(ValueError):
        snapshots.preflight(paths)


def test_windows_validation_is_optional_and_preserves_existing_backup(tmp_path, monkeypatch):
    live, archive, _ = empty(tmp_path)
    assets = live/'generated'
    assets.mkdir()
    (assets/'中文文件 🌊.wav').write_bytes(b'fixture')
    report = snapshots.create(live, archive)
    digest = report['sha256']
    extra = snapshots.verify(archive, digest, windows=True)
    assert extra.pop('windowsMaxRelativeUtf16') == len('generated/中文文件 🌊.wav') + 1
    assert extra == report
    assert snapshots.verify(archive, digest) == report
    with pytest.raises(snapshots.SnapshotError, match='SHA-256'):
        snapshots.verify(archive, 'invalid', windows=True)
    def reject_conflict(_):
        raise ValueError("Windows 冲突")
    monkeypatch.setattr(snapshots, 'preflight', reject_conflict)
    with pytest.raises(snapshots.SnapshotError, match='Windows 冲突'):
        snapshots.verify(archive, digest, windows=True)
    assert snapshots.verify(archive, digest) == report
