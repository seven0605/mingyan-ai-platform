"""Synthetic files; no public hosting, credentials, or paid model in this suite."""
import base64
import re
import time
import httpx
import pytest
from fastapi.testclient import TestClient
from server import creative_canvas, happywan, video_providers as providers, reference_delivery as transfer
from server.tests.test_canvas_models import SharedService, IMAGE, PNG, app, ready, open_editor, request, send, synthetic_media
from server.tests.test_prepared_film import bundle, video
from server.tests.test_hosted_assets import setup


class MockHost(SharedService):
    def __init__(self,media):
        super().__init__(media)
        self.files={}
        self.bad=False
        self.expired=False

    def respond(self,r):
        if r.url.host!="tmpfiles.org":
            return super().respond(r)
        assert 'authorization' not in r.headers
        if r.method=="POST":
            assert str(r.url)==transfer.UPLOAD
            name=re.search(rb'filename="([^"]+)"',r.content)[1].decode()
            assert re.fullmatch(r'[0-9a-f]{32}\.[a-z0-9]+',name)
            raw=r.content.split(b'filename="',1)[1].split(b'\r\n\r\n',1)[1].rsplit(b'\r\n--',1)[0]
            if raw==PNG:time.sleep(.09)
            self.files[name]=raw
            return httpx.Response(200,json=dict(status='success',data=dict(url='https://tmpfiles.org/id/'+name)))
        assert r.method=="GET"
        name=r.url.path.split('/')[-1]
        if r.url.path.startswith('/dl/'):
            if self.expired:return httpx.Response(410)
            return httpx.Response(200,content=b'wrong' if self.bad else self.files[name])
        return httpx.Response(200,text='<a href="https://tmpfiles.org/dl/t.sig/id/'+name+'">Download</a>')

    def read(self,urls):
        return [self.files[u.rsplit('/',1)[1]] for u in urls]


def data(mime,raw):
    return 'data:'+mime+';base64,'+base64.b64encode(raw).decode()


@pytest.mark.parametrize("edition",["studio","classic"])
def test_canvas_direct_no_library_or_check(tmp_path,synthetic_media,monkeypatch,edition):
    monkeypatch.setattr(creative_canvas,'PORTS',{'studio':0,'classic':0})
    monkeypatch.setitem(providers.DEFAULTS,"https://video.invalid/v1",happywan.ReferencePolicy(delivery="temporary"))
    service=MockHost(synthetic_media)
    with TestClient(app(tmp_path,service)) as client:
        ready(client)
        editor=open_editor(client,edition)
        photos=[PNG,*[PNG+bytes([n]) for n in range(7)],PNG]
        voices=[bytes([255,251,144,n])+bytes(414) for n in (2,1)]
        prompt='@图片9 接 @图片1，@音频2 回应 @音频1，再看 @图片1 和 @视频1'
        job=dict(request(editor,'video'),board='c'*64,images=[data('image/png',v) for v in photos],
                 audios=[data('audio/mpeg',v) for v in voices],prompt=prompt,videos=[data('video/mp4',service.video)])
        for error in ['@图片10','@音频３','@视频0','@[node:lost]']:
            assert send(editor,"submit",dict(job,prompt=error)).status_code==409
        assert not service.files and not service.created
        assert send(editor,"submit",job).status_code==202
        for _ in range(150):
            state=send(editor,"status",{'id':job['id']}).json()
            if state['state']!='running':break
            time.sleep(.02)
        assert state['state']=='done',state
        assert len(service.created)==1 and len(service.files)==11
        assert service.created[0]['prompt']==prompt
        refs=service.created[0]['metadata']['__workbench_refs']
        assert service.read(refs['reference_image_urls'])==photos
        assert service.read(refs['reference_audio_urls'])==voices
        assert service.read(refs['reference_video_urls'])==[service.video]
        check={k:job[k] for k in ('version','prompt','board','images','audios','videos')}
        report=send(editor,'references',check)
        assert report.json()['ready'] and 'https' not in report.text
        assert len(service.files)==11
        service.bad=True
        assert send(editor,'references',check).status_code==409
        assert len(service.created)==1


def test_prepared_batch_no_manual_work(tmp_path,synthetic_media,monkeypatch):
    monkeypatch.setitem(providers.DEFAULTS,"https://video.invalid/v1",happywan.ReferencePolicy(delivery="temporary"))
    setup(tmp_path,"https://video.invalid")
    service=MockHost(synthetic_media)
    with TestClient(app(tmp_path,service,real_gateway=True)) as c:
        video(c)
        path='/api/projects/'+c.post('/api/projects',json={'name':'自动传递'}).json()['id']+'/film/prepared'
        info=c.post(path+'/import',content=bundle(synthetic_media),headers={'Content-Type':'application/zip'}).json()
        assert not service.files
        reply=c.post(path+'/start',json=dict(revision=info['revision'],expectedFen=info['expectedFen'],acceptCharges=True))
        assert reply.is_success and len(service.created)==2,reply.text
        clip=next(x for x in service.created if '保留这句' in x['prompt'])
        refs=clip['metadata']['__workbench_refs']
        assert service.read(refs['reference_image_urls'])==[PNG]
        b,a=service.read(refs['reference_audio_urls'])
        assert b.endswith(bytes([1,0])*16) and a.endswith(bytes(32))
        assert not (tmp_path/'asset-links').exists()


def test_fallback_closed_on_exit(tmp_path,monkeypatch):
    monkeypatch.setattr(transfer,'_pause_until',float("inf"))
    flags=[]
    class Channel:
        def __init__(self,root):pass
        def start(self,k,files):
            assert len(files)==1
            flags.append('start')
            return {d:'https://public.invalid/one' for d in files}
        def stop(self):flags.append('stop')
    monkeypatch.setattr(transfer,'TemporaryAssetTunnel',Channel)
    p=tmp_path/'image.png'
    p.write_bytes(PNG)
    with transfer.deliver(tmp_path,'local',{'1':p,'2':p},transport=httpx.MockTransport(lambda r:httpx.Response(200,content=PNG))) as links:
        assert flags==['start'] and links['1']==links['2']
    assert flags==['start','stop']

def test_second_provider_has_independent_delivery_and_format(tmp_path):
    import json
    base="https://example.invalid/v1"
    assert not providers.automatic(tmp_path,base)
    conf={"referencePolicies":{base:{"delivery":"temporary","format":"images"}}}
    (tmp_path/"video-catalog.json").write_text(json.dumps(conf))
    assert providers.automatic(tmp_path,base+"/")
    assert not providers.automatic(tmp_path,base+"2")
    profile=providers.policy(tmp_path,base)
    assert providers.fields(profile,"16:9",["b","a"],[],[])=={"images":["b","a"]}
    with pytest.raises(ValueError):
        providers.fields(profile,"16:9",["b"],[],["audio"])
    old=providers.policy(tmp_path,"https://shuikule.top/v1")
    assert old.format=="workbench" and old.delivery=="temporary"
