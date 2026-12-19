"""Offline operator tool. Never replaces a profile or starts the application."""
import argparse
from collections import Counter
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
from time import monotonic

from server import media_library as library
from server.windows_paths import preflight

DATABASE = "mingyan.sqlite3"
MANIFEST = "snapshot.json"
MAX_MANIFEST_BYTES = 64 * 1024 * 1024
# Finder and Explorer can create these files when a backup is inspected.
DESKTOP_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}


class SnapshotError(RuntimeError):
    pass


def _stat(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise SnapshotError("目录或文件是链接，已中止")
    if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    if not stat.S_ISDIR(info.st_mode):
        raise SnapshotError("仅支持独立的普通文件")
    return None


def _folder(path):
    if _stat(path) is not None:
        raise SnapshotError("需要本机目录")
    return path.resolve(strict=True)


def _file(path):
    stamp = _stat(path)
    if not stamp:
        raise SnapshotError("需要普通文件")
    return stamp


def _inventory(root):
    """Only names from the actual local tree are used for file operations."""
    result = {}

    def scan(directory):
        for path in directory.iterdir():
            stamp = _stat(path)
            if stamp is None:
                scan(path)
            elif path.name not in DESKTOP_FILES:
                result[path.relative_to(root).as_posix()] = stamp

    folder = root / "generated"
    if os.path.lexists(folder):
        _folder(folder)
        scan(folder)
    return result


def _hash(path, destination=None):
    before = _file(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        if destination:
            destination.parent.mkdir(parents=True, exist_ok=True)
        with (destination.open("xb") if destination else nullcontext()) as target:
            while part := stream.read(1024 * 1024):
                digest.update(part)
                if destination:
                    target.write(part)
            if destination:
                target.flush()
                os.fsync(target.fileno())
    if before != _file(path):
        raise SnapshotError("复制期间本机文件发生变化，请关闭平台后重试")
    return {"bytes": before[2], "sha256": digest.hexdigest()}


@contextmanager
def _stage(source, destination):
    parent = destination.parent.resolve(strict=True)
    target = parent / destination.name
    if not destination.name or source == parent or source in parent.parents or os.path.lexists(target):
        raise SnapshotError("目标必须是来源之外、尚不存在的新目录")
    with tempfile.TemporaryDirectory(dir=parent, prefix=".mingyan-snapshot-") as tmp:
        folder = Path(tmp) / "profile"
        folder.mkdir(mode=0o700)
        yield folder
        if os.path.lexists(target):
            raise SnapshotError("目标目录已出现，拒绝覆盖")
        folder.rename(target)


def _read_db(path, *, snapshot=False):
    _file(path)
    db = sqlite3.connect(path.as_uri() + "?mode=ro" + ("&immutable=1" if snapshot else ""), uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    return db


def _idle(db):
    busy = db.execute("""
        SELECT 1 FROM asset_generation_jobs WHERE status IN ('running','queued')
        UNION ALL SELECT 1 FROM video_generation_jobs WHERE status IN ('running','queued')
        UNION ALL SELECT 1 FROM local_video_exports WHERE status IN ('running','queued')
        UNION ALL SELECT 1 FROM film_runs WHERE json_extract(payload,'$.status')='running'
        UNION ALL SELECT 1 FROM asset_automation_runs
            WHERE json_extract(payload,'$.status') IN ('preparing','generating')
        UNION ALL SELECT 1 FROM image_submission_guard
        UNION ALL SELECT 1 FROM api_video_requests WHERE pending=1
        LIMIT 1""").fetchone()
    if busy:
        raise SnapshotError("仍有活动任务或未确认回执，请先核对任务记录")


def _recorded_hashes(db, pid):
    review = db.execute("SELECT payload FROM director_reviews WHERE project_id=?", (pid,)).fetchone()
    expected = json.loads(review[0]).get("approvedImages", {}) if review else {}
    for eid, raw in db.execute("""SELECT id,payload FROM local_video_exports
            WHERE project_id=? AND status='completed' ORDER BY created_at,rowid""", (pid,)):
        data = json.loads(raw)
        expected["export-" + eid] = (data.get("result") or {}).get("sha256")
        for episode in data.get("episodes", []):
            expected[f"export-{eid}-{episode['fileId']}"] = episode.get("sha256")
        for clip in data.get("clips", []):
            if clip.get("id") and clip.get("sha256"):
                expected["clip-" + clip["id"]] = clip["sha256"]
    return expected


def _audit(root, files):
    """Inspect a standalone database copy, including projects in the recycle bin."""
    with closing(_read_db(root / DATABASE, snapshot=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
            raise SnapshotError("数据库完整性或引用检查失败")
        _idle(db)
        projects = [row[0] for row in db.execute("SELECT id FROM projects")]
        trash = db.execute("SELECT COUNT(*) FROM project_trash").fetchone()[0]
        found, missing, changed = Counter(), Counter(), Counter()
        for pid in projects:
            if not library.project_cover._uuid(pid):
                raise SnapshotError("项目标识异常，无法校验")
            folder = root / "generated" / pid

            def image(project, asset, key):
                for suffix in (".png", ".jpg", ".jpeg", ".webp"):
                    path = folder / asset / (key + suffix)
                    if path.is_file():
                        return path
                return None

            def master(project, asset, key):
                return image(project, asset, "identity-" + key)

            expected = _recorded_hashes(db, pid)
            entries = (library._images(db, pid, image, master, ""), library._audio(db, root, pid),
                       library._clips(db, root, pid, ""), library._exports(db, root, pid))
            for section in entries:
                for entry in section:
                    if not library._size(entry.path, folder):
                        missing[entry.kind] += 1
                        continue
                    name = entry.path.relative_to(root).as_posix()
                    checksum = entry.path.stem if entry.kind == "voice" else expected.get(entry.key)
                    if checksum and files[name]["sha256"] != checksum:
                        changed[entry.kind] += 1
                    else:
                        found[entry.kind] += 1
        return dict(projects=len(projects), trashed=trash, media=dict(found),
                    missing=dict(missing), changed=dict(changed))


def _extended_audit(root, files):
    result = _audit(root, files)
    seen = set()

    def check(kind, pid, folder, name):
        # Look up only a literal key in the already verified manifest, never
        # open a path obtained from a project record.
        relative = f"generated/{pid}/{folder}/{name}"
        if relative in seen:
            return
        seen.add(relative)
        record = files.get(relative)
        if not record or not record["bytes"]:
            section = "missing"
        elif record["sha256"] != name.split(".")[0]:
            section = "changed"
        else:
            section = "media"
        result[section][kind] = result[section].get(kind, 0) + 1

    with closing(_read_db(root / DATABASE, snapshot=True)) as db:
        for pid, raw in db.execute("SELECT project_id,payload FROM prepared_films"):
            for item in json.loads(raw)["media"].values():
                check("prepared", pid, "prepared", item["key"])
        for pid, raw in db.execute("SELECT project_id,payload FROM director_reviews"):
            review = json.loads(raw)
            active = {v.get("key") for v in review.get("takes", {}).values()}
            for take in review.get("previousTakes", {}).values():
                key = take.get("key")
                if key and key not in active:
                    check("previousVoice", pid, "director", key + ".mp3")
    return result


def _copy_database(source, destination):
    start = monotonic()

    def check_timeout(status, left, total):
        if monotonic() - start > 120:
            raise SnapshotError("数据库快照超时，确认平台已关闭后重试")
    with closing(sqlite3.connect(destination)) as copy:
        source.backup(copy, pages=256, progress=check_timeout)
        copy.execute("PRAGMA journal_mode=DELETE")


def _files(root):
    return {DATABASE: _file(root / DATABASE), **_inventory(root)}


def _check(root, manifest):
    actual = _files(root)
    if set(actual) != set(manifest["files"]):
        raise SnapshotError("备份文件数量或名称发生变化")
    for name in actual:
        if _hash(root / name) != manifest["files"][name]:
            raise SnapshotError("备份内容校验失败，原库未改动")
    inspect = _extended_audit if manifest["format"] == "mingyan-local-2" else _audit
    if inspect(root, manifest["files"]) != manifest["audit"]:
        raise SnapshotError("项目或素材索引不一致")
    if _files(root) != actual:
        raise SnapshotError("校验期间备份文件发生变化")


def _summary(manifest, digest):
    return dict(**manifest["audit"], files=len(manifest["files"]),
                bytes=sum(x["bytes"] for x in manifest["files"].values()), sha256=digest)


def create(source: Path, destination: Path):
    source = _folder(source)
    path = source / DATABASE
    original = _file(path)
    for suffix in ("-wal", "-shm", "-journal"):
        if os.path.lexists(source / (DATABASE + suffix)):
            _file(source / (DATABASE + suffix))
    with _stage(source, destination) as stage, closing(_read_db(path)) as db:
        version = db.execute("PRAGMA data_version").fetchone()[0]
        _idle(db)
        inventory = _inventory(source)
        _copy_database(db, stage / DATABASE)
        files = {DATABASE: _hash(stage / DATABASE)}
        for name in inventory:
            files[name] = _hash(source / name, stage / name)
        if (original != _file(path) or inventory != _inventory(source)
                or db.execute("PRAGMA data_version").fetchone()[0] != version):
            raise SnapshotError("备份期间项目发生变化，请关闭平台后重试")
        manifest = dict(format="mingyan-local-2", utc=datetime.now(timezone.utc).isoformat(),
                        audit=_extended_audit(stage, files), files=files)
        _check(stage, manifest)
        raw = json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode()
        if len(raw) > MAX_MANIFEST_BYTES:
            raise SnapshotError("清单过大")
        with (stage / MANIFEST).open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        digest = hashlib.sha256(raw).hexdigest()
        if _hash(stage / MANIFEST)["sha256"] != digest:
            raise SnapshotError("清单写入后校验失败")
        return _summary(manifest, digest)


def _load(source, expected):
    path = source / MANIFEST
    if _file(path)[2] > MAX_MANIFEST_BYTES:
        raise SnapshotError("清单过大")
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if not expected or expected != digest:
        raise SnapshotError("清单与备份时记录的 SHA-256 不符")
    manifest = json.loads(data)
    if manifest["format"] not in ("mingyan-local-1", "mingyan-local-2"):
        raise SnapshotError("不支持该快照格式")
    for path in source.iterdir():
        if path.name in DESKTOP_FILES:
            _file(path)
        elif path.name not in {DATABASE, MANIFEST, "generated"}:
            raise SnapshotError("快照内有额外文件，拒绝使用")
    _check(source, manifest)
    if manifest["format"] == "mingyan-local-1":
        # Keep legacy archives and their recorded digest untouched. Apply the
        # same additional checks in memory before allowing restoration.
        manifest.update(format="mingyan-local-2", audit=_extended_audit(source, manifest["files"]))
    return manifest


def verify(source: Path, expected: str, *, windows=False):
    manifest = _load(_folder(source), expected)
    report = _summary(manifest, expected)
    if windows:
        try:
            longest = preflight([MANIFEST, *manifest["files"]])
        except ValueError as exc:
            raise SnapshotError(str(exc)) from exc
        report["windowsMaxRelativeUtf16"] = longest
    return report


def restore(source: Path, destination: Path, expected: str, *, allow_incomplete=False):
    source = _folder(source)
    manifest = _load(source, expected)
    if (manifest["audit"]["missing"] or manifest["audit"]["changed"]) and not allow_incomplete:
        raise SnapshotError("备份时已有缺失素材或内容与制作记录不符，请先核对")
    with _stage(source, destination) as stage:
        for name in _files(source):
            _hash(source / name, stage / name)
        _check(stage, manifest)
    return _summary(manifest, expected)


def main():
    parser = argparse.ArgumentParser(description="明琰本机项目快照，先关闭平台，仅写入新目录")
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("create", "verify", "restore"):
        cmd = commands.add_parser(action)
        cmd.add_argument("source", type=Path)
        if action != "verify":
            cmd.add_argument("destination", type=Path)
        if action != "create":
            cmd.add_argument("--sha256", required=True)
        if action == "verify":
            cmd.add_argument("--windows", action="store_true", help="额外检查迁往 Windows 时的文件名和路径冲突")
        if action == "restore":
            cmd.add_argument("--allow-incomplete", action="store_true", help="允许恢复备份前已有缺失或变化的素材")
    args = parser.parse_args()
    try:
        if args.action == "create":
            result = create(args.source, args.destination)
        elif args.action == "verify":
            result = verify(args.source, args.sha256, windows=args.windows)
        else:
            result = restore(args.source, args.destination, args.sha256, allow_incomplete=args.allow_incomplete)
    except SnapshotError as error:
        parser.exit(1, str(error) + "\n")
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.exit(1, "本机快照失败，请核对文件、数据格式和可用空间（" + type(error).__name__ + "）\n")
    print(json.dumps(result, ensure_ascii=False))
    if result["missing"] or result["changed"]:
        print("注意：原库已有缺失素材或内容变化，快照仅保留备份时的内容。")


if __name__ == "__main__":
    main()
