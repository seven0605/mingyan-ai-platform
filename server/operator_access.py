"""Owner-only administration for the local platform. No default credential."""
import hashlib
import math
import re
import secrets
import time

from fastapi import HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

SESSION_SECONDS = 1800
NO_STORE = {"Cache-Control": "no-store"}


def restricted(path: str) -> bool:
    return (path.startswith(("/api/settings/", "/__canvas__/"))
            or bool(re.match(r"/api/projects/[^/]+/(asset-tunnel|hosted-assets)(/|$)", path)))


class OperatorAccess:
    def __init__(self, digest: str | None):
        self.digest = digest
        self.sessions: dict[str, float] = {}

    def issue(self):
        now = time.monotonic()
        self.sessions = {key: expiry for key, expiry in self.sessions.items() if expiry > now}
        key = secrets.token_urlsafe(32)
        self.sessions[key] = now + SESSION_SECONDS
        return key

    def remaining(self, key: str) -> int:
        seconds = math.ceil(self.sessions.get(key, 0) - time.monotonic())
        if seconds <= 0:
            self.sessions.pop(key, None)
            return 0
        return seconds


def mount(app, digest: str | None):
    access = app.state.operator = OperatorAccess(digest)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Default validation includes the original input. Do not echo credentials,
        # workflows, asset links or local folder names in an error response.
        path = request.scope["path"].rstrip("/")
        if not restricted(path) and not path.startswith("/api/operator/"):
            return await request_validation_exception_handler(request, exc)
        field = next((error["loc"][-1] for error in exc.errors() if error.get("loc")), None)
        message = {
            "baseUrl": "请填写有效服务地址，账号、密钥和查询参数不能写入接口根地址",
            "model": "请检查模型 ID，长度为 1 至 160 个字符",
            "apiKey": "密钥格式不正确，请重新填写",
            "concurrency": "请检查并发数是否在支持的整数范围内",
            "workflowJson": "请检查工作流的 JSON 格式和提示词、参考图占位符",
        }.get(field, "管理参数格式不正确，请检查后再试")
        return JSONResponse({"detail": message}, status_code=422, headers=NO_STORE)

    @app.get("/api/operator/session")
    async def session(request: Request):
        # A status read never renews the session.
        return {"seconds": request.state.remaining}

    @app.post("/api/operator/session")
    async def login(request: Request):
        # The local app stores a SHA-256 verifier only. Never consume a key
        # from a URL or persistent browser storage.
        key = request.headers.get("X-Mingyan-Key", "")
        if not (digest and re.fullmatch(r"[a-f0-9]{64}", key)
                and secrets.compare_digest(hashlib.sha256(key.encode()).hexdigest(), digest)):
            raise HTTPException(403, "管理密钥无效或此版本未启用管理")
        return JSONResponse({"token": access.issue(), "seconds": SESSION_SECONDS},
                            headers=NO_STORE)

    @app.delete("/api/operator/session")
    async def logout(request: Request):
        access.sessions.pop(request.headers.get("X-Mingyan-Operator", ""), None)
        return {"closed": True}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.scope["path"].rstrip("/")
        # The installed application is loopback-only. A foreign web page
        # must not be able to submit local jobs or change any settings.
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if request.url.hostname not in {"127.0.0.1", "localhost", "::1", "testserver"}:
            return JSONResponse({"detail":"仅允许本机访问"}, status_code=403, headers=NO_STORE)
        if origin and origin != f"{request.url.scheme}://{host}":
            return JSONResponse({"detail":"不允许跨站访问"}, status_code=403, headers=NO_STORE)
        private = restricted(path) or (path.startswith("/api/operator/") and not (
            path == "/api/operator/session" and request.method in {"POST", "DELETE"}
        ))
        if private:
            request.state.remaining = access.remaining(request.headers.get("X-Mingyan-Operator", ""))
            if not request.state.remaining:
                return JSONResponse({"detail":"此操作仅供平台管理员使用"}, status_code=403,
                                    headers={**NO_STORE, "X-Mingyan-Session": "expired"})
        response = await call_next(request)
        if private or path.startswith("/api/operator/") or path == "/operator":
            response.headers.update(NO_STORE)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' blob: data:; media-src 'self' blob: data:; "
                "frame-src http://127.0.0.1:*; frame-ancestors 'none'; "
                "object-src 'none'; base-uri 'none'; form-action 'none'")
        return response
