from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from server.app import initialize_database
from server.sync_service import CrossDeviceSync, SyncConflictError


def add_project(database_path: Path, project_id: str, name: str) -> None:
    with closing(sqlite3.connect(database_path)) as connection:
        with connection:
            connection.execute(
                """
                INSERT INTO projects (
                    id, name, description, stage, created_at, updated_at
                ) VALUES (?, ?, '', 'text', ?, ?)
                """,
                (
                    project_id,
                    name,
                    "2026-11-06T00:00:00+00:00",
                    "2026-11-06T00:00:00+00:00",
                ),
            )


def project_names(database_path: Path) -> list[str]:
    with closing(sqlite3.connect(database_path)) as connection:
        return [
            row[0]
            for row in connection.execute("SELECT name FROM projects ORDER BY name")
        ]


def test_sync_round_trip_and_conflict_protection(tmp_path: Path) -> None:
    shared_folder = tmp_path / "shared"
    mac_data = tmp_path / "mac-data"
    windows_data = tmp_path / "windows-data"
    mac_database = mac_data / "mingyan.sqlite3"
    windows_database = windows_data / "mingyan.sqlite3"

    initialize_database(mac_database)
    add_project(mac_database, "project-mac", "凤掌九天")
    mac_asset = mac_data / "generated" / "project-mac" / "asset-1" / "image.png"
    mac_asset.parent.mkdir(parents=True)
    mac_asset.write_bytes(b"mock-image")

    mac_sync = CrossDeviceSync(mac_data, mac_database)
    mac_sync.configure(str(shared_folder), "MacBook", True)
    assert mac_sync.status()["state"] == "ready"

    windows_sync = CrossDeviceSync(windows_data, windows_database)
    windows_sync.configure(str(shared_folder), "Windows PC", True)
    assert project_names(windows_database) == ["凤掌九天"]
    assert (
        windows_data / "generated" / "project-mac" / "asset-1" / "image.png"
    ).read_bytes() == b"mock-image"

    add_project(windows_database, "project-windows", "第二台电脑新增")
    windows_sync.mark_dirty(delay_seconds=3600)
    windows_sync.push()

    add_project(mac_database, "project-stale", "旧电脑未合并修改")
    mac_sync.mark_dirty(delay_seconds=3600)
    with pytest.raises(SyncConflictError):
        mac_sync.push()
    assert mac_sync.status()["state"] == "conflict"

    mac_sync.pull(force=True)
    assert project_names(mac_database) == ["凤掌九天", "第二台电脑新增"]
    assert mac_sync.status()["state"] == "ready"
    mac_sync.flush()
    windows_sync.flush()



def test_project_sync_excludes_provider_configuration_and_preserves_receiver(tmp_path):
    shared = tmp_path / "shared"
    db_a, db_b = [tmp_path / name / "mingyan.sqlite3" for name in ("a", "b")]
    def configure(db_path, label):
        initialize_database(db_path)
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("INSERT INTO model_settings(kind, base_url, model, updated_at) VALUES('text', ?, 'm', 'now')",
                       (f"https://{label}.invalid/v1",))
            db.execute("INSERT INTO model_settings(kind, base_url, model, updated_at) VALUES('video-backend','',?,'now')",
                       (label,))
            db.execute("INSERT INTO comfyui_video_settings(id, base_url, workflow_name, workflow_json, updated_at) "
                       "VALUES(1, ?, 'test', ?, 'now')", (f"https://{label}.invalid", label*800))

    configure(db_a, "operator-a")
    add_project(db_a, "pid", "同步项目")
    sender = CrossDeviceSync(db_a.parent, db_a)
    sender.configure(str(shared), "a", True)
    snapshot, = shared.rglob("mingyan.sqlite3")
    assert b"operator-a" not in snapshot.read_bytes()
    with closing(sqlite3.connect(snapshot)) as db:
        for table in ("model_settings", "comfyui_video_settings"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert b"operator-a" in db_a.read_bytes()
    configure(db_b, "operator-b")
    with closing(sqlite3.connect(db_b)) as db, db:
        db.execute("UPDATE model_settings SET credential_bound=0 WHERE kind='text'")
    recipient = CrossDeviceSync(db_b.parent, db_b)
    recipient.configure(str(shared), "b", True)
    assert project_names(db_b) == ["同步项目"]
    # Legacy snapshots may still contain settings. They are ignored even on
    # forced pull and when there is no existing local database.
    configure(snapshot, "legacy-peer")
    recipient.pull(force=True)
    with closing(sqlite3.connect(db_b)) as db:
        assert db.execute("SELECT base_url,credential_bound FROM model_settings WHERE kind='text'").fetchone() == (
            "https://operator-b.invalid/v1", 0)
        assert db.execute("SELECT model FROM model_settings WHERE kind='video-backend'").fetchone() == ("operator-b",)
        assert db.execute("SELECT workflow_json FROM comfyui_video_settings").fetchone() == ("operator-b"*800,)
    db_c = tmp_path / "c" / "mingyan.sqlite3"
    third = CrossDeviceSync(db_c.parent, db_c)
    third.configure(str(shared), "c", True)
    assert project_names(db_c) == ["同步项目"]
    with closing(sqlite3.connect(db_c)) as db:
        assert not db.execute("SELECT * FROM model_settings").fetchall()
        assert not db.execute("SELECT * FROM comfyui_video_settings").fetchall()
    for sync in (sender, recipient, third):
        sync.flush()


def test_old_model_settings_schema_keeps_local_credentials(tmp_path):
    db_path = tmp_path / "mingyan.sqlite3"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE model_settings(kind TEXT PRIMARY KEY, base_url TEXT, model TEXT, updated_at TEXT)")
        db.execute("INSERT INTO model_settings VALUES('text','https://local.invalid','test','now')")
    initialize_database(db_path)
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT model,concurrency,credential_bound FROM model_settings").fetchone() == ("test", 3, 1)
