"""Limited closed beta relay. No project access, account keys or arbitrary proxy routes."""
import hashlib
import json
import re
import sqlite3
from contextlib import closing
import time
from pathlib import Path
from urllib.parse import urlsplit
import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

KINDS = ('text','image','video')
POST = {'text':'chat/completions','image':'media/generate','video':'videos'}
ID = re.compile(r'[A-Za-z0-9_-]{1,160}')

def build_relay(folder, settings, key_for, transport=None, *, local_studio=False):
    app=FastAPI(openapi_url=None,docs_url=None,redoc_url=None)
    folder=Path(folder)
    folder.mkdir(exist_ok=True,parents=True,mode=0o700)
    def db():
        return sqlite3.connect(folder/'devices.db',timeout=10)
    with closing(db()) as c, c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS devices(device TEXT PRIMARY KEY, created INT);
        CREATE TABLE IF NOT EXISTS jobs(kind TEXT, task TEXT, device TEXT, PRIMARY KEY(kind,task));
        CREATE TABLE IF NOT EXISTS requests(device TEXT, kind TEXT, units INT, started INT, status INT);
        """)
    def authorize(req, cfg, register=False):
        if local_studio and (not req.client or req.client.host not in ('127.0.0.1','::1')):
            raise HTTPException(403)
        m=re.fullmatch('Bearer ([0-9a-f]{64})',req.headers.get('authorization',''))
        if not m or 'origin' in req.headers or 'sec-fetch-site' in req.headers:
            raise HTTPException(403)
        device=hashlib.sha256(m[1].encode()).hexdigest()
        with closing(db()) as c, c:
            c.execute('BEGIN IMMEDIATE')
            if device in cfg.get('revoked',[]):raise HTTPException(403)
            if not c.execute('SELECT 1 FROM devices WHERE device=?',(device,)).fetchone():
                if not register or c.execute('SELECT COUNT(*) FROM devices').fetchone()[0]>=cfg.get('slots',0):
                    raise HTTPException(403)
                c.execute('INSERT INTO devices VALUES(?,?)',(device,int(time.time())))
        return device

    @app.get('/profile')
    def profile(request:Request):
        cfg=settings()
        authorize(request,cfg,True)
        return dict(models={k:cfg[k]['model'] for k in KINDS},catalog=cfg['catalog'],
                    dailyLimits=None)

    def proxy(request,kind,path,raw):
        cfg=settings()
        device=authorize(request,cfg)
        if kind not in KINDS:raise HTTPException(404)
        model=cfg[kind]['model']
        base=cfg[kind]['url'].rstrip('/')
        u=urlsplit(base)
        if u.scheme!='https' or not u.hostname or u.username or u.query or u.fragment:raise HTTPException(503)
        if not base.endswith('/v1'):base+='/v1'
        post=request.method=='POST'
        units=0
        params={}
        data=None
        if post and path==POST[kind]:
            try:
                data=json.loads(raw)
                if not isinstance(data,dict) or data.get('model')!=model:raise ValueError
                units=1
                if kind=='video':
                    units=int(str(data['seconds']))
                    if not 4<=units<=45 or set(data)-{'model','seconds','prompt','size','images','metadata'}:raise ValueError
                elif kind=='image':
                    if set(data)-{'model','prompt','params'} or data.get('params',{}).get('n',1)!=1:raise ValueError
                elif data.get('n',1)!=1 or data.get('stream'):raise ValueError
            except (AssertionError,ValueError,KeyError,TypeError,AttributeError): raise HTTPException(422)
        elif not post and path=='models':
            pass
        elif not post:
            if kind=='image' and path=='media/status':
                task=request.query_params.get('task_id','')
                params={'task_id':task}
            elif kind=='video' and re.fullmatch(r'videos/[A-Za-z0-9_-]+(/content)?',path):
                task=path.split('/')[1]
            else:raise HTTPException(404)
            with closing(db()) as c, c:
                if not ID.fullmatch(task) or not c.execute('SELECT 1 FROM jobs WHERE kind=? AND task=? AND device=?',(kind,task,device)).fetchone():
                    raise HTTPException(403)
        else:raise HTTPException(404)
        secret=key_for(kind)
        if not secret:raise HTTPException(503)
        if post:
            with closing(db()) as c, c:
                c.execute('BEGIN IMMEDIATE')
                rid=c.execute('INSERT INTO requests VALUES(?,?,?,?,NULL)',(device,kind,units,int(time.time()))).lastrowid
        try:
            with httpx.Client(transport=transport,timeout=httpx.Timeout(600,connect=25),follow_redirects=False) as client:
                res=client.request(request.method,base+'/'+path,headers={'Authorization':'Bearer '+secret},params=params,json=data)
                if path.endswith('/content') and res.is_redirect:
                    signed=res.headers.get('location','')
                    if not signed.startswith('https://'):raise HTTPException(502)
                    res=client.get(signed)
        except httpx.HTTPError:raise HTTPException(502)
        if post:
            with closing(db()) as c, c:c.execute('UPDATE requests SET status=? WHERE rowid=?',(res.status_code,rid))
        if not res.is_success:raise HTTPException(res.status_code if 400<=res.status_code<=599 else 502,'模型服务暂不可用')
        if secret.encode() in res.content:raise HTTPException(502)
        if post and kind!='text':
            try:
                result=res.json()
                task=result['data']['task_id'] if kind=='image' else result.get('id') or result.get('task_id')
                # The media endpoint returns JSON numbers, videos return strings.
                if type(task) not in (int,str):raise ValueError
                task=str(task).strip()
                if not ID.fullmatch(task) or task.lower() in ('null','none','undefined'):raise ValueError
            except (TypeError,ValueError,AttributeError,KeyError):raise HTTPException(502)
            with closing(db()) as c, c:c.execute('INSERT INTO jobs VALUES(?,?,?)',(kind,task,device))
        return Response(res.content,media_type=res.headers.get('content-type','application/json'),headers={'Cache-Control':'no-store'})

    @app.api_route('/{kind}/v1/{path:path}',methods=['GET','POST'])
    async def forward(request:Request,kind:str,path:str):
        raw=bytearray()
        async for chunk in request.stream():
            if len(raw)+len(chunk)>40*1024**2:raise HTTPException(413)
            raw.extend(chunk)
        return await run_in_threadpool(proxy,request,kind,path,raw)
    return app

def local_relay(root,store,transport=None):
    from server import video_providers,happywan
    root=Path(root)
    def settings():
        if not (root/'enable-isolated-test').is_file():raise HTTPException(404)
        with closing(sqlite3.connect((root/'mingyan.sqlite3').as_uri()+'?mode=ro',uri=True)) as c:
            cfg={k:dict(url=url,model=model) for k,url,model in c.execute('SELECT kind,base_url,model FROM model_settings WHERE credential_bound=1') if k in KINDS}
        if len(cfg)!=3:raise HTTPException(503)
        base=cfg['video']['url']
        item=happywan.selected(root,base,cfg['video']['model'])
        if not item:raise HTTPException(503)
        # Only explicit local beta provisioning can add a second installation.
        slots=2 if (root/'enable-isolated-test').read_text().strip()=="two-local-installs" else 1
        cfg.update(slots=slots,
                   catalog=dict(profile=item.model_dump(exclude={'baseUrl'}),policy=video_providers.policy(root,base).model_dump()))
        return cfg
    return build_relay(root/'isolated-service',settings,lambda kind:store.get(kind+'-model-api-key'),transport,local_studio=True)
