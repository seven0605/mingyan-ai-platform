import io
import json
import zipfile
import wave
from fastapi.testclient import TestClient
from server.tests.test_film_h8 import app,video,Service,synthetic_media
from server.tests.test_asset_automation import PNG


def bundle(media,hold=False,bad=False):
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as z:
        for i in range(2):
            sound=io.BytesIO()
            with wave.open(sound,'wb') as w:
                w.setparams((1,2,16000,0,'NONE',''))
                w.writeframes(bytes([i,0])*16000)
            z.writestr(str(i)+'.wav',sound.getvalue())
        z.writestr('cover.png',PNG)
        z.writestr('keep.mp4',(media/'red.mp4').read_bytes())
        z.writestr('film.json',json.dumps(dict(ratio='16:9',
            voices=[dict(name='A',file='0.wav',image='cover.png'),dict(name='B',file='1.wav')],
            clips=[dict(title='保留原片',video='keep.mp4',seconds=1,prompt='原文',images=[]),
                   dict(title='对话',seconds=6,prompt='@图片2' if bad else '@图片1 保留这句',images=['cover.png'],speakers=['B','A'],prior=['a'*64] if hold else []),
                   dict(title='环境音',seconds=5,prompt='风声',images=['cover.png'])])))
    return data.getvalue()


def test_ready(tmp_path,synthetic_media):
    import httpx
    class OldOrder(Service):
        def respond(self,req):
            if req.url.path.endswith('/original'):
                assert req.method=='GET'
                return httpx.Response(200,json=dict(status='failed'))
            return super().respond(req)
    svc=OldOrder(synthetic_media)
    with TestClient(app(tmp_path,svc)) as c:
        video(c)
        def create():
            pid=c.post('/api/projects',json={'name':'自备'}).json()['id']
            return '/api/projects/'+pid+'/film/prepared'
        route=create()
        def load(**kw):
            return c.post(route+'/import',content=bundle(synthetic_media,**kw),headers={'Content-Type':'application/zip'})
        assert load(bad=True).status_code==409
        r=load(hold=True);assert r.is_success,r.text
        p=r.json();assert p['count']==1
        def start(v):
            return c.post(route+'/start',json=dict(revision=v['revision'],expectedFen=v['expectedFen'],acceptCharges=True))
        assert start(p).status_code==409
        assert c.get(create()+'/media/'+p['media']['0.wav']['key']).status_code==409
        import sqlite3,httpx
        assert c.post(route+'/check',json=dict(revision=p['revision'],index=1)).status_code==409
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            db.execute("INSERT INTO canvas_model_jobs(id,edition,kind,estimate_fen,state,receipt) VALUES(?,'studio','video',55,'check','original')",('a'*64,))
        v=c.post(route+'/check',json=dict(revision=p['revision'],index=1)).json()
        assert v['count']==2 and v['expectedFen']==1100 and start(p).status_code==409
        r=start(v);assert r.is_success,r.text
        assert start(v).status_code==409
        assert len(svc.created)==2
        a,b=svc.created
        refs=a['metadata']['__workbench_refs']
        assert a['prompt'].startswith('@图片1 保留这句') and '@音频1 仅对应B' in a['prompt']
        assert len(refs['reference_image_urls'])==1
        assert [u.split('/')[-1].removesuffix('.png') for u in refs['reference_audio_urls']]==[p['media'][k]['key'] for k in ['1.wav','0.wav']]
        assert b['prompt']=='风声' and not b['metadata']['__workbench_refs']['reference_audio_urls']
        assert len(c.get(route).json()['jobs'])==3
        exports=c.get(route.removesuffix('/film/prepared')+'/exports').json()
        assert exports and exports[0]['status']=='completed',exports


def test_two_prior_orders_keep_lock_until_resolved_and_reuse_success(tmp_path, synthetic_media):
    import httpx
    import sqlite3

    class PriorOrders(Service):
        pending = True

        def respond(self, req):
            assert req.method == "GET"
            if req.url.path.endswith("/first"):
                return httpx.Response(200, json={"status": "completed"})
            if req.url.path.endswith("/second"):
                return httpx.Response(200, json={"status": "processing" if self.pending else "failed"})
            assert req.url.path.endswith("/first/content") and not self.pending
            return super().respond(req)

    service = PriorOrders(synthetic_media)
    with TestClient(app(tmp_path, service)) as client:
        video(client)
        pid = client.post("/api/projects", json={"name": "旧单核对"}).json()["id"]
        route = f"/api/projects/{pid}/film/prepared"
        keys = ["a" * 64, "b" * 64]
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            db.executemany("""INSERT INTO canvas_model_jobs(id,edition,kind,estimate_fen,state,receipt)
                VALUES(?,'studio','video',55,'check',?)""", zip(keys, ["first", "second"]))
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("film.json", json.dumps({"ratio": "16:9", "clips": [
                {"title": "旧单", "prompt": "雨", "seconds": 1, "images": [], "prior": keys}]}))
        imported = client.post(route + "/import", content=data.getvalue(),
                               headers={"Content-Type": "application/zip"}).json()
        request = {"revision": imported["revision"], "index": 0}
        assert client.post(route + "/check", json=request).status_code == 409
        assert client.get(route).json()["pack"]["clips"][0]["hold"]
        assert client.post(route + "/start", json={"revision": imported["revision"],
                           "expectedFen": 0, "acceptCharges": True}).status_code == 409
        service.pending = False
        checked = client.post(route + "/check", json=request).json()
        clip = checked["pack"]["clips"][0]
        assert not clip["hold"] and clip["video"] and checked["count"] == 0
        key = checked["media"][clip["video"]]["key"]
        assert client.get(route + "/media/" + key).content == service.video
        assert client.post(route + "/check", json=request).status_code == 409
        assert not service.created


def test_prepared_restart_requires_explicit_resume_and_keeps_local_clip(tmp_path, synthetic_media, monkeypatch):
    from fastapi import BackgroundTasks

    service = Service(synthetic_media)
    service.video = (synthetic_media / "blue.mp4").read_bytes()
    instance = app(tmp_path, service)
    with TestClient(instance) as client:
        video(client)
        pid = client.post("/api/projects", json={"name": "续做"}).json()["id"]
        base = f"/api/projects/{pid}"
        route = base + "/film/prepared"
        data = client.post(route + "/import", content=bundle(synthetic_media),
                           headers={"Content-Type": "application/zip"}).json()
        # Simulate shutdown after the queue transaction but before dispatch.
        with monkeypatch.context() as patch:
            patch.setattr(BackgroundTasks, "add_task", lambda *args, **kwargs: None)
            started = client.post(route + "/start", json={"revision": data["revision"],
                                  "expectedFen": data["expectedFen"], "acceptCharges": True}).json()
        original = started["jobs"]["e1-g1"]
        assert original["status"] == "completed" and not service.created
    with TestClient(instance) as client:
        progress = client.get(base + "/film/production").json()
        assert progress["interrupted"] == progress["unsent"] == 2
        assert not service.created
        resume = base + "/film/production/" + started["batch"] + "/resume"
        request = {"expectedCount": 2, "expectedFen": data["expectedFen"]}
        assert client.post(resume, json={**request, "expectedFen": 0}).status_code == 409
        assert not service.created
        assert client.post(resume, json=request).is_success
        assert client.post(resume, json=request).status_code == 409
        assert len(service.created) == 2
        jobs = client.get(route).json()["jobs"]
        assert jobs["e1-g1"] == original
        assert client.get(original["url"]).content == (synthetic_media / "red.mp4").read_bytes()
        assert all(job["status"] == "completed" for job in jobs.values())
        cut = client.get(base + "/exports").json()[0]
        assert cut["status"] == "completed" and cut["clipCount"] == 3
        batch = client.get(base + "/exports/batches").json()[0]
        assert batch["batchId"] == cut["batchId"] == started["batch"]
        assert [c["planItemId"] for c in batch["clips"]] == ["e1-g1", "e1-g2", "e1-g3"]
        assert abs(cut["result"]["durationSeconds"] - 3) < .15
