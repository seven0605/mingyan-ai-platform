"""Project-scoped, reversible history of adopted storyboards. No model calls."""
import hashlib
import json
from uuid import uuid4
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

COLUMNS=('project_id','episode_number','model','target_model','aspect_ratio','fps','total_seconds','payload','screenplay_updated_at','updated_at')


def board_version(row):
    # Timestamps alone cannot distinguish two writes from a restored snapshot.
    values = [row[k] if k in row.keys() else None for k in COLUMNS]
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def protect_candidate(connection, project_id, episodes):
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='director_board_runs'").fetchone():
        return
    row = connection.execute("SELECT payload FROM director_board_runs WHERE project_id=?", (project_id,)).fetchone()
    if not row:
        return
    state = json.loads(row[0])
    reserved = set(state["plan"]["episodes"]) - set(state.get("adopted", []))
    blocked = sorted(reserved.intersection(episodes))
    if blocked:
        numbers = "、".join(map(str, blocked))
        raise HTTPException(409, f"第 {numbers} 集尚有候选版。为保留续做进度，请先处理候选版，再编辑或恢复这些集。")


def initialize_storyboard_revisions(connection):
    connection.execute('''CREATE TABLE IF NOT EXISTS storyboard_revisions (
        id TEXT PRIMARY KEY,project_id TEXT NOT NULL,screenplay_updated_at TEXT NOT NULL,
        label TEXT NOT NULL,payload TEXT NOT NULL,created_at TEXT NOT NULL)''')


class RevisionRequest(BaseModel):
    screenplayUpdatedAt: str
    storyboardUpdatedAt: str
    expectedBoardVersions: dict[int, str] | None = None


class RestoreRequest(RevisionRequest):
    # Never interpret a misspelled or invalid single-episode request as a request
    # to restore every episode from the snapshot.
    model_config = ConfigDict(extra="forbid")
    episodeNumber: int | None = Field(None, ge=1, strict=True)
    expectedRevisionVersion: str | None = None


def revision_version(saved):
    return hashlib.sha256(saved["payload"].encode()).hexdigest()


def snapshot(saved):
    """An absent board is meaningful only inside an explicitly recorded scope."""
    try:
        payload = json.loads(saved["payload"])
        rows = payload["rows"]
        numbers = [r["episode_number"] for r in rows]
        scope = payload.get("scope", numbers)
        if (not isinstance(scope, list) or not scope or any(type(n) is not int or n <= 0 for n in scope)
                or len(set(scope)) != len(scope) or len(set(numbers)) != len(rows)
                or not set(numbers) <= set(scope)
                or any(r["project_id"] != saved["project_id"] or not set(COLUMNS) <= r.keys()
                       or type(r["episode_number"]) is not int for r in rows)):
            raise ValueError
        contents = [json.loads(row["payload"]) for row in rows]
        if any(b["episodeNumber"] != r["episode_number"] or not isinstance(b["groups"], list)
               or not b["groups"] for b,r in zip(contents,rows)):
            raise ValueError
        return scope, dict(zip(numbers, rows)), "scope" in payload, sum(len(b["groups"]) for b in contents)
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(409, "历史记录不完整，已保留原记录，不能恢复。") from exc


def register_storyboard_revisions(app,database_path,connect,list_boards,stamp,asset_idle,read_board):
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

    def archive(connection,project_id,script,rows,label,scope=None):
        revision=str(uuid4())
        payload={'rows':[dict(r) for r in rows if scope is None or r['episode_number'] in scope]}
        if scope is not None:
            payload['scope']=scope
        connection.execute('INSERT INTO storyboard_revisions VALUES(?,?,?,?,?,?)',(revision,project_id,script['updated_at'],label,json.dumps(payload,ensure_ascii=False),stamp()))
        return revision

    def rebind_assets(connection,project_id,script_version,version,*,before):
        # Never promote stale assets when adopting new shots. When undo removes
        # the latest episode an older, coincidentally matching stamp may reappear.
        previous = max((r["updated_at"] for r in before if r["screenplay_updated_at"]==script_version),
                       default=None)
        connection.execute("""UPDATE project_assets SET storyboard_updated_at =
            CASE WHEN storyboard_updated_at IS ? THEN ?
                 WHEN storyboard_updated_at IS ? THEN '' ELSE storyboard_updated_at END
            WHERE project_id=? AND screenplay_updated_at=?""",
            (previous,version,version,project_id,script_version))

    def lookup(connection, project_id, revision_id):
        saved = connection.execute(
            "SELECT * FROM storyboard_revisions WHERE project_id=? AND id=?", (project_id, revision_id)
        ).fetchone()
        if not saved:
            raise HTTPException(404, "本项目分镜版本不存在")
        return saved

    def read_snapshot(row):
        try:
            board = read_board(row)
        except (ValueError, TypeError, KeyError) as exc:
            raise HTTPException(409, "历史分镜格式无法读取，原记录已保留。") from exc
        if board.directorSkill:
            board.directorSkill = {k:v for k,v in board.directorSkill.items()
                                   if k in ("name","builtin","id","version")}
        return board

    route = "/api/projects/{project_id}/storyboards/revisions"

    @app.get(route)
    def revisions(project_id:str):
        with connect(database_path) as connection:
            if not connection.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                raise HTTPException(404, "项目不存在")
            history = []
            for saved in connection.execute(
                    "SELECT * FROM storyboard_revisions WHERE project_id=? ORDER BY created_at DESC,id DESC", (project_id,)):
                info = dict(id=saved["id"],label=saved["label"],createdAt=saved["created_at"],
                            screenplayUpdatedAt=saved["screenplay_updated_at"],revisionVersion=revision_version(saved))
                try:
                    scope, by_number, _, count = snapshot(saved)
                except HTTPException:
                    history.append(dict(**info, episodes=[], episodeCount=0, groupCount=0, emptyEpisodes=[],
                                        incompatibleEpisodes=[], unreadable=True))
                    continue
                history.append(dict(**info, episodes=scope, episodeCount=len(scope), groupCount=count,
                    emptyEpisodes=[n for n in scope if n not in by_number],
                    incompatibleEpisodes=[n for n,r in by_number.items()
                                          if r["screenplay_updated_at"]!=saved["screenplay_updated_at"]]))
            return history

    @app.get(route+"/{revision_id}/episodes/{episode_number}")
    def preview(project_id:str, revision_id:str, episode_number:int):
        with connect(database_path) as connection:
            saved = lookup(connection,project_id,revision_id)
            scope, by_number, _, _ = snapshot(saved)
            if episode_number not in scope:
                raise HTTPException(404, "此版本不包含所选集")
            row = by_number.get(episode_number)
            return dict(revisionVersion=revision_version(saved),episodeNumber=episode_number,
                        board=read_snapshot(row) if row else None)

    @app.post(route+"/{revision_id}/restore")
    def restore(project_id:str, revision_id:str, request:RestoreRequest):
        single = request.episodeNumber
        if "episodeNumber" in request.model_fields_set and (
                single is None or not request.expectedRevisionVersion or request.expectedBoardVersions is None):
            raise HTTPException(422, "请核对单集版本和当前分镜后再恢复。")
        with connect(database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            script, rows = current(connection,project_id,request)
            if connection.execute("SELECT 1 FROM project_trash WHERE project_id=?", (project_id,)).fetchone():
                raise HTTPException(409, "项目已移至回收站，不能恢复分镜。")
            saved = lookup(connection,project_id,revision_id)
            if request.expectedRevisionVersion is not None and request.expectedRevisionVersion != revision_version(saved):
                raise HTTPException(409, "历史版本已变化，请重新打开历史核对。")
            if saved["screenplay_updated_at"] != script["updated_at"]:
                raise HTTPException(409, "该版本属于另一版剧本，保留记录但不能覆盖当前剧本分镜")
            scope, by_number, explicit, _ = snapshot(saved)
            if single is not None and single not in scope:
                raise HTTPException(409, "此版本不包含所选集，未修改分镜。")
            affected = [single] if single is not None else scope
            if single is None and not explicit and set(scope)!={r["episode_number"] for r in rows}:
                raise HTTPException(409, "版本集数不同，未覆盖当前分镜")
            if not set(affected) <= {e["episodeNumber"] for e in json.loads(script["payload"])["episodes"]}:
                raise HTTPException(409, "剧本集数已变化，未覆盖当前分镜")
            protect_candidate(connection, project_id, affected)
            if request.expectedBoardVersions is not None:
                versions = {r["episode_number"]:board_version(r) for r in rows}
                if any(versions.get(n) != request.expectedBoardVersions.get(n) for n in affected):
                    raise HTTPException(409, "分镜内容已变化，请刷新后核对。未恢复任何分镜。")
            for n in affected:
                if n in by_number:
                    if by_number[n]["screenplay_updated_at"] != script["updated_at"]:
                        raise HTTPException(409, f"第 {n} 集属于另一版剧本，只可预览和复制。")
                    read_snapshot(by_number[n])
            # An undo of a single-episode restore must never touch its siblings.
            revision = archive(connection,project_id,script,rows,"切换历史版本前的版本",affected)
            version = stamp()
            for n in affected:
                if n not in by_number:
                    connection.execute("DELETE FROM project_storyboards WHERE project_id=? AND episode_number=?",
                                       (project_id,n))
                    continue
                row = dict(by_number[n], updated_at=version)
                connection.execute("INSERT OR REPLACE INTO project_storyboards (" + ",".join(COLUMNS)
                    + ") VALUES(" + ",".join("?" for _ in COLUMNS) + ")", tuple(row[k] for k in COLUMNS))
            latest = connection.execute(
                "SELECT MAX(updated_at) FROM project_storyboards WHERE project_id=? AND screenplay_updated_at=?",
                (project_id,script["updated_at"])).fetchone()[0]
            rebind_assets(connection,project_id,script["updated_at"],latest,before=rows)
            connection.execute("UPDATE projects SET updated_at=? WHERE id=?", (version,project_id))
        return dict(changed=True,backupRevisionId=revision,boards=list_boards(project_id))

    return current,archive,rebind_assets
