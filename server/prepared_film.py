"""Project-local, user-authored shot lists. No script, prompt or artwork generation."""
import hashlib
import io
import httpx
import tempfile
from urllib.parse import quote
import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import BackgroundTasks, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from server import video_providers as providers
from server import canvas_models, happywan, production, hosted_assets, project_media
from server.local_export import inspect_clip, request_auto_export


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Voice(Strict):
    name: str = Field(min_length=1,max_length=80)
    file: str
    image: str | None = None


class Clip(Strict):
    title: str = Field(min_length=1,max_length=120)
    seconds: int = Field(ge=1,le=45)
    prompt: str = Field(min_length=1,max_length=25000)
    images: list[str] = Field(max_length=50)
    speakers: list[str] = Field(default_factory=list,max_length=10)
    video: str | None = None
    hold: bool = False
    prior: list[str] = Field(default_factory=list,max_length=8)


class Package(Strict):
    ratio: Literal['16:9','9:16']
    voices: list[Voice] = Field(default_factory=list,max_length=200)
    clips: list[Clip] = Field(min_length=1,max_length=500)


class Launch(Strict):
    revision: str
    expectedFen: int
    acceptCharges: Literal[True]


class Revise(Strict):
    revision: str
    index: int = Field(ge=0)
    prompt: str | None = Field(default=None,min_length=1,max_length=25000)
    slot: int | None = Field(default=None,ge=0)
    image: str | None = None
    speaker: str | None = None
    audio: str | None = None



def require(ok,detail):
    if not ok:
        raise HTTPException(409,detail)


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS prepared_films(
        project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
        payload TEXT NOT NULL,batch_id TEXT UNIQUE)""")


def check(pack,available):
    voices={v.name:v for v in pack.voices}
    require(len(voices)==len(pack.voices),'角色声线重名')
    for v in pack.voices:
        require(v.name.strip() and v.file in available and available[v.file]['kind']=='audio','缺少角色音频')
        if v.image:
            require(v.image in available and available[v.image]['kind']=='image','缺少角色图')
    for i,c in enumerate(pack.clips,1):
        require(c.prompt.strip() and all(a in available and available[a]['kind']=='image' for a in c.images),f'第 {i} 段缺图或缺提示词')
        require(len(c.speakers)==len(set(c.speakers)) and all(a in voices for a in c.speakers),f'第 {i} 段发声人缺失或重复')
        if c.video:
            require(c.video in available and available[c.video]['kind']=='video' and not c.hold,f'第 {i} 段原片无效')
        for tag,count in [('图片',len(c.images)),('音频',len(c.speakers))]:
            ids={int(k) for k in re.findall('@'+tag+r'\s*([0-9]+)',c.prompt)}
            require(not ids or ids==set(range(1,count+1)),f'第 {i} 段 @{tag} 编号与实际文件不一致')
        require(not re.search(r'@视频\s*\d',c.prompt),'暂不支持视频作为参考')


def resolve(folder,info,*,cached=False):
    key=info['key']
    require(re.fullmatch(r'[0-9a-f]{64}\.(?:png|jpeg|webp|mp3|wav|mp4)',key),'素材编号错误')
    file=folder/key
    require(project_media.size(file,folder.parent) and project_media.matches(file,cached=cached),'本地素材缺失或内容已变化')
    return file


def add_media(folder,name,data,ratio):
    require(0<len(name)<=200 and '/' not in name and '\\' not in name and name not in ('.','..'),'只接受包内原始文件名')
    ext=Path(name).suffix.lower()
    if ext=='.mp4':
        require(12<len(data)<=512*1024**2 and data[4:8]==b'ftyp','无效 MP4')
        suffix,kind='mp4','video'
    else:
        require(0<len(data)<=12*1024**2,'单份图片或声音不能超过 12 MB')
        if ext=='.mp3':
            import base64
            canvas_models.decode_audio('data:audio/mpeg;base64,'+base64.b64encode(data).decode())
            suffix,kind='mp3','audio'
        elif ext=='.wav':
            import wave
            try:
                with wave.open(io.BytesIO(data)) as f:
                    require(f.getnframes()>0 and f.getnchannels()<=2,'无效 WAV')
            except (wave.Error,EOFError):
                raise HTTPException(422,'请使用 PCM WAV 或 MP3')
            suffix,kind='wav','audio'
        else:
            suffix=canvas_models.image_type(data)
            require(suffix and ext in ('.png','.jpg','.jpeg','.webp'),'仅支持 PNG、JPEG、WebP、MP3、WAV 和 MP4')
            kind='image'
    key=hashlib.sha256(data).hexdigest()+'.'+suffix
    dest=folder/key
    if not dest.exists():
        with dest.open('xb') as stream:
            stream.write(data)
    result=dict(kind=kind,key=key)
    if kind=='video':
        meta=inspect_clip(dest)
        w,h=meta['size']
        require(abs(w/h-(16/9 if ratio=='16:9' else 9/16))<.02,'原片画幅与本批不一致')
        result['duration']=meta['duration']
    return result


def parse_package(source,folder):
    try:
        with zipfile.ZipFile(source) as z:
            entries=z.infolist()
            names={e.filename for e in entries}
            require(len(entries)<=3000 and len(entries)==len(names) and 'film.json' in names
                    and z.getinfo('film.json').file_size<=16*1024**2,'ZIP 根目录需有唯一的 film.json')
            pack=Package.model_validate_json(z.read('film.json'))
            wanted=set()
            for v in pack.voices:
                wanted.add(v.file)
                if v.image:wanted.add(v.image)
            for c in pack.clips:
                wanted.update(c.images)
                if c.video:wanted.add(c.video)
            require(wanted<=names and sum(e.file_size for e in entries)<=1024**3,'素材不全或解压超过 1 GB')
            media={}
            for name in sorted(wanted):
                limit=512 if name.lower().endswith('.mp4') else 12
                require(z.getinfo(name).file_size<=limit*1024**2,'素材文件过大')
                media[name]=add_media(folder,name,z.read(name),pack.ratio)
            check(pack,media)
            for c in pack.clips:
                if c.video:require(abs(media[c.video]['duration']-c.seconds)<.5,c.title+' 原片时长不匹配')
            return dict(pack=pack.model_dump(),media=media)
    except (ValidationError,ValueError,KeyError,RuntimeError,zipfile.BadZipFile,NotImplementedError) as exc:
        raise HTTPException(422,'分镜包格式或素材无效，请检查 film.json、文件类型及文件名') from exc


def compile_clip(c,voices,media):
    refs=[]
    for name in [*c.images,*(voices[s].file for s in c.speakers)]:
        f=media[name]
        refs.append(dict(logicalId=f['key'],assetId=f['key'],imageId=f['key'],name=name,
                         role='prepared',kind=f['kind']))
    prompt=c.prompt
    if c.speakers and not re.search(r'@音频\s*\d',prompt):
        prompt+='\n\n【参考音频绑定】'+'；'.join(f'@音频{i} 仅对应{s}' for i,s in enumerate(c.speakers,1))
        prompt+='。只参考各自音色，不复述样音。严格按原稿台词和时序发声。'
    return prompt,refs


class Reissue(BaseModel):
    batch: str
    confirmedRefunds: dict[str, str] = Field(min_length=1, max_length=100)
    expectedFen: int = Field(ge=1, strict=True)
    acceptCharges: Literal[True]


def receipt_hash(task):
    return hashlib.sha256(task.encode()).hexdigest() if task else ""


def register(app,path,root,connect,now,settings,backend,run,credentials,transport,*,library_only=True):
    route='/api/projects/{pid}/film/prepared'
    def folder(pid):
        return root/'generated'/pid/'prepared'

    def load(db,pid):
        require(db.execute('SELECT 1 FROM projects WHERE id=?',(pid,)).fetchone(),'项目不存在')
        row=db.execute('SELECT payload,batch_id FROM prepared_films WHERE project_id=?',(pid,)).fetchone()
        return (json.loads(row[0]),row[1]) if row else (None,None)

    def snapshot(db,pid):
        data,bid=load(db,pid)
        if not data:return None
        model=db.execute("SELECT base_url,model FROM model_settings WHERE kind='video'").fetchone()
        profile=happywan.selected(root,*model) if model else None
        pack=Package.model_validate(data['pack'])
        check(pack,data['media'])
        todo=[c for c in pack.clips if not c.video and not c.hold]
        price=sum(profile.price(c.seconds) for c in todo) if profile else 0
        revision=hashlib.sha256(json.dumps([data,bid,profile.model_dump() if profile else None],sort_keys=True).encode()).hexdigest()
        jobs={r[0]:dict(status=r[1],url=r[2],error=r[3],receipt=bool(r[4]),pending=bool(r[5]),
            estimateFen=r[6], attempts=r[7], receiptHash=receipt_hash(r[4])) for r in db.execute(
            """SELECT j.plan_item_id,j.status,j.result_url,j.error,j.provider_task_id,r.pending,r.estimate_fen,r.attempts
               FROM video_generation_jobs j LEFT JOIN api_video_requests r ON r.job_id=j.id
               WHERE j.project_id=? AND j.batch_id=?""",(pid,bid))}
        return dict(**data,libraryOnly=library_only or hosted_assets.enabled(root),batch=bid,jobs=jobs,revision=revision,expectedFen=price,model=profile.model if profile else '',
                    seconds=sum(c.seconds for c in todo),count=len(todo))

    @app.get(route)
    def get(pid:str):
        with connect(path) as db:return snapshot(db,pid)

    @app.get(route+'/media/{key}')
    def media_file(pid:str,key:str):
        with connect(path) as db:
            data,_=load(db,pid)
            require(data and any(v['key']==key for v in data['media'].values()),'素材不属于当前项目')
        return FileResponse(resolve(folder(pid),{'key':key},cached=True))

    def editable(db,pid,revision):
        db.execute('BEGIN IMMEDIATE')
        result=snapshot(db,pid)
        require(result and not result['batch'] and result['revision']==revision,'制作已启动或版本已改变，请刷新')
        return dict(pack=result['pack'],media=result['media'])

    def require_empty_project(db, pid):
        require(not load(db,pid)[0], '本项目已导入')
        for table in ('project_sources','video_generation_jobs','project_assets','project_storyboards','film_runs'):
            require(not db.execute(f'SELECT 1 FROM {table} WHERE project_id=? LIMIT 1',(pid,)).fetchone(),
                    '请在空项目中导入')

    def publish_package(pid, staged, data):
        with connect(path) as db:
            db.execute('BEGIN IMMEDIATE')
            require_empty_project(db, pid)
            db.execute('INSERT INTO prepared_films(project_id,payload) VALUES(?,?)',(pid,json.dumps(data,ensure_ascii=False)))
            result = snapshot(db,pid)
            destination = folder(pid)
            require(project_media.safe_folder(destination, creating=True), '请检查项目素材目录')
            destination.parent.mkdir(parents=True,exist_ok=True)
            if not destination.exists():
                staged.rename(destination)
            else:
                # Old failed imports may have left files here. Keep existing
                # content, but only reuse a file when its actual digest matches.
                for file in staged.iterdir():
                    target = destination/file.name
                    if target.exists() or target.is_symlink():
                        require(project_media.size(target, destination.parent), '请检查项目素材文件')
                        with target.open('rb') as stream:
                            require(hashlib.file_digest(stream,'sha256').hexdigest()==file.stem,
                                    '本机同名素材内容不符，请检查项目素材目录')
                    else:
                        file.rename(target)
            return result

    @app.post(route+'/import')
    async def ingest(pid:str,request:Request):
        require(request.headers.get('content-type')=='application/zip' and 0<int(request.headers.get('content-length',0))<=1024**3,'请选择小于 1 GB 的分镜 ZIP')
        with connect(path) as db:
            require_empty_project(db,pid)
        from starlette.concurrency import run_in_threadpool
        # Validate outside generated/ so rejected packages never appear in
        # project media or in the next cross-device snapshot.
        with tempfile.TemporaryDirectory(prefix=".prepared-",dir=root) as workspace:
            staged = Path(workspace)/"media"
            staged.mkdir()
            with tempfile.TemporaryFile() as tmp:
                async for chunk in request.stream():
                    require(tmp.tell()+len(chunk)<=1024**3,'文件过大')
                    tmp.write(chunk)
                data=await run_in_threadpool(parse_package,tmp,staged)
            for c in data['pack']['clips']:
                if c['prior']:
                    require(not c['video'] and all(re.fullmatch('[a-f0-9]{64}',k) for k in c['prior']),'原单关联无效')
                    c['hold']=True
                else:require(not c['hold'],'缺少待核对原单')
            return await run_in_threadpool(publish_package,pid,staged,data)

    @app.patch(route)
    def revise(pid:str,req:Revise):
        with connect(path) as db:
            data=editable(db,pid,req.revision)
            pack=Package.model_validate(data['pack'])
            require(req.index<len(pack.clips),'段号不存在')
            c=pack.clips[req.index]
            require(not c.video,'原片已保留')
            if req.prompt is not None:c.prompt=req.prompt
            if req.image is not None:
                require(req.slot is not None and req.slot<len(c.images),'图片编号不存在')
                c.images[req.slot]=req.image
            if req.speaker is not None:
                require(req.speaker in c.speakers and req.audio,'声音编号不存在')
                for v in pack.voices:
                    if v.name==req.speaker:v.file=req.audio

            check(pack,data['media'])
            data['pack']=pack.model_dump()
            db.execute('UPDATE prepared_films SET payload=? WHERE project_id=?',(json.dumps(data,ensure_ascii=False),pid))
            return snapshot(db,pid)

    @app.post(route+'/media')
    async def upload(pid:str,request:Request,revision:str,name:str):
        require(request.headers.get('content-type')=='application/octet-stream' and 0<int(request.headers.get('content-length',0))<=12*1024**2,'单份素材限 12 MB')
        raw=await request.body()
        with connect(path) as db:
            data=editable(db,pid,revision)
            require(name not in data['media'] and not name.lower().endswith('.mp4'),'请使用不同文件名的图片或音频')
            data['media'][name]=add_media(folder(pid),name,raw,data['pack']['ratio'])
            db.execute('UPDATE prepared_films SET payload=? WHERE project_id=?',(json.dumps(data,ensure_ascii=False),pid))
            return snapshot(db,pid)

    @app.post(route+'/check')
    def reconcile(pid:str,req:Revise):
        with connect(path) as db:
            data=editable(db,pid,req.revision)
            clips=data['pack']['clips']
            require(req.index<len(clips) and clips[req.index]['hold'],'没有待核对的画布任务')
            c=clips[req.index]
            receipts=[]
            for key in c['prior']:
                row=db.execute("SELECT state,receipt FROM canvas_model_jobs WHERE id=? AND kind='video'",(key,)).fetchone()
                require(row and row[0] in ('done','check') and row[1] and row[1] not in ('.','..'),'画布任务仍在处理或没有可靠回执')
                receipts.append(quote(row[1],safe=''))
        config,secret=credentials()
        base=config.baseUrl.rstrip('/')+'/videos/'
        headers={'Authorization':'Bearer '+secret}
        try:
            with httpx.Client(transport=transport,timeout=100,follow_redirects=False) as client:
                done=None
                for rid in receipts:
                    res=client.get(base+rid,headers=headers)
                    res.raise_for_status()
                    status=res.json()
                    state=str(status.get('status') or status.get('state')).lower()
                    require(state in ('completed','failed','cancelled','canceled','error'),'旧订单尚未结束，未重新提交')
                    if state=='completed':done=rid
                if done:
                    with tempfile.TemporaryDirectory() as tmp:
                        file=Path(tmp)/'result.mp4'
                        client.follow_redirects=True
                        production.download(client,base+done+'/content',headers,file,metered=True)
                        name=str(uuid4())+'.mp4'
                        info=add_media(folder(pid),name,file.read_bytes(),data['pack']['ratio'])
                        require(abs(info['duration']-c['seconds'])<.5,'旧单时长不匹配')
                        data['media'][name]=info
                        c['video']=name
        except (httpx.HTTPError,ValueError,OSError,AttributeError):
            raise HTTPException(409,'未能查清原单，已保留并禁止重发')
        c['hold']=False
        with connect(path) as db:
            editable(db,pid,req.revision)
            db.execute('UPDATE prepared_films SET payload=? WHERE project_id=?',(json.dumps(data,ensure_ascii=False),pid))
            return snapshot(db,pid)

    @app.post(route+'/reissue')
    def reissue(pid:str,req:Reissue,background:BackgroundTasks):
        current=settings()
        require(backend().activeBackend=='api' and current.configured, '当前视频服务尚未就绪，请联系管理员。')
        profile=happywan.selected(root,current.baseUrl,current.model)
        require(profile and (hosted_assets.enabled(root) or providers.automatic(root,current.baseUrl)), '请检查视频模型和素材库设置')
        with connect(path) as db:
            db.execute('BEGIN IMMEDIATE')
            data,bid=load(db,pid)
            require(bid and bid==req.batch,'制作批次已变化')
            status=production.progress(db,pid)
            require(status and status['batchId']==bid and not status['active'] and not status['unknown'],
                    '请先等待本批结束并核对所有回执')
            require(not db.execute('SELECT 1 FROM video_batch_holds WHERE batch_id=?',(bid,)).fetchone(),'本批已暂停')
            jobs=[]
            total=0
            for item,old in req.confirmedRefunds.items():
                row=db.execute("""SELECT j.*,r.profile,r.estimate_fen FROM video_generation_jobs j
                    JOIN api_video_requests r ON j.id=r.job_id WHERE j.project_id=? AND j.batch_id=?
                    AND j.plan_item_id=? AND j.status='failed' AND j.backend='api' AND j.provider_task_id!=''
                    AND r.attempts=1 AND r.pending=0""",(pid,bid,item)).fetchone()
                require(row and receipt_hash(row['provider_task_id'])==old,'原单不符或已补交')
                production.assert_known(db,pid,{item})
                require(profile==happywan.Profile.model_validate_json(row['profile']) and
                        profile.price(row['seconds'])==row['estimate_fen'],'原单模型或报价已变化')
                total+=row['estimate_fen']
                jobs.append(row)
            require(total==req.expectedFen, '补交费用已变化')
            db.execute("""CREATE TABLE IF NOT EXISTS prepared_reissues(
                job_id TEXT PRIMARY KEY REFERENCES video_generation_jobs(id) ON DELETE CASCADE,
                previous_receipt TEXT NOT NULL, previous_error TEXT, confirmed_fen INTEGER, stamp TEXT)""")
            for row in jobs:
                db.execute('INSERT INTO prepared_reissues VALUES(?,?,?,?,?)',
                    (row['id'],row['provider_task_id'],row['error'],row['estimate_fen'],now()))
                db.execute('UPDATE api_video_requests SET attempts=attempts+1 WHERE job_id=?',(row['id'],))
                db.execute("""UPDATE video_generation_jobs SET status='queued',provider_task_id='',error='',
                    result_url='',cost=NULL,attempt_count=attempt_count+1,updated_at=? WHERE id=?""",(now(),row['id']))
            result=snapshot(db,pid)
        background.add_task(run,bid)
        return result

    @app.post(route+'/start')
    def start(pid:str,req:Launch,background:BackgroundTasks):
        current=settings()
        require(backend().activeBackend=='api' and current.configured,'当前视频服务尚未就绪，请联系管理员。')
        profile=happywan.selected(root,current.baseUrl,current.model)
        require(profile,'视频报价尚未配置，请联系管理员。')
        bid=str(uuid4())
        with connect(path) as db:
            data=editable(db,pid,req.revision)
            pack=Package.model_validate(data['pack'])
            require(not any(c.hold for c in pack.clips),'有待核对的旧单，已阻止重复扣费')
            todo=[c for c in pack.clips if not c.video]
            price=sum(profile.price(c.seconds) for c in todo)
            require(price==req.expectedFen and snapshot(db,pid)['model']==profile.model,'模型或报价变化')
            require(all(profile.minSeconds<=c.seconds<=profile.maxSeconds and len(c.images)<=profile.maxImages for c in todo),'请核对模型时长和图片数量限制')
            if todo and (library_only or hosted_assets.enabled(root)) and not providers.automatic(root,current.baseUrl):
                try:
                    hosted_assets.policy(root,current.baseUrl)
                    names={n for c in todo for n in c.images}
                    names.update(v.file for v in pack.voices if any(v.name in c.speakers for c in todo))
                    _,missing=hosted_assets.inventory(root,pid,{n:resolve(folder(pid),data['media'][n]) for n in names})
                    require(not missing, f'素材库还需绑定 {len(missing)} 项，本次未提交')
                except (OSError, ValueError, RuntimeError, KeyError):
                    raise HTTPException(409,'平台素材库尚未就绪，请联系管理员。未提交生成任务。')
            if todo:
                try:
                    providers.check(providers.policy(root,current.baseUrl),[],any(c.speakers for c in todo))
                except ValueError as exc:
                    raise HTTPException(409,str(exc)) from None
            production.register(db,pid,bid,now())
            voices={v.name:v for v in pack.voices}
            for i,c in enumerate(pack.clips,1):
                jid=str(uuid4())
                prompt,refs=compile_clip(c,voices,data['media'])
                url=''
                if c.video:
                    src=resolve(folder(pid),data['media'][c.video])
                    dest=root/'generated'/pid/'videos'/(jid+'.mp4')
                    require(project_media.safe_folder(dest.parent, creating=True), '请检查项目视频目录')
                    dest.parent.mkdir(exist_ok=True)
                    shutil.copyfile(src,dest)
                    url=f'/api/projects/{pid}/videos/{jid}/content'
                else:
                    for ref in refs:resolve(folder(pid),dict(key=ref['logicalId']))
                    require(len(prompt)<=25000,'完整提示词过长')
                    db.execute('INSERT INTO api_video_requests(job_id,profile,estimate_fen) VALUES(?,?,?)',
                               (jid,profile.model_dump_json(),profile.price(c.seconds)))
                db.execute("""INSERT INTO video_generation_jobs(id,project_id,batch_id,plan_item_id,title,prompt,seconds,
                    aspect_ratio,reference_assets,model,backend,status,result_url,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,'api',?,?,?,?)""",
                    (jid,pid,bid,f'e1-g{i}',c.title,prompt,c.seconds,pack.ratio,json.dumps(refs,ensure_ascii=False),
                     '本地原片' if url else current.model,'completed' if url else 'queued',url,now(),now()))
            db.execute('UPDATE prepared_films SET batch_id=? WHERE project_id=?',(bid,pid))
            db.execute("UPDATE projects SET stage='video',updated_at=? WHERE id=?",(now(),pid))
            request_auto_export(db,pid,bid,now)
        background.add_task(run,bid)
        return get(pid)
