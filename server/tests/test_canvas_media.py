import json
from types import SimpleNamespace

import pytest
from server.tests.link_support import make_test_link
from fastapi import HTTPException

from server.canvas_media import CanvasMedia
from server.canvas_mcp import Bridge


@pytest.fixture
def sample(tmp_path):
    root = tmp_path / "generated" / "project"
    (root / "asset").mkdir(parents=True)
    (root / "videos").mkdir()
    for name in ("old", "current"):
        (root / "asset" / (name + ".png")).write_bytes(name.encode())
    (root / "videos" / "clip.mp4").write_bytes(b"video")
    items = [SimpleNamespace(id=str(i), episodeNumber=1 if i < 4 else 2,
                             groupIndex=i, durationSeconds=8, prompt="plan") for i in range(1, 5)]
    old = dict(assetId="asset", imageId="old", name="old")
    jobs = [dict(id="clip", plan_item_id="1+2", seconds=16, prompt="actual",
                 reference_assets=json.dumps([old]), title="clip")]

    def resolve(pid, aid, iid):
        return tmp_path / "generated" / pid / aid / (iid + ".png")

    media = CanvasMedia(tmp_path, lambda _: SimpleNamespace(items=items),
                        lambda _: [dict(old, name="current", imageId="current")],
                        lambda _: jobs, resolve, resolve)
    return media, root, jobs


def test_recorded_version_and_group_order(sample):
    media, root, jobs = sample
    info, files = media.manifest("project", 1)
    assert info == media.manifest("project", 1)[0]
    assert not info["missing"] and len(files) == 3
    assert str(root) not in json.dumps(info)
    recorded, planned = info["shots"]
    assert recorded["groups"] == [1, 2] and recorded["prompt"] == "actual"
    assert files[recorded["refs"][0]["key"]][0].name == "old.png"
    assert files[recorded["video"]][0].name == "clip.mp4"
    assert planned["groups"] == [3] and planned["video"] is None
    assert files[planned["refs"][0]["key"]][0].name == "current.png"
    assert len(media.manifest("project", 2)[1]) == 1
    with pytest.raises(HTTPException):
        media.manifest("project", 3)
    with pytest.raises(HTTPException):
        media.manifest("project", True)


@pytest.mark.parametrize("linked", [False, True])
def test_missing_version_cannot_be_replaced_or_escape(sample, linked):
    media, root, jobs = sample
    path = root / "asset" / "old.png"
    path.rename(root.parent / "other.png")
    if linked:
        make_test_link(path, root.parent / "other.png")
    info, files = media.manifest("project", 1)
    assert info["missing"] == ["old"] and not info["shots"][0]["refs"][0]["key"]
    assert len(files) == 2
    jobs[0]["reference_assets"] = json.dumps([dict(assetId="..", imageId="other")])
    assert not media.manifest("project", 1)[0]["shots"][0]["refs"][0]["key"]
    with pytest.raises(HTTPException):
        media.manifest("../project", 1)


def test_session_allowlist(sample, monkeypatch):
    media, root, jobs = sample
    bridge = Bridge(str, None, None, None, root / "socket")
    monkeypatch.setattr(bridge, "listen", lambda: None)
    bridge.media = media
    token = bridge.bind("project", "canvas", False)["token"]
    with pytest.raises(ValueError):
        bridge.invoke("canvas_import_media", dict(binding=bridge.session["binding"], episode=1))
    info = bridge.browser("media", token, {"episode": 1})
    video = info["shots"][0]["video"]
    stream, mime, size = bridge.media_file(token, video)
    with stream:
        assert mime == "video/mp4" and stream.read() == b"video"
    with pytest.raises(HTTPException):
        bridge.media_file(token, "other")
    (root / "videos" / "clip.mp4").write_bytes(b"changed")
    with pytest.raises(HTTPException) as exc:
        bridge.media_file(token, video)
    assert exc.value.status_code == 409
    new = bridge.bind("next", "other", True)["token"]
    for key in (token, new):
        with pytest.raises(HTTPException):
            bridge.media_file(key, video)
