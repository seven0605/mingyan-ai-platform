import httpx
import pytest
from fastapi import HTTPException

from server import creative_canvas as canvas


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
            base = studio.removesuffix("/canvas")
            assert client.get(base+"/__classic").headers["Location"] == classic
            record = client.get(base+"/plugins/index.json").json()[0]
            generation = record["clientFiles"]["generation"]
            path = f"/__plugin_dev__/director-desk/{generation}/demo/dist/client.js"
            assert client.get(base+path).status_code == 200
            assert client.get(base+"/api/projects").status_code == 404
            assert client.get(base+"/%2E%2E/classic/index.html").status_code == 404
    finally:
        host.close()
