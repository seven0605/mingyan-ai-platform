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
