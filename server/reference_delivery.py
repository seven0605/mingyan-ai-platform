"""Short-lived, verified references. The caller owns the lifetime of the delivery."""
import contextlib
from concurrent.futures import ThreadPoolExecutor
import hashlib
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path

import httpx

from server.asset_tunnel import TemporaryAssetTunnel, CONTENT_TYPES

UPLOAD = "https://tmpfiles.org/api/v1/upload"
MIME = {**CONTENT_TYPES, ".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime"}
_locks = [threading.Lock() for _ in range(32)]
_cache = {}
_guard = threading.Lock()
_pause_until = 0.0


def validate_prompt(text, images, audios, videos=0):
    counts = {"图片": images, "图": images, "音频": audios, "样音": audios, "视频": videos}
    if "@[node:" in text:
        raise ValueError("提示词中有未连接的 @ 引用，请重新选择素材。")
    for tag, number in re.findall(r"[@＠]\s*(?:参考)?(图片|图|音频|样音|视频)\s*([0-9０-９]+)", text):
        if len(number)>5 or not 1 <= int(number) <= counts[tag]:
            raise ValueError(f"@{tag}{number[:6]} 没有对应的素材，请核对连线。")


class WrongContent(RuntimeError):
    pass


def verify(client, url, digest, size):
    with client.stream("GET", url) as response:
        response.raise_for_status()
        check = hashlib.sha256()
        remaining = size
        for chunk in response.iter_bytes(65536):
            remaining -= len(chunk)
            if remaining < 0:
                raise WrongContent()
            check.update(chunk)
        if remaining or check.hexdigest() != digest:
            raise WrongContent()


def upload(client, scope, digest, path):
    key = (scope, digest, path.suffix)
    with _locks[int(digest[:4],16) % len(_locks)]:
        now = time.monotonic()
        with _guard:
            for k in list(_cache):
                if _cache[k][0] <= now:
                    del _cache[k]
            cached = _cache.get(key)
        if cached:
            try:
                verify(client, cached[1], digest, path.stat().st_size)
                return cached[1]
            except httpx.HTTPError:
                with _guard:
                    _cache.pop(key, None)
        with path.open("rb") as file:
            filename = secrets.token_hex(16)+path.suffix
            result = client.post(UPLOAD, data={"expire":"3600"},
                files={"file": (filename, file, MIME[path.suffix])})
        result.raise_for_status()
        obj = result.json()
        if not isinstance(obj,dict) or obj.get("status")!="success":
            raise ValueError()
        link=obj["data"]["url"]
        match=re.fullmatch(r"https?://tmpfiles\.org/([a-zA-Z0-9_-]{1,40})/"+re.escape(filename),link)
        if not match:
            raise ValueError()
        tail=match[1]+"/"+filename
        page=client.get("https://tmpfiles.org/"+tail)
        page.raise_for_status()
        # Only accept the documented file page's Download anchor for this
        # exact host, uploaded object ID and random basename. No redirects.
        download=re.search(r'href="(https://tmpfiles\.org/dl/[a-zA-Z0-9_.~-]{1,256}/'+re.escape(tail)+r')"',page.text)
        if not download:
            raise ValueError()
        url=download[1]
        verify(client, url, digest, path.stat().st_size)
        with _guard:
            if len(_cache) >= 512:
                _cache.pop(next(iter(_cache)))
            _cache[key] = (now + 1200, url)
        return url


def temporary(client, scope, selected):
    global _pause_until
    if time.monotonic() < _pause_until:
        return None
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            def one(item):
                key, path = item
                return key, upload(client, scope, key, path)
            return dict(pool.map(one, selected.items()))
    except (httpx.HTTPError, KeyError, TypeError, IndexError, ValueError):
        _pause_until = time.monotonic() + 180
        return None


def direct(client, channel, selected):
    urls = channel.start(secrets.token_hex(16), selected)
    def one(item):
        key, path = item
        for pause in (0, 1, 2, 3, 5, 8):
            if pause:
                time.sleep(pause)
            try:
                verify(client, urls[key], key, path.stat().st_size)
                return
            except httpx.HTTPError:
                if pause == 8:
                    raise
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(one, selected.items()))
    return urls


@contextlib.contextmanager
def deliver(root, scope, files, *, transport=None, report=None):
    """Snapshot exact bytes. Deduplicate transfer only, never prompt slots."""
    with contextlib.ExitStack() as stack:
        try:
            folder = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="mingyan-refs-")))
            slots, selected = {}, {}
            for slot, path in files.items():
                ext = path.suffix.lower()
                if ext not in MIME or not 0 < path.stat().st_size <= 64*1024**2:
                    raise ValueError()
                content = path.read_bytes()
                digest = hashlib.sha256(content).hexdigest()
                slots[slot] = digest
                if digest not in selected:
                    dest = folder / (digest+ext)
                    dest.write_bytes(content)
                    selected[digest] = dest
            if report:
                report("正在传递并核验 "+str(len(selected))+" 份参考素材",0)
            # No user cookies, model credentials, file names or project identifiers.
            with httpx.Client(transport=transport,timeout=httpx.Timeout(45,connect=5),
                              follow_redirects=False) as client:
                links = temporary(client, (str(root),scope), selected)
                if links is None:
                    if report:
                        report("正在通过备用通道核验参考素材",0)
                    channel = TemporaryAssetTunnel(root)
                    stack.callback(channel.stop)
                    links = direct(client, channel, selected)
            if set(links)!=set(selected) or len(set(links.values()))!=len(selected):
                raise WrongContent()
            if any(hashlib.sha256(path.read_bytes()).hexdigest()!=slots[k] for k,path in files.items()):
                raise WrongContent()
            ordered = {slot: links[digest] for slot,digest in slots.items()}
        except WrongContent:
            raise RuntimeError("参考素材与原件不一致，已停止，未提交视频。") from None
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, httpx.HTTPError):
            raise RuntimeError("参考素材传输未完成，请稍后重试。未提交视频。") from None
        yield ordered
