import json
import sqlite3
import base64
import io
import wave

from fastapi.testclient import TestClient
from server.tests.test_one_click_video import VideoModel, app_for, seed_video


def setup(client, root):
    prefix, plan, _, _ = seed_video(client, root, 1)
    assert client.post(prefix + "/analysis", json={}).status_code == 200
    with sqlite3.connect(root / "mingyan.sqlite3") as db:
        script = json.loads(db.execute("select payload from project_screenplays").fetchone()[0])
        script['episodes'][0]['scenes'][0]['beats'][0].update(kind="dialogue", speaker="值班员", text="请慢走。")
        db.execute("update project_screenplays set payload=?", (json.dumps(script),))
    return prefix + "/director", plan


def post(client, url, action="confirm", **extra):
    state = client.get(url).json()
    step = min(4, state["current"])
    return client.post(url, json=dict(revision=state["revision"], version=state["steps"][step]["version"],
                                      step=step, action=action, **extra))


def test_checkpoints_and_revisions(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as client:
        url, plan = setup(client, tmp_path)
        for i in range(4):
            r = post(client, url, note="测试")
            assert r.status_code == 200, r.text
            assert r.json()["current"] == i + 1, r.text
            assert client.send(r.request).status_code == 409
        assert post(client, url).status_code == 409
        assert post(client, url, "original").is_success
        assert post(client, url).json()["current"] == 5
        assert client.put(url[:-9]+"/source", json={"title":"新故事","content":"第一章\n雨停了。"}).is_success
        state = client.get(url).json()
        assert state["current"] == 0 and not any(s["done"] for s in state["steps"])
        assert state["steps"][0]["note"] == "测试"
        assert post(client, url).status_code == 409


def test_dubbing(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as client:
        url, _ = setup(client, tmp_path)
        for _ in range(4):
            assert post(client, url).is_success
        first = client.get(url).json()["tracks"][0]
        line = dict(line=first["id"], text="雨停了。")
        assert post(client, url, "upload", audio="bad", **line).status_code == 422
        with io.BytesIO() as buf:
            with wave.open(buf, "wb") as audio:
                audio.setparams((1, 2, 24000, 0, "NONE", ""))
                audio.writeframes(bytes(48000))
            response = post(client, url, "upload", audio=base64.b64encode(buf.getvalue()).decode(), **line)
        assert response.is_success, response.text
        key = response.json()["tracks"][0]["key"]
        assert client.get(url + "/audio/" + key).content.startswith(b"ID3")
        other = client.post("/api/projects", json={"name":"独立项目"}).json()["id"]
        assert client.get(f"/api/projects/{other}/director/audio/{key}").status_code == 404
        assert post(client, url).json()["current"] == 5
        assert post(client, url, "skip", **line).json()["current"] == 4
        assert client.get(url + "/audio/" + key).status_code == 404


def test_audio_only_on_explicit_selection_and_stale_revision_blocked(tmp_path, monkeypatch):
    from server.tests.test_film_h8 import app, video
    from server.tests.test_hosted_assets import setup as library
    from server.tests.test_one_click_video import request, deferred
    import httpx

    from server.tests.owner import owner_headers
    import zipfile
    files = {}
    class Local(VideoModel):
        def respond(self, req):
            if str(req.url) in files:
                assert req.method == "GET" and "authorization" not in req.headers
                return httpx.Response(200, content=files[str(req.url)])
            if req.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id":"user-video"}]})
            return super().respond(req)
    deferred(monkeypatch)
    library(tmp_path, "https://video.invalid")
    with TestClient(app(tmp_path, Local(tmp_path))) as client:
        url, plan = setup(client, tmp_path)
        video(client)
        for _ in range(4):
            assert post(client, url).is_success
        track = client.get(url).json()["tracks"][0]
        with io.BytesIO() as buf:
            with wave.open(buf, "wb") as audio:
                audio.setparams((1, 2, 24000, 0, "NONE", ""))
                audio.writeframes(bytes(48000))
            assert post(client, url, "upload", audio=base64.b64encode(buf.getvalue()).decode(),
                        line=track["id"], text=track["text"]).is_success
        state = post(client, url).json()
        route = url[:-9] + "/video-plan"
        params = dict(directorRevision=state["revision"])
        selection = dict(selectedItemIds=[i["id"] for i in plan["items"]])
        preview = client.post(route+"/preview-api", json={**params, **selection})
        assert preview.is_success and "@音频" not in preview.text, preview.text
        params["directorAudio"] = True
        preview = client.post(route+"/preview-api", json={**params, **selection})
        assert preview.is_success and "@音频1 仅对应值班员" in preview.text, preview.text
        assert preview.json()["library"] == {"total":2, "voices":1, "missing":2}
        assert "video.invalid" not in preview.text
        pending = client.post(route+"/queue", json=request(plan, **params))
        assert pending.status_code == 409 and "入库" in pending.text
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            for table in ["api_video_requests", "video_generation_jobs", "video_batch_submissions"]:
                assert db.execute(f"select count(*) from {table}").fetchone()[0] == 0
        media = url[:-9] + "/hosted-assets"
        owner = owner_headers(client)
        assert client.get(media+"?director=true").status_code == 403
        assert client.get(media+"/missing?director=true").status_code == 403
        assert client.post(media+"?director=true",json={"urls":["ignored"]}).status_code == 403
        saved = client.post(route, json={"itemIds":selection["selectedItemIds"], **params})
        assert saved.is_success and saved.json()["directorAudio"] and saved.json()["batchItemIds"]
        inventory = client.get(media+"?director=true", headers=owner).json()
        assert inventory["voices"] == 1 and inventory["total"] == 2
        assert client.get(media, headers=owner).json()["voices"] == 0
        scope = "?director=true&version="+inventory["version"]
        assert client.get(media+"/missing?director=true&version=invalid", headers=owner).status_code == 409
        with zipfile.ZipFile(io.BytesIO(client.get(media+"/missing"+scope, headers=owner).content)) as z:
            assert len(z.namelist()) == 2 and any(name.endswith(".mp3") for name in z.namelist())
            for name in z.namelist():
                files["https://video.invalid/media/"+name] = z.read(name)
        assert client.post(media+scope, headers=owner, json=dict(urls=list(files),canvas=True)).status_code == 409
        assert client.post(media+scope, headers=owner, json=dict(urls=list(files))).json() == {"count":2}
        assert client.post(route+"/preview-api", json={**params, **selection}).json()["library"]["missing"] == 0
        assert post(client, url, "note", note="改变版本").is_success
        assert client.get(media+"/missing"+scope, headers=owner).status_code == 409
        assert client.post(media+scope, headers=owner,json=dict(urls=list(files))).status_code == 409
        assert client.post(route+"/queue", json=request(plan, **params)).status_code == 409
        params["directorRevision"] += 1
        response = client.post(route+"/queue", json=request(plan, **params))
        assert response.is_success, response.text
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            rows = db.execute("select prompt,reference_assets from video_generation_jobs").fetchall()
        assert sorted(p for p, _ in rows) == sorted(c["prompt"] for c in preview.json()["clips"])
        assert all(json.loads(refs)[-1]["kind"] == "audio" for _, refs in rows)
        again = client.post(route+"/queue", json=request(plan, **params))
        assert again.is_success and again.json() == response.json()
        changed = client.post(route+"/queue", json=request(plan, directorRevision=params["directorRevision"]))
        assert changed.status_code == 409 and "不同配音" in changed.text
        with sqlite3.connect(tmp_path/"mingyan.sqlite3") as db:
            assert db.execute("SELECT count(*) FROM video_batch_submissions").fetchone()[0] == 1


def test_no_overwrite_and_missing_picture(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as client:
        url, _ = setup(client, tmp_path)
        for i in range(4):
            assert post(client, url).json()["current"] == i+1
        image = next((tmp_path / "generated").rglob("*.png"))
        image.rename(image.with_suffix(".fixture"))
        state = client.get(url).json()
        assert state["current"] == 3
        assert post(client, url).status_code == 409
        source = url[:-9] + "/source"
        version = client.get(source).json()["updatedAt"]
        a = {"title":"新稿", "content":"第一章\n春天来了。", "expectedUpdatedAt":version}
        assert client.put(source, json=a).is_success
        assert client.put(source, json=a).is_success
        assert client.put(source, json={**a, "content":"旧稿"}).status_code == 409
        assert client.get(source).json()["content"] == a["content"]


def test_oversized_dialogue_prevents_partial_storyboard(tmp_path):
    model = VideoModel(tmp_path)
    with TestClient(app_for(tmp_path, model)) as client:
        prefix, _, _, _ = seed_video(client, tmp_path, 2)
        script = client.get(prefix+"/screenplay").json()
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            db.execute("DELETE FROM project_storyboards")
            data = json.loads(db.execute("SELECT payload FROM project_screenplays").fetchone()[0])
            data["episodes"][1]["scenes"][0]["beats"][0].update(kind="dialogue",speaker="值班员",text="火车到站了")
            db.execute("UPDATE project_screenplays SET payload=?", (json.dumps(data),))
        calls = len(model.network)
        r = client.post(prefix+"/storyboards/quick-build/all",json={"screenplayUpdatedAt":script["updatedAt"]})
        assert r.status_code == 422 and "第2集" in r.json()["detail"] and "句读" in r.json()["detail"]
        assert client.get(prefix+"/storyboards").json() == []
        assert len(model.network) == calls


def test_legacy_primary_image_default_and_explicit_missing_version(tmp_path):
    with TestClient(app_for(tmp_path, VideoModel(tmp_path))) as client:
        url, _ = setup(client, tmp_path)
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            data = json.loads(db.execute("SELECT payload FROM project_assets").fetchone()[0])
            data["items"][-1]["primaryReferenceImageId"] = None
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(data),))
        assert client.get(url).json()["steps"][3]["ready"]
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            data["items"][-1]["primaryReferenceImageId"] = "nonexistent"
            db.execute("UPDATE project_assets SET payload=?", (json.dumps(data),))
        stage = client.get(url).json()["steps"][3]
        assert not stage["ready"] and data["items"][-1]["name"] in stage["reason"]


def test_audio_draft_and_restore_are_per_line_and_versioned(tmp_path):
    with TestClient(app_for(tmp_path,VideoModel(tmp_path))) as client:
        url,_=setup(client,tmp_path)
        for _ in range(4):
            assert post(client,url).is_success
        track=client.get(url).json()['tracks'][0]
        line=track['id']
        original=track['text']
        with io.BytesIO() as buf:
            with wave.open(buf,'wb') as wav:
                wav.setparams((1,2,24000,0,'NONE',''))
                wav.writeframes(bytes(48000))
            record=post(client,url,'upload',line=line,text='上一版录音',audio=base64.b64encode(buf.getvalue()).decode())
        assert record.is_success
        key=record.json()['tracks'][0]['key']
        assert post(client,url).json()['current']==5
        draft=post(client,url,'draft',line=line,text='只保留修改后的稿件',voice='Meijia',rate=160)
        assert draft.is_success and draft.json()['current']==4
        assert client.send(draft.request).status_code==409
        saved=client.get(url).json()['tracks'][0]
        assert saved['original']==original and saved['text']=='只保留修改后的稿件'
        assert saved['mode']=='pending' and saved['canRestore'] and not saved.get('key')
        assert saved['voice']=='Meijia' and saved['rate']==160
        assert client.get(url+'/audio/'+key).status_code==404
        assert post(client,url).status_code==409
        assert post(client,url,'restore',line='other-line').status_code==409
        restored=post(client,url,'restore',line=line).json()['tracks'][0]
        assert restored['text']=='上一版录音' and restored['mode']=='upload' and restored['key']==key
        assert client.get(url+'/audio/'+key).is_success
        assert post(client,url,'skip',line=line,text=original).json()['tracks'][0]['canRestore']
        path=tmp_path/'generated'/url.split('/')[3]/'director'/(key+'.mp3')
        path.write_bytes(b'x'*path.stat().st_size)
        assert post(client,url,'restore',line=line).status_code==409
        assert client.get(url).json()['tracks'][0]['mode']=='skip'
        path.unlink()
        assert not client.get(url).json()['tracks'][0].get('canRestore')


def test_two_windows_never_overwrite_or_expand_a_saved_episode(tmp_path,monkeypatch):
    from uuid import uuid4
    from server.tests.test_one_click_video import deferred, request
    work=deferred(monkeypatch)
    model=VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,plan,_,_=seed_video(client,tmp_path,3)
        path=prefix+'/video-plan'
        first=[item['id'] for item in plan['items'] if item['episodeNumber']==1]
        third=[item['id'] for item in plan['items'] if item['episodeNumber']==3]
        assert first and third and not plan['confirmedAt']
        initial=dict(expectedPlanUpdatedAt=None,storyboardUpdatedAt=plan['storyboardUpdatedAt'],
                     assetLibraryUpdatedAt=plan['assetLibraryUpdatedAt'])
        saved=client.post(path,json=dict(initial,itemIds=first))
        assert saved.is_success, saved.text
        version=saved.json()['confirmedAt']
        assert version and saved.json()['selectedItemIds']==first
        assert client.post(path,json=dict(initial,itemIds=third)).status_code==409
        for field in ['storyboardUpdatedAt','assetLibraryUpdatedAt']:
            stale=dict(initial,itemIds=third,expectedPlanUpdatedAt=version)
            stale[field]='stale'
            assert client.post(path,json=stale).status_code==409
        assert client.get(path).json()['selectedItemIds']==first
        prior=list(model.network)
        initial_tasks=client.get(prefix+'/tasks').json()
        queue=dict(request(plan),requestId=str(uuid4()),expectedScopeIds=first,expectedPlanUpdatedAt=version)
        for kwargs in [{},dict(itemIds=third),dict(itemIds=first,expectedPlanUpdatedAt=None),
                       dict(itemIds=first,expectedScopeIds=[])]:
            rejected=client.post(path+'/queue',json={**queue,**kwargs})
            assert rejected.status_code in (409,422),rejected.text
        assert not work and model.network==prior
        assert client.get(prefix+'/tasks').json()==initial_tasks
        queue['itemIds']=first
        result=client.post(path+'/queue',json=queue)
        assert result.is_success and len(result.json())==len(first),result.text
        assert all('第 1 集' in job['title'] for job in result.json())
        assert client.post(path+'/queue',json=queue).json()==result.json()
        assert len(work)==1
        assert client.post(path,json=dict(initial,itemIds=third,expectedPlanUpdatedAt=version)).status_code==409
        assert client.get(path).json()['selectedItemIds']==first


def test_previous_local_queue_receipt_digests_remain_readable():
    import hashlib
    from server.app import VideoQueueRequest
    from server.video_submission import queue_digest
    legacy=VideoQueueRequest(autoPrepare=True,storyboardUpdatedAt="board",assetLibraryUpdatedAt="library")
    raw=legacy.model_dump(mode='json',exclude={'requestId','expectedPlanUpdatedAt','expectedScopeIds'})
    expected=hashlib.sha256(json.dumps(raw, sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    assert queue_digest(legacy)==expected
    assert queue_digest(VideoQueueRequest(**raw,expectedPlanUpdatedAt=None))!=expected


def test_director_per_second_selection_only_queues_second_episode(tmp_path,monkeypatch):
    from uuid import uuid4
    import httpx
    from server.tests.test_film_h8 import app,video
    from server.tests.test_one_click_video import deferred,request
    class Local(VideoModel):
        def respond(self,req):
            if req.url.path=="/v1/models":
                return httpx.Response(200,json={"data":[{"id":"user-video"}]})
            return super().respond(req)
    model=Local(tmp_path)
    with TestClient(app(tmp_path, model)) as c:
        prefix,_,_,_=seed_video(c,tmp_path,3)
        video(c)
        catalog=tmp_path/'video-catalog.json'
        data=json.loads(catalog.read_bytes())
        data['models'][0].update(perClipFen=0,perSecondFen=12)
        catalog.write_text(json.dumps(data),encoding='utf-8')
        work=deferred(monkeypatch)
        path=prefix+'/video-plan'
        plan=c.get(path).json()
        ids=[i['id'] for i in plan['items'] if i['episodeNumber']==2]
        assert ids
        quote=c.post(path+'/preview-api',json=dict(selectedItemIds=ids)).json()
        assert {i for clip in quote['clips'] for i in clip['ids']}==set(ids)
        assert all(clip['priceFen']==clip['seconds']*12 for clip in quote['clips'])
        draft=c.post(path,json=dict(itemIds=ids,expectedPlanUpdatedAt=None)).json()
        params=request(plan,requestId=str(uuid4()),expectedScopeIds=ids,itemIds=ids,
                       expectedPlanUpdatedAt=draft['confirmedAt'],quoteVersion=quote['quoteVersion'])
        result=c.post(path+'/queue',json=params)
        assert result.is_success,result.text
        assert len(work)==1 and len(result.json())==len(quote['clips'])
        assert all('第 2 集' in task['title'] for task in result.json())
        assert c.get(path).json()['selectedItemIds']==ids


def test_h3_unavailable_start_shown_before_network_check(tmp_path,monkeypatch):
    from server.tests.test_one_click_video import deferred,request
    work=deferred(monkeypatch)
    model=VideoModel(tmp_path)
    with TestClient(app_for(tmp_path,model)) as c:
        prefix,plan,_,_=seed_video(c,tmp_path,3)
        path=prefix+'/video-plan'
        ids=[i['id'] for i in plan['items'] if i['episodeNumber']==2]
        assert ids and ids[0] in plan['h3BlockedStarts'] and plan['items'][0]['id'] not in plan['h3BlockedStarts']
        before=list(model.network)
        saved=c.post(path,json=dict(itemIds=ids,expectedPlanUpdatedAt=None)).json()
        assert saved['selectedItemIds']==ids
        stopped=c.post(path+'/queue',json=request(plan,itemIds=ids,expectedScopeIds=ids,
                                                  expectedPlanUpdatedAt=saved['confirmedAt']))
        assert stopped.status_code==409 and '前序镜头' in stopped.text
        assert model.network==before and not work
        assert c.get(path).json()['selectedItemIds']==ids


def test_audio_import_enforces_decoded_duration_and_file_size(tmp_path):
    from fastapi import HTTPException
    from server.director import Edit,render
    import pytest
    def upload(raw,folder):
        return render(Edit(revision=0,step=4,action='upload',version='test',
                           audio=base64.b64encode(raw).decode()),folder)
    for frames,ok in [(799,False),(800,True),(720000,True),(720008,False)]:
        folder=tmp_path/str(frames)
        folder.mkdir()
        with io.BytesIO() as buf:
            with wave.open(buf,'wb') as wav:
                wav.setparams((1,2,8000,0,'NONE',''))
                wav.writeframes(bytes(frames*2))
            if ok:
                assert upload(buf.getvalue(),folder).read_bytes().startswith(b'ID3')
            else:
                with pytest.raises(HTTPException) as error:
                    upload(buf.getvalue(),folder)
                assert error.value.status_code==422 and '90 秒' in error.value.detail
                assert not (folder/'take.mp3').exists()
    with pytest.raises(HTTPException) as error:
        upload(b'ID3'+bytes(8*1024*1024),tmp_path)
    assert error.value.status_code==422 and '8 MB' in error.value.detail


def test_video_workspace_without_director_revision_checks_current_saved_images(tmp_path):
    from server.tests.test_film_h8 import app, video
    from server.tests.test_hosted_assets import setup as library
    from server.tests.test_one_click_video import request
    from server.tests.owner import owner_headers
    import zipfile

    library(tmp_path, "https://video.invalid")
    model = VideoModel(tmp_path)
    with TestClient(app(tmp_path, model)) as c:
        prefix, plan, _, _ = seed_video(c, tmp_path, 1)
        video(c)
        model.network.clear()
        route = prefix + "/video-plan"
        ids = [i["id"] for i in plan["items"]]
        preview = c.post(route + "/preview-api", json={"selectedItemIds": ids})
        assert preview.json()["library"] == {"total": 1, "voices": 0, "missing": 1}
        assert c.post(route, json={"itemIds": ids}).is_success
        media = prefix + "/hosted-assets"
        assert c.get(media + "?director=true").status_code == 403
        owner = owner_headers(c)
        inventory = c.get(media + "?director=true", headers=owner).json()
        assert inventory["total"] == len(inventory["missing"]) == 1
        scope = "?director=true&version=" + inventory["version"]
        with zipfile.ZipFile(io.BytesIO(c.get(media + "/missing" + scope, headers=owner).content)) as z:
            assert len(z.namelist()) == 1
        pending = c.post(route + "/queue", json=request(plan))
        assert pending.status_code == 409 and "入库" in pending.text, pending.text
        assert not model.network
        with sqlite3.connect(tmp_path / "mingyan.sqlite3") as db:
            assert not db.execute("SELECT 1 FROM video_generation_jobs").fetchone()
