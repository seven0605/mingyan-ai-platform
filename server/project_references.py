"""Reuse only receipts for completed, byte-identical project images."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import ipaddress
import re
import socket
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from server import hosted_assets, project_media


def public_image(url, token, *, lookup=socket.getaddrinfo):
    # Only the configured image service can supply this value, never the browser.
    if not isinstance(url, str) or not url.isascii() or len(url)>2048 or token in url:
        return False
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+/[a-zA-Z0-9_.~/-]+",url):
        return False
    host=urlsplit(url).hostname
    if not host or "." not in host or host.endswith("."):
        return False
    addresses=lookup(host,443,type=socket.SOCK_STREAM)
    return bool(addresses) and all(ipaddress.ip_address(a[4][0]).is_global for a in addresses)


def candidates(db, root, pid, missing, expected=None):
    paths={p:digest for digest,p in missing.items()}
    jobs={}
    for job in db.execute("""SELECT id,asset_id,model,provider_task_id,updated_at
            FROM asset_generation_jobs WHERE project_id=? AND status='completed'
            AND provider_task_id<>''""",(pid,)):
        path=project_media.image_file(root,pid,job["asset_id"],job["id"])
        if expected is not None:
            if path and job["id"] in expected.values():
                digest=project_media.checksum(path)
                if digest in missing and expected.get(digest)==job["id"]:
                    jobs[digest]=dict(job)
        elif path in paths:
            jobs[paths[path]]=dict(job)
    return jobs


def original(job, path, digest, credentials, transport):
    settings, key=credentials()
    if (settings.model!=job['model'] or not settings.baseUrl.startswith('https://')
            or (settings.updatedAt and settings.updatedAt>job['updated_at'])):
        raise ValueError("图像服务已调整")
    base=settings.baseUrl.rstrip('/')
    if not base.endswith('/v1'):
        base+='/v1'
    with httpx.Client(transport=transport, timeout=15, follow_redirects=False) as service:
        result=service.get(base+'/media/status',params={'task_id':job['provider_task_id']},
                           headers={'Authorization':'Bearer '+key})
        result.raise_for_status()
        body=result.json()
    if not isinstance(body,dict) or body.get('is_final') is not True or body.get('state')!='success':
        raise ValueError()
    url=body.get('result_url')
    if not public_image(url,key):
        raise ValueError()
    # No cookies, authorization or redirects on the public file download.
    size=path.stat().st_size
    if not 0<size<=32*1024*1024:
        raise ValueError()
    with httpx.Client(transport=transport, timeout=20, follow_redirects=False) as reader:
        with reader.stream("GET",url) as response:
            if response.status_code!=200:
                raise ValueError()
            verified=hashlib.sha256()
            for part in response.iter_bytes(65536):
                size-=len(part)
                if size<0:
                    raise ValueError()
                verified.update(part)
            if size or verified.hexdigest()!=digest:
                raise ValueError()
    return url


def reusable(connect,database,root,pid,missing,credentials,transport, *, expected=None):
    with connect(database) as db:
        jobs=candidates(db,root,pid,missing,expected)
    def check(pair):
        digest,job=pair
        try:
            if expected is not None and expected[digest]!=job['id']:
                return None
            return digest,(job['id'],original(job,missing[digest],digest,credentials,transport))
        except (OSError,ValueError,KeyError,TypeError,httpx.HTTPError,HTTPException):
            return None
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(x for x in pool.map(check,jobs.items()) if x is not None)
