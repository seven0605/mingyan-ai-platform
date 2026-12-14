"""Self-contained editions on separate, stable loopback origins for IndexedDB and plugins."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile, BadZipFile

import httpx
from fastapi import HTTPException

PORTS = {"studio": 18631, "classic": 18632}
BUNDLE = Path(__file__).with_name("canvas") / "editor.zip"


class EditorHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def check_host(self):
        if self.headers.get("Host") == self.server.authority:
            return True
        self.send_error(403)
        return False

    def respond(self, body, mime, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "frame-ancestors http://127.0.0.1:* http://localhost:*")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        if not self.check_host():
            return
        name = unquote(urlsplit(self.path).path).lstrip("/")
        if ".." in name.split("/") or "\\" in name:
            return self.send_error(404)
        if name == "__classic" and self.server.edition == "studio":
            try:
                url = self.server.canvas.open("classic")["url"]
            except HTTPException:
                return self.send_error(503)
            self.send_response(302)
            self.send_header("Location", url)
            self.end_headers()
            return
        # Original plugin loader adds a fresh instance ID before the client path.
        if name.startswith("__plugin_dev__/"):
            parts = name.split("/", 4)
            if len(parts) != 5 or parts[1] != "director-desk":
                return self.send_error(404)
            name = f"plugins/{parts[1]}/{parts[2]}/{parts[4]}"
        elif not name or "text/html" in self.headers.get("Accept", "") and not Path(name).suffix:
            name = "index.html"
        try:
            body = self.server.archive.read(self.server.edition + "/" + name)
        except KeyError:
            return self.send_error(404)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if name.endswith((".js", ".mjs")):
            mime = "text/javascript"
        self.respond(body, mime)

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
        if self.server.edition == "studio" and self.path in {"/bridge/media","/bridge/blob","/bridge/mcp","/bridge/result","/bridge/poll","/bridge/disconnect"}:
            token = self.headers.get("X-Canvas-Session","")
            if not token or not self.server.canvas.mcp:
                return self.send_error(403)
            try:
                size = int(self.headers.get("Content-Length","0"))
                if not 0 < size <= 2_000_000:
                    return self.send_error(413)
                data = json.loads(self.rfile.read(size))
                if not isinstance(data,dict):
                    return self.send_error(400)
                if self.path == "/bridge/blob":
                    bridge = self.server.canvas.mcp
                    stream, mime, size = bridge.media_file(token, data.get("key"))
                    with stream:
                        self.send_response(200)
                        self.send_header("Content-Type", mime)
                        self.send_header("Content-Length", str(size))
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.end_headers()
                        while bridge.valid(token) and (chunk := stream.read(256*1024)):
                            self.wfile.write(chunk)
                    return
                result = self.server.canvas.mcp.browser(self.path[8:], token, data)
                if result is None:
                    return self.respond(b"", "application/json", 202)
                return self.respond(json.dumps(result, ensure_ascii=False).encode(), "application/json")
            except FileNotFoundError:
                return self.send_error(404)
            except (ValueError, RecursionError):
                return self.send_error(400)
            except HTTPException as exc:
                return self.send_error(exc.status_code)
        if self.path != "/__media-upload":
            return self.send_error(403)
        content_type = self.headers.get("Content-Type", "")
        if not content_type.startswith("multipart/form-data;") or "boundary=" not in content_type:
            return self.send_error(415)
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return self.send_error(400)
        if not 0 < size <= 128 * 1024 * 1024:
            return self.send_error(413)
        body = self.rfile.read(size)
        if len(body) != size:
            return self.send_error(400)
        try:
            # Only the explicit temporary-media action from the original editors.
            upstream = httpx.post("https://uguu.se/upload", content=body,
                                  headers={"Content-Type": content_type}, timeout=120)
        except httpx.HTTPError:
            return self.send_error(502)
        self.respond(upstream.content, "application/json", upstream.status_code)


class CanvasHost:
    def __init__(self):
        self.servers = {}
        self.models = None
        self.mcp = None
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
                    server = ThreadingHTTPServer(("127.0.0.1", port), EditorHandler)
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
        if self.mcp:
            self.mcp.close()
        with self.lock:
            for server in self.servers.values():
                server.shutdown()
                server.server_close()
                server.archive.close()
            self.servers.clear()
