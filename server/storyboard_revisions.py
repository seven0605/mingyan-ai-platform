"""Project-scoped, reversible adoption of locally prepared storyboards. No model calls."""
import json
from uuid import uuid4
from fastapi import HTTPException
from pydantic import BaseModel

COLUMNS=('project_id','episode_number','model','target_model','aspect_ratio','fps','total_seconds','payload','screenplay_updated_at','updated_at')


def initialize_storyboard_revisions(connection):
    connection.execute('''CREATE TABLE IF NOT EXISTS storyboard_revisions (
        id TEXT PRIMARY KEY,project_id TEXT NOT NULL,screenplay_updated_at TEXT NOT NULL,
        label TEXT NOT NULL,payload TEXT NOT NULL,created_at TEXT NOT NULL)''')


class RevisionRequest(BaseModel):
    screenplayUpdatedAt: str
    storyboardUpdatedAt: str


def register_storyboard_revisions(app,database_path,connect,preview,list_boards,stamp,asset_idle):
    def current(connection,project_id,request):
        script=connection.execute('SELECT * FROM project_screenplays WHERE project_id=?',(project_id,)).fetchone()
        if not script or script['status']!='approved' or script['updated_at']!=request.screenplayUpdatedAt:raise HTTPException(409,'已采用剧本已变化，请刷新后重试')
        source=connection.execute('SELECT updated_at FROM project_sources WHERE project_id=?',(project_id,)).fetchone()
        plan=connection.execute('SELECT updated_at FROM project_script_plans WHERE project_id=?',(project_id,)).fetchone()
        if not source or not plan or source['updated_at']!=script['source_updated_at'] or plan['updated_at']!=script['plan_updated_at']:raise HTTPException(409,'原文或剧本策划已变化，请先核对已采用剧本')
        rows=connection.execute('SELECT * FROM project_storyboards WHERE project_id=? ORDER BY episode_number',(project_id,)).fetchall()
        version=max((r['updated_at'] for r in rows),default='')
        if version!=request.storyboardUpdatedAt:raise HTTPException(409,'分镜已被修改，请刷新；未覆盖任何版本')
        if connection.execute("SELECT 1 FROM video_generation_jobs WHERE project_id=? AND status IN ('queued','running') LIMIT 1",(project_id,)).fetchone():raise HTTPException(409,'本项目有视频正在制作，结束后再切换分镜')
        asset_idle(connection,project_id)
        return script,rows

    def archive(connection,project_id,script,rows,label):
        revision=str(uuid4());payload={'rows':[dict(r) for r in rows]}
        connection.execute('INSERT INTO storyboard_revisions VALUES(?,?,?,?,?,?)',(revision,project_id,script['updated_at'],label,json.dumps(payload,ensure_ascii=False),stamp()))
        return revision

    def rebind_assets(connection,project_id,script_version,version):
        # Re-segmentation preserves the approved screenplay and scene/asset identities.
        # Preserve every asset payload, primary image and confirmation unchanged.
        connection.execute('UPDATE project_assets SET storyboard_updated_at=? WHERE project_id=? AND screenplay_updated_at=?',(version,project_id,script_version))

    @app.get('/api/projects/{project_id}/storyboards/revisions')
    def revisions(project_id:str):
        with connect(database_path) as connection:
            if not connection.execute('SELECT 1 FROM projects WHERE id=?',(project_id,)).fetchone():raise HTTPException(404,'项目不存在')
            return [dict(id=r['id'],label=r['label'],createdAt=r['created_at'],episodeCount=len(json.loads(r['payload'])['rows']),groupCount=sum(len(json.loads(x['payload'])['groups']) for x in json.loads(r['payload'])['rows'])) for r in connection.execute('SELECT * FROM storyboard_revisions WHERE project_id=? ORDER BY created_at DESC,id DESC',(project_id,))]

    @app.post('/api/projects/{project_id}/storyboards/adopt-semantic')
    def adopt(project_id:str,request:RevisionRequest):
        candidate=preview(project_id)
        if candidate['screenplayUpdatedAt']!=request.screenplayUpdatedAt:raise HTTPException(409,'剧本版本已变化')
        with connect(database_path) as connection:
            formats={r['episode_number']:r['aspect_ratio'] for r in connection.execute('SELECT episode_number,aspect_ratio FROM project_storyboards WHERE project_id=?',(project_id,))}
        variants={candidate['aspectRatio']:candidate}
        for ratio in set(formats.values()):
            if ratio not in variants:variants[ratio]=preview(project_id,aspectRatio=ratio)
        prepared=[next(b for b in variants[formats.get(board.episodeNumber,candidate['aspectRatio'])]['boards'] if b.episodeNumber==board.episodeNumber) for board in candidate['boards']]
        with connect(database_path) as connection:
            connection.execute('BEGIN IMMEDIATE');script,rows=current(connection,project_id,request)
            old={r['episode_number']:json.loads(r['payload']) for r in rows}
            if all(old.get(b.episodeNumber)==b.model_dump() for b in prepared):return dict(changed=False,boards=list_boards(project_id))
            revision=archive(connection,project_id,script,rows,'采用新分段前的版本');version=stamp();existing={r['episode_number']:r for r in rows}
            for board in prepared:
                prior=existing.get(board.episodeNumber)
                values=(project_id,board.episodeNumber,'local-screenplay-compiler-v2',prior['target_model'] if prior else '',prior['aspect_ratio'] if prior else candidate['aspectRatio'],prior['fps'] if prior else 24,sum(g.durationSeconds for g in board.groups),board.model_dump_json(),script['updated_at'],version)
                connection.execute('INSERT OR REPLACE INTO project_storyboards ('+','.join(COLUMNS)+') VALUES('+','.join('?' for _ in COLUMNS)+')',values)
            rebind_assets(connection,project_id,script['updated_at'],version)
        return dict(changed=True,backupRevisionId=revision,boards=list_boards(project_id))

    @app.post('/api/projects/{project_id}/storyboards/revisions/{revision_id}/restore')
    def restore(project_id:str,revision_id:str,request:RevisionRequest):
        with connect(database_path) as connection:
            connection.execute('BEGIN IMMEDIATE');script,rows=current(connection,project_id,request)
            saved=connection.execute('SELECT * FROM storyboard_revisions WHERE project_id=? AND id=?',(project_id,revision_id)).fetchone()
            if not saved:raise HTTPException(404,'本项目分镜版本不存在')
            if saved['screenplay_updated_at']!=script['updated_at']:raise HTTPException(409,'该版本属于另一版剧本，保留记录但不能覆盖当前剧本分镜')
            archived=json.loads(saved['payload'])['rows']
            if {r['episode_number'] for r in archived}!={r['episode_number'] for r in rows}:raise HTTPException(409,'版本集数不同，未覆盖当前分镜')
            revision=archive(connection,project_id,script,rows,'切换历史版本前的版本');version=stamp()
            for row in archived:
                row['updated_at']=version
                connection.execute('INSERT OR REPLACE INTO project_storyboards ('+','.join(COLUMNS)+') VALUES('+','.join('?' for _ in COLUMNS)+')',tuple(row[k] for k in COLUMNS))
            rebind_assets(connection,project_id,script['updated_at'],version)
        return dict(changed=True,backupRevisionId=revision,boards=list_boards(project_id))
