"""Self-contained editions on separate, stable loopback origins for IndexedDB and plugins."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
from socketserver import TCPServer
from threading import Lock, Thread
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile, BadZipFile

from fastapi import HTTPException
from server.canvas_mcp import Bridge

PORTS = {"studio": 18631, "classic": 18632}
BUNDLE = Path(__file__).with_name("canvas") / "editor.zip"


class LoopbackHTTPServer(ThreadingHTTPServer):
    def server_bind(self):
        # The canvas only uses a numeric loopback origin. HTTPServer's reverse
        # DNS lookup can otherwise block startup on machines with slow DNS.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class EditorHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def check_host(self):
        if self.headers.get("Host") == self.server.authority:
            return True
        self.send_error(403)
        return False

    def respond(self, body, mime, status=200, *, etag=None, size=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        if status != 304:
            self.send_header("Content-Length", str(len(body) if size is None else size))
        if etag:
            self.send_header("ETag", etag)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", (
            "default-src 'self'; connect-src 'self' blob: data:; "
            "script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' blob:; "
            "img-src 'self' blob: data:; media-src 'self' blob: data:; "
            "style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
            "worker-src 'self' blob:; frame-src 'self' blob:; "
            "object-src 'none'; form-action 'none'; base-uri 'none'; "
            "frame-ancestors http://127.0.0.1:* http://localhost:*"
        ))
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command != "HEAD" and body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                # Rapid navigation can cancel an in-flight static asset.
                pass

    def do_GET(self):
        if not self.check_host():
            return
        name = unquote(urlsplit(self.path).path).lstrip("/")
        if ".." in name.split("/") or "\\" in name:
            return self.send_error(404)
        if name == "__classic":
            return self.send_error(404)
        # Original plugin loader adds a fresh instance ID before the client path.
        if name.startswith("__plugin_dev__/"):
            parts = name.split("/", 4)
            if len(parts) != 5 or parts[1] != "director-desk":
                return self.send_error(404)
            name = f"plugins/{parts[1]}/{parts[2]}/{parts[4]}"
        elif not name or "text/html" in self.headers.get("Accept", "") and not Path(name).suffix:
            name = "index.html"
        try:
            entry = self.server.archive.getinfo(self.server.edition + "/" + name)
        except KeyError:
            return self.send_error(404)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if name.endswith((".js", ".mjs")):
            mime = "text/javascript"
        # Revalidate without inflating the ZIP member. Keep both origins stable
        # so local IndexedDB content stays available across app upgrades.
        etag = f'W/"{self.server.edition}-{entry.CRC:x}-{entry.file_size:x}"'
        validators = {tag.strip() for tag in self.headers.get("If-None-Match", "").split(",")}
        if etag in validators or "*" in validators:
            return self.respond(b"", mime, 304, etag=etag)
        body = b"" if self.command == "HEAD" else self.server.archive.read(entry)
        self.respond(body, mime, etag=etag, size=entry.file_size)

    do_HEAD = do_GET

    def do_POST(self):
        try:
            self.post()
        except (BrokenPipeError,ConnectionResetError):
            # Closing the canvas aborts its pending long poll.
            return

    def post(self):
        if not self.check_host():
            return
        if self.headers.get("Origin") != "http://" + self.server.authority:
            return self.send_error(403)
        if self.path.startswith("/bridge/models/"):
            if not self.server.canvas.models:
                return self.send_error(403)
            return self.server.canvas.models.handle(self,self.path[len("/bridge/models/"):])
        # Local canvas only. Never mount the project RPC, upload proxy or model
        # controls here. No socket is opened until an explicit connection.
        if self.server.edition=="studio" and self.path in (
                "/bridge/connect","/bridge/disconnect","/bridge/poll","/bridge/result"):
            if self.headers.get("X-Mingyan-Canvas")!="1" or self.headers.get("Content-Type")!="application/json":
                return self.send_error(403)
            action=self.path.split("/")[-1]
            bridge=self.server.canvas.mcp
            try:
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<=(2**20 if action=="result" else 512):
                    return self.send_error(413)
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict):raise ValueError()
                if action=="connect":
                    cid=data.get("canvasId")
                    if (set(data)-{"canvasId","access"} or data.get("access","read") not in ("read","edit")
                            or not isinstance(cid,str) or not 0<len(cid)<=160):
                        raise ValueError()
                    result=bridge.bind(cid,cid,data.get("access")=="edit")
                else:
                    result=bridge.browser(action,self.headers.get("X-Canvas-Session"),data)
                return self.respond(json.dumps(result).encode(),"application/json")
            except (RecursionError,ValueError):
                return self.send_error(400)
            except HTTPException as exc:
                return self.respond(json.dumps(dict(detail=exc.detail)).encode(),"application/json",exc.status_code)
        self.send_error(403)


class CanvasHost:
    def __init__(self):
        self.servers = {}
        self.models = None
        self.mcp = Bridge(str,None,None,None)
        self.lock = Lock()

    def open(self, edition):
        if edition not in PORTS:
            raise HTTPException(404, "没有这个画布版本")
        with self.lock:
            if edition not in self.servers:
                try:
                    archive = ZipFile(BUNDLE)
                    archive.getinfo(edition + "/index.html")
                except (OSError, BadZipFile, KeyError) as exc:
                    raise HTTPException(503, "画布资源不完整，请检查安装包") from exc
                port = PORTS[edition]
                try:
                    server = LoopbackHTTPServer(("127.0.0.1", port), EditorHandler)
                except OSError as exc:
                    archive.close()
                    raise HTTPException(503, f"画布端口 {port} 不可用，请关闭重复的明琰实例后重试") from exc
                server.canvas = self
                server.archive = archive
                server.edition = edition
                server.authority = f"127.0.0.1:{server.server_port}"
                Thread(target=server.serve_forever, daemon=True).start()
                self.servers[edition] = server
            return {"url": "http://" + self.servers[edition].authority + "/canvas"}

    def close(self):
        with self.lock:
            for server in self.servers.values():
                server.shutdown()
                server.server_close()
                server.archive.close()
            self.servers.clear()
            self.mcp.close()
