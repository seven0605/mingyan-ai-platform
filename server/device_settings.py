"""Device-owned model settings. Only the system credential store holds API keys."""
from contextlib import closing
from pathlib import Path
import sqlite3

_TABLES = ("model_settings", "comfyui_video_settings")


def ensure_tables(db: sqlite3.Connection) -> None:
    db.execute("""
        CREATE TABLE IF NOT EXISTS model_settings (
            kind TEXT PRIMARY KEY,
            base_url TEXT NOT NULL,
            model TEXT NOT NULL,
            concurrency INTEGER NOT NULL DEFAULT 3,
            updated_at TEXT NOT NULL,
            credential_bound INTEGER NOT NULL DEFAULT 1
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS comfyui_video_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            base_url TEXT NOT NULL,
            workflow_name TEXT NOT NULL,
            workflow_json TEXT NOT NULL,
            allow_insecure_tls INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
    """)
    for table, name, default in (
        ("model_settings", "concurrency", 3),
        # Preserve the owner's existing local configuration during upgrade.
        ("model_settings", "credential_bound", 1),
        ("comfyui_video_settings", "allow_insecure_tls", 0),
    ):
        if name not in _columns(db, table):
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} INTEGER NOT NULL DEFAULT {default}")


def _columns(db: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in db.execute(f"PRAGMA table_info({table})")]


def prepare_transfer(staged: Path, *, local: Path | None = None) -> None:
    """Operate on an unpublished copy only. Never accept peer-supplied settings."""
    if local is not None and staged.resolve() == local.resolve():
        raise ValueError("同步临时文件不能与本机数据库相同")
    with closing(sqlite3.connect(staged)) as db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA secure_delete=ON")
        with db:
            db.execute("BEGIN IMMEDIATE")
            for table in _TABLES:
                db.execute(f"DROP TABLE IF EXISTS {table}")
            ensure_tables(db)
            if local and local.is_file():
                with closing(sqlite3.connect(local.resolve().as_uri()+"?mode=ro", uri=True)) as source:
                    source.execute("BEGIN")
                    for table in _TABLES:
                        names = _columns(source, table)
                        if not names:
                            continue
                        if not set(names).issubset(_columns(db, table)):
                            raise RuntimeError("本机模型配置版本较新，请更新明琰后再同步")
                        columns = ", ".join(names)
                        params = ", ".join("?" for _ in names)
                        rows = source.execute(f"SELECT {columns} FROM {table}")
                        db.executemany(f"INSERT INTO {table} ({columns}) VALUES ({params})", rows)
        # Rebuild pages before the copy can enter a synced folder. Removed
        # workflows and server addresses must not remain in free space.
        if local is None:
            db.execute("VACUUM")
