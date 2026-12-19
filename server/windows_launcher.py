"""Windows desktop entry point shared by the source and packaged builds."""
from __future__ import annotations

from http.client import HTTPConnection, HTTPException
import json
import multiprocessing
import os
from pathlib import Path
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
import webbrowser

import httpx
import uvicorn

from server import creative_canvas
from server.app import create_app

HOST = "127.0.0.1"


def bundle_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    configured = os.environ.get("MINGYAN_DATA_DIR", "").strip()
    return Path(configured) if configured else Path.home() / ".mingyan-ai"


def server_port() -> int:
    value = int(os.environ.get("MINGYAN_PORT", "8000"))
    if not 1 <= value <= 65535:
        raise ValueError("本机端口须在 1 到 65535 之间")
    return value


class OfflineCredentials:
    """Never access a developer's system credential store during the EXE smoke test."""
    blocked_requests = 0

    def reject(self, request):
        self.blocked_requests += 1
        raise RuntimeError("离线验收禁止模型请求")

    def get(self, name):
        return None

    def set(self, name, value):
        raise RuntimeError("离线验收禁止写入系统凭据")


def verification_store(root: Path):
    run_id = os.environ.get("MINGYAN_VERIFY_ID")
    if run_id is None:
        return None
    if not re.fullmatch("[a-f0-9]{32}", run_id):
        raise ValueError("验收编号无效")
    expected = Path(tempfile.gettempdir()).resolve() / ("Mingyan-Windows-QA-" + run_id) / "明琰-QA-Data"
    if root.resolve() != expected or os.environ.get("MINGYAN_NO_BROWSER") != "1":
        raise ValueError("离线验收要求独立临时数据目录并关闭自动启动浏览器")
    return OfflineCredentials()


def health_ready(port: int, instance: str, timeout: float = 0.5) -> bool:
    # Direct loopback only. Never follow a redirect or trust a generic HTTP 200.
    if not re.fullmatch("[a-f0-9]{32}", instance):
        return False
    conn = HTTPConnection(HOST, port, timeout=timeout)
    try:
        conn.request("GET", "/api/health")
        with conn.getresponse() as response:
            if response.status != 200 or response.getheader("X-Mingyan-Instance") != instance:
                return False
            value = json.loads(response.read(4097))
            return isinstance(value, dict) and value.get("status") == "ok" and bool(value.get("version"))
    except (HTTPException, OSError, ValueError):
        return False
    finally:
        conn.close()


def open_browser_when_ready(port: int, instance: str, app_url: str) -> None:
    for _ in range(120):
        if health_ready(port, instance):
            webbrowser.open(app_url)
            return
        time.sleep(0.25)


def run(root: Path, port: int, static_dir: Path) -> int:
    credentials = verification_store(root)
    marker = root / f".desktop-{port}.id"
    app_url = f"http://{HOST}:{port}/"
    auto_open = os.environ.get("MINGYAN_NO_BROWSER") != "1"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        elif os.name == "posix":
            # Match uvicorn on POSIX when an old connection remains in TIME_WAIT.
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            # Claim the port before invoking migrations or resuming any local jobs.
            listener.bind((HOST, port))
        except OSError:
            try:
                instance = marker.read_text("ascii") if not marker.is_symlink() and marker.stat().st_size == 32 else ""
            except (OSError, UnicodeError):
                instance = ""
            if credentials is None and health_ready(port, instance):
                if auto_open:
                    webbrowser.open(app_url)
                return 0
            print(f"端口 {port} 已被占用或不可用。请确认当前数据目录与已启动版本。", file=sys.stderr)
            return 1

        if not (static_dir / "index.html").is_file():
            raise RuntimeError("缺少网页资源，请重新安装明琰AI平台")
        if credentials is not None:
            # Only the standalone QA process changes the canvas port mapping.
            creative_canvas.PORTS = {key: 0 for key in creative_canvas.PORTS}
        application = create_app(data_dir=root, static_dir=static_dir, credential_store=credentials,
                                 model_transport=httpx.MockTransport(credentials.reject) if credentials else None)
        instance = secrets.token_hex(16)

        @application.middleware("http")
        async def identify_desktop(request, call_next):
            response = await call_next(request)
            if request.url.path == "/api/health":
                response.headers["Cache-Control"] = "no-store"
                response.headers["X-Mingyan-Instance"] = instance
                response.headers["X-Mingyan-Pid"] = str(os.getpid())
                if credentials is not None:
                    response.headers["X-Mingyan-Verify"] = os.environ["MINGYAN_VERIFY_ID"]
                    response.headers["X-Mingyan-Blocked"] = str(credentials.blocked_requests)
            return response

        root.mkdir(parents=True, exist_ok=True)
        # Replace a stale marker after a forced stop without writing through links.
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as temp:
            temp.write(instance.encode("ascii"))
        Path(temp.name).replace(marker)
        try:
            if auto_open:
                threading.Thread(target=open_browser_when_ready, args=(port, instance, app_url), daemon=True).start()
            print(f"明琰AI平台运行中：{app_url}")
            print("关闭此窗口即可停止本地服务。")
            config = uvicorn.Config(application, host=HOST, port=port, loop="asyncio", http="h11",
                                    access_log=False, proxy_headers=False)
            uvicorn.Server(config).run(sockets=[listener])
        finally:
            if marker.is_file() and marker.read_bytes() == instance.encode("ascii"):
                marker.unlink(missing_ok=True)
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    return run(data_dir(), server_port(), bundle_root() / "dist")


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
