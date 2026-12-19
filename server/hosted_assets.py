"""Provider-hosted reference files. Only HTTPS GET, no model credentials or redirects."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit
from uuid import UUID

import httpx
import imageio_ffmpeg
from server import project_media

_lock = threading.Lock()
_MAX = 32 * 1024 * 1024
_IMAGE = {".png", ".jpg", ".jpeg", ".webp"}


def enabled(root):
    path = Path(root) / "asset-library.json"
    return path.is_symlink() or path.exists()


def _origin(url):
    host = urlsplit(url)
    if host.scheme != "https" or not host.hostname or host.username is not None:
        raise ValueError()
    return "https://" + host.netloc


def policy(root, base):
    try:
        path = Path(root) / "asset-library.json"
        if path.is_symlink():
            raise ValueError()
        cfg = json.loads(path.read_text(encoding="utf-8"))
        if (_origin(base) != cfg["origin"] or _origin(cfg["workbench"]) != cfg["origin"]
                or not re.fullmatch(r"/[a-zA-Z0-9_-]+/", cfg["prefix"])):
            raise ValueError()
        return cfg
    except (OSError, KeyError, AttributeError, TypeError, ValueError):
        raise RuntimeError("素材库设置与视频服务不符，已停止，不会切换临时通道") from None


def _file(root, pid):
    if pid != "canvas" and str(UUID(pid)) != pid:
        raise ValueError()
    directory = Path(root) / "asset-links"
    path = directory / (pid + ".json")
    if directory.is_symlink() or path.is_symlink():
        raise ValueError()
    return path


def _links(root, pid):
    path = _file(root, pid)
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["project"] != pid or not isinstance(data["links"], dict):
        raise ValueError()
    return data["links"]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _check(url, cfg):
    if not isinstance(url, str) or not re.fullmatch(
        re.escape(cfg["origin"] + cfg["prefix"]) + r"[a-f0-9]{64}\.(?:jpg|jpeg|png|webp|mp3|wav)", url
    ):
        raise ValueError()
    return Path(url).stem


def fetch(client, url, size=None):
    for attempt in range(3):
        try:
            with client.stream("GET", url) as response:
                if response.status_code in (408, 429, 502, 503, 504):
                    response.raise_for_status()
                if response.status_code != 200:
                    raise ValueError()
                content = bytearray()
                for chunk in response.iter_bytes(65536):
                    content.extend(chunk)
                    if len(content) > (size or _MAX):
                        raise ValueError()
                if (size is not None and len(content) != size) or sha(content) != Path(url).stem:
                    raise ValueError()
                return bytes(content)
        except httpx.HTTPError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def fingerprints(files):
    return {path: project_media.checksum(path) for path in dict.fromkeys(files.values())}


def inventory(root, pid, files, *, digests=None):
    links = _links(root, pid)
    if digests is None:
        digests = fingerprints(files)
    indexed = {digests[p]: p for p in files.values()}
    return indexed, {k: p for k, p in indexed.items() if k not in links}


def resolve(root, pid, base_url, files, *, transport=None, originals=None):
    if not enabled(root):
        return None
    cfg = policy(root, base_url)
    try:
        links = _links(root, pid)
        todo = {}
        receipts = {}
        pending = {}
        digests = fingerprints(files)
        for key, path in files.items():
            source = digests[path]
            if source not in links:
                raise RuntimeError("素材库缺少当前参考图或样音，请先绑定缺项。本组未提交")
            entry = links[source]
            if isinstance(entry, dict) and 'imageJob' in entry:
                if not originals or entry.get('destination') != cfg['origin']:
                    raise RuntimeError('请回到项目重新准备参考图。未提交视频。')
                receipts[source] = entry['imageJob']
                pending[source] = path
                continue
            if isinstance(entry, dict):
                url, digest, size = entry["url"], entry["sha256"], entry["size"]
                if (path.suffix.lower() not in _IMAGE or Path(url).suffix not in _IMAGE
                        or type(size) is not int or not 0 < size <= _MAX):
                    raise ValueError()
            else:
                url, digest, size = entry, source, path.stat().st_size
            if _check(url, cfg) != digest:
                raise ValueError()
            todo[key] = (url, size)
        with httpx.Client(transport=transport, timeout=30, follow_redirects=False) as client:
            def check(pair):
                fetch(client, *pair)
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(check, set(todo.values())))
        urls = {key: task[0] for key, task in todo.items()}
        if receipts:
            found = originals(pending, receipts)
            if found.keys() != receipts.keys():
                # A failed receipt must not leave the user stuck at "ready".
                # Only expire our own cache, never a manually bound replacement.
                save_links(root,pid,{},expired={d:links[d] for d in receipts.keys()-found.keys()})
                raise RuntimeError('原图链接已失效，请回到项目重新准备素材。未提交视频。')
            urls.update({key:found[digests[path]][1] for key,path in files.items() if digests[path] in found})
        return urls
    except (OSError, KeyError, TypeError, ValueError, httpx.HTTPError):
        raise RuntimeError("素材库链接过期、内容不一致或无法读取，本组未提交，请更新素材链接") from None


def resolve_canvas(root, base, files, projects, *, transport=None, originals=None, board=None):
    """Match only bytes supplied by this node. Never copy project links to global storage."""
    cfg = policy(root, base)
    digests = fingerprints(files)
    wanted = set(digests.values())
    scopes = {}
    # A verified conversion belongs to the canvas where both versions
    # were compared. Never treat other project derivatives as a match.
    local_scopes = (board, "canvas") if board else ("canvas",)
    for pid in (*local_scopes, *projects):
        if not wanted:
            break
        try:
            links = _links(root, pid)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        for digest in wanted.intersection(links):
            entry = links[digest]
            if isinstance(entry, dict) and "imageJob" in entry:
                if pid in local_scopes or not originals or entry.get("destination") != cfg["origin"]:
                    continue
            else:
                # A derived image approved for one project is not evidence of
                # byte identity in a different context. Respect explicit canvas
                # bindings, but only auto-reuse exact project originals.
                try:
                    if isinstance(entry, dict):
                        if pid not in local_scopes:
                            continue
                        _check(entry["url"], cfg)
                    elif _check(entry, cfg) != digest:
                        continue
                except (ValueError, KeyError, TypeError):
                    continue
            scopes[digest] = pid
            wanted.remove(digest)
    if wanted:
        labels = [("样音 " + str(int(k[5:])+1) if k.startswith("voice") else "参考图 " + str(int(k)+1))
                  for k, path in files.items() if digests[path] in wanted]
        raise RuntimeError("素材库未匹配：" + "、".join(labels) +
                           "。请在节点中点「匹配已上传素材」，或使用已入库的原文件。未提交视频。")
    groups = {}
    for key, path in files.items():
        groups.setdefault(scopes[digests[path]], {})[key] = path
    urls = {}
    for pid, selected in groups.items():
        def verify(pending, receipts):
            return originals(pid, pending, receipts)
        # Same origin, digest, size and receipt verification as project video.
        resolved = resolve(root, pid, base, selected, transport=transport,
                           originals=verify if originals and pid not in local_scopes else None)
        if not resolved:
            raise RuntimeError("素材库已变化，请重新检查。未提交视频。")
        urls.update(resolved)
    return urls


def thumbnail(raw):
    # Compare only decoded stills. Never give ffmpeg a network address or a playlist.
    codec = ("png" if raw.startswith(b"\x89PNG\r\n\x1a\n") else
             "mjpeg" if raw.startswith(b"\xff\xd8\xff") else
             "webp" if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" else None)
    if not codec:
        raise ValueError()
    result = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-nostdin",
        "-protocol_whitelist", "pipe", "-f", "image2pipe", "-c:v", codec, "-threads", "1",
        "-i", "pipe:0", "-frames:v", "1", "-vf",
        "scale=96:96:force_original_aspect_ratio=decrease:flags=area,pad=96:96:(ow-iw)/2:(oh-ih)/2",
        "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], input=raw,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12)
    if result.returncode or len(result.stdout) != 96 * 96 * 3:
        raise ValueError()
    return result.stdout


def bind(root, pid, base, files, urls, *, transport=None, recheck=None, missing_only=False):
    cfg = policy(root, base)
    try:
        digests = fingerprints(files)
        indexed, _ = inventory(root, pid, files, digests=digests)
        if not 0 < len(urls) <= min(100, len(indexed)) or len(set(urls)) != len(urls):
            raise ValueError()
        for url in urls:
            _check(url, cfg)
        local = {}
        if any(Path(u).stem not in indexed and Path(u).suffix in _IMAGE for u in urls):
            local = {h: thumbnail(p.read_bytes()) for h, p in indexed.items() if p.suffix.lower() in _IMAGE}

        def match(url):
            raw = fetch(client, url)
            h = Path(url).stem
            if h in indexed:
                if (indexed[h].suffix.lower() in _IMAGE) != (Path(url).suffix in _IMAGE):
                    raise ValueError()
                return h, url
            if Path(url).suffix not in _IMAGE or not local:
                raise ValueError()
            target = thumbnail(raw)
            ranked = sorted((sum(abs(a-b) for a,b in zip(t,target))/len(t), k) for k,t in local.items())
            error, source = ranked[0]
            if error > 4 or (len(ranked) > 1 and ranked[1][0] < max(3, error * 3)):
                raise ValueError()
            return source, dict(url=url, sha256=h, size=len(raw))

        with httpx.Client(transport=transport, timeout=30, follow_redirects=False) as client:
            with ThreadPoolExecutor(max_workers=4) as pool:
                found = dict(pool.map(match, urls))
        if len(found) != len(urls):
            raise ValueError()
        # Remote validation can be slow. Commit only while the same files and
        # project selection still correspond to the just-validated URLs.
        if recheck:
            if recheck() != digests:
                raise ValueError()
        elif fingerprints(files) != digests:
            raise ValueError()
        save_links(root, pid, found, missing_only=missing_only)
        return len(found)
    except (OSError, KeyError, TypeError, ValueError, httpx.HTTPError, subprocess.SubprocessError):
        raise RuntimeError("素材链接不匹配、存在相似图片或读取失败。本次绑定未生效，请核对原文件和直链") from None


def save_links(root, pid, found, *, missing_only=False, expired=None):
    with _lock:
        path = _file(root, pid)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        links = _links(root, pid)
        for digest,entry in (expired or {}).items():
            if links.get(digest)==entry and "imageJob" in entry:
                links.pop(digest)
        if missing_only:
            if found.keys() & links.keys():
                raise RuntimeError("素材已更新，请刷新核对。")
        links.update(found)
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
            json.dump(dict(project=pid, links=links), tmp)
        os.replace(tmp.name, path)
