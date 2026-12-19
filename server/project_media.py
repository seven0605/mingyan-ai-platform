"""Project media under generated/<project>/<collection>, shared by review and playback."""
from functools import lru_cache
import hashlib
from pathlib import Path
import re
import stat


def _plain(info):
    return not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def safe_folder(folder: Path, *, creating=False) -> bool:
    project = folder.parent
    if (project.parent.name != "generated" or
            not all(re.fullmatch(r"[a-zA-Z0-9_-]+", part.name) for part in (project, folder))):
        return False
    for part in (project.parent, project, folder):
        try:
            info = part.lstat()
        except FileNotFoundError:
            return creating
        except OSError:
            return False
        if not stat.S_ISDIR(info.st_mode) or not _plain(info):
            return False
    return True


def size(path: Path | None, project: Path) -> int:
    if not path or path.parent.parent != project or not safe_folder(path.parent):
        return 0
    try:
        info = path.lstat()
    except OSError:
        return 0
    if not _plain(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return 0
    return info.st_size


def image_file(root, pid, asset, image, *, master=False):
    if any(not isinstance(k, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", k)
           for k in (pid, asset, image)):
        return None
    project = Path(root) / "generated" / pid
    stem = ("identity-" if master else "") + image
    for suffix in (".png", ".jpg", ".jpeg", ".webp"):
        path = project / asset / (stem + suffix)
        if size(path, project):
            return path
    return None


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _hash(path, stamp):
    with path.open("rb") as stream:
        result = hashlib.file_digest(stream, "sha256").hexdigest()
    if _stamp(path.lstat()) != stamp:
        raise ValueError("读取时素材发生变化")
    return result


# Cache only digests for repeated UI reads. Rehash for handoff and binding.
_cached_hash = lru_cache(maxsize=4096)(_hash)


def checksum(path: Path, *, cached=False) -> str:
    info = path.lstat()
    if not _plain(info) or not stat.S_ISREG(info.st_mode) or not info.st_size:
        raise ValueError("素材缺失或文件异常")
    return (_cached_hash if cached else _hash)(path, _stamp(info))


def matches(path: Path, *, expected=None, cached=False) -> bool:
    try:
        return checksum(path, cached=cached) == (path.stem if expected is None else expected)
    except (OSError, ValueError):
        return False
