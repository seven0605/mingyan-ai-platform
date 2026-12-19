import socket

import httpx
import pytest
from fastapi import HTTPException

from server import creative_canvas as canvas


def test_canvas_startup_without_reverse_dns(monkeypatch):
    monkeypatch.setattr(socket, "getfqdn", lambda *_: pytest.fail("Unexpected reverse DNS lookup"))
    with canvas.LoopbackHTTPServer(("127.0.0.1", 0), canvas.EditorHandler) as server:
        assert server.server_name == "127.0.0.1"
        assert server.server_port == server.socket.getsockname()[1] > 0


def test_local_canvas_editions(monkeypatch):
    # Use ephemeral ports in tests so an installed app never shares test state.
    monkeypatch.setattr(canvas, "PORTS", {"studio": 0, "classic": 0})
    host = canvas.CanvasHost()
    try:
        with pytest.raises(HTTPException):
            host.open("../")
        with httpx.Client(trust_env=False) as client:
            studio = host.open("studio")["url"]
            classic = host.open("classic")["url"]
            assert studio != classic and host.open("studio")["url"] == studio
            for url in (studio, classic):
                assert "无限画布" in client.get(url, headers={"Accept":"text/html"}).text
                assert client.get(url, headers={"Host":"other.invalid"}).status_code == 403
                assert client.post(url.replace("/canvas","/__media-upload")).status_code == 403
                origin = url.removesuffix("/canvas")
                response = client.get(url,headers={"Accept":"text/html"})
                tag = response.headers["etag"]
                cached = client.get(url, headers={"Accept":"text/html","If-None-Match":tag})
                assert cached.status_code == 304 and not cached.content and cached.headers["etag"] == tag
                assert cached.headers["content-security-policy"] == response.headers["content-security-policy"]
                head = client.head(url, headers={"Accept":"text/html"})
                assert head.status_code == 200 and int(head.headers["content-length"]) == len(response.content)
                assert client.get(url, headers={"Accept":"text/html","If-None-Match":'W/"obsolete"'}).status_code == 200
                policy = response.headers["content-security-policy"]
                assert "connect-src 'self' blob: data:;" in policy
                for path in ("/__media-upload","/bridge/mcp","/bridge/poll"):
                    assert client.post(origin+path,headers={"Origin":origin}).status_code==403
            base = studio.removesuffix("/canvas")
            assert client.get(base+"/__classic").status_code == 404
            record = client.get(base+"/plugins/index.json").json()[0]
            generation = record["clientFiles"]["generation"]
            path = f"/__plugin_dev__/director-desk/{generation}/demo/dist/client.js"
            assert client.get(base+path).status_code == 200
            assert client.get(base+"/api/projects").status_code == 404
            assert client.get(base+"/%2E%2E/classic/index.html").status_code == 404
    finally:
        host.close()


def test_local_readonly_mcp_session(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    monkeypatch.setattr(canvas,"PORTS",{"studio":0,"classic":0})
    host=canvas.CanvasHost()
    monkeypatch.setattr(host.mcp,"listen",lambda:None)
    def post(action,data,token="",edition="studio",origin=None):
        base=host.open(edition)["url"].removesuffix("/canvas")
        return httpx.post(base+"/bridge/"+action,json=data,trust_env=False,headers={
            "Origin":origin or base,"X-Mingyan-Canvas":"1","X-Canvas-Session":token})
    try:
        payload=dict(canvasId="G01")
        assert post("connect",payload,edition="classic").status_code==403
        assert post("connect",payload,origin="https://invalid.example").status_code==403
        assert post("connect",dict(payload,edit=True)).status_code==400
        token=post("connect",payload).json()["token"]
        assert post("mcp",{},token).status_code==403
        assert post("poll",{},"wrong").status_code==403
        with ThreadPoolExecutor(1) as executor:
            result=executor.submit(host.mcp.invoke,"canvas_get_state",{})
            job=post("poll",{},token).json()
            assert job["canvasId"]=="G01"
            post("result",dict(id=job["id"],result={"nodeCount":16}),token)
            state=result.result(timeout=2)
            assert state["canvas"]["nodeCount"]==16
        with pytest.raises(ValueError,match="只允许读取"):
            host.mcp.invoke("canvas_edit_text",dict(binding=state["binding"]))
        assert post("disconnect",{},token).status_code==200
        assert post("poll",{},token).status_code==403
    finally:
        host.close()


def test_local_edit_mcp_binding(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    monkeypatch.setattr(canvas,"PORTS",{"studio":0,"classic":0})
    host=canvas.CanvasHost()
    monkeypatch.setattr(host.mcp,"listen",lambda:None)
    try:
        origin=host.open("studio")["url"].removesuffix("/canvas")
        def send(action,data,token=""):
            return httpx.post(origin+"/bridge/"+action,json=data,trust_env=False,headers={
                "Origin":origin,"X-Mingyan-Canvas":"1","X-Canvas-Session":token})
        assert send("connect",dict(canvasId="A",access="admin")).status_code==400
        token=send("connect",dict(canvasId="A",access="edit")).json()["token"]
        binding=host.mcp.session["binding"]
        with ThreadPoolExecutor(1) as pool:
            for name,data in [("canvas_create_text_nodes",dict(items=[{"text":"镜头"}])),
                              ("canvas_edit_text",dict(id="A1",text="对白")),
                              ("canvas_move_nodes",dict(items=[dict(id="A1",x=10,y=20)]))]:
                response=pool.submit(host.mcp.invoke,name,dict(data,binding=binding))
                job=send("poll",{},token).json()
                assert job["name"]==name and job["input"]==data and job["canvasId"]=="A"
                send("result",dict(id=job["id"],result={"ok":True}),token)
                assert response.result(timeout=2)["canvas"]["ok"]
        with pytest.raises(ValueError,match="没有绑定"):
            host.mcp.invoke("canvas_import_media",dict(binding=binding,episode=1))
        send("connect",dict(canvasId="B"))
        assert send("poll",{},token).status_code==403
        with pytest.raises(ValueError,match="画布已变化"):
            host.mcp.invoke("canvas_edit_text",dict(binding=binding,id="A1",text="旧连接"))
    finally:
        host.close()
