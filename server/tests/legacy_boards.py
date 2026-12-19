"""Seed historical board formats in isolated tests only. Never registered by the desktop app."""
from typing import Literal
import json

from fastapi import HTTPException
from pydantic import BaseModel, Field

from server.app import (ScreenplayPayload, StoryboardGroup, StoryboardPayload, StoryboardOut,
    connect, utc_now, row_to_storyboard, storyboard_group_blueprints, validate_storyboard_structure,
    compile_storyboard_group_prompt, SEMANTIC_VERSION, assert_asset_automation_idle, create_app)
from server.storyboard_revisions import COLUMNS, RevisionRequest


def create_fixture_app(**kwargs):
    return create_app(**kwargs, storyboard_extensions=register_legacy_boards)


def compile_quick_groups(episode, blueprints, *, aspect_ratio):
    scenes = {scene['index']: scene for scene in episode['scenes']}
    groups = []
    scene_starts = {}
    cursor = 0
    for scene in episode['scenes']:
        scene_starts[scene['index']] = cursor
        cursor += scene['estimatedSeconds']
    for blueprint in blueprints:
        scene = scenes[blueprint['sceneIndex']]
        start = blueprint['startSeconds'] - scene_starts[scene['index']]
        end = start + blueprint['durationSeconds']
        segments, dialogue = [], []
        beat_cursor = 0
        for beat in scene['beats']:
            duration = beat['estimatedSeconds']
            left, right = max(start, beat_cursor), min(end, beat_cursor + duration)
            if left < right:
                # Identical integer boundaries on adjacent groups ensure every
                # original character is included exactly once, in original order.
                voiced = beat['kind'] in ('dialogue', 'voiceover')
                text = (beat['text'][int((left - beat_cursor) * len(beat['text']) / duration):
                                    int((right - beat_cursor) * len(beat['text']) / duration)] if voiced else
                        beat['text'] if left == beat_cursor else '延续本节拍已经开始的动作，不重新开始。')
                line = f"{beat['speaker'] or '旁白'}：{text}" if voiced and text else ''
                if line:
                    dialogue.append(line)
                action = ('画面只保留本场出镜人物和环境，画外音不增加出镜人物，也不驱动画面人物对口型。'
                          if beat['kind'] == 'voiceover' else
                          f"{beat['speaker'] or '旁白'}的台词按当前时间段呈现，人物动作承接上一段。"
                          if voiced else text or '延续本节拍已经开始的动作，不重新开始。')
                segments.append(dict(startSeconds=left - start, endSeconds=right - start,
                    camera='稳定中近景，保持本场摄影机所在侧与视线方向。',
                    action=action, motionVisual='按剧本动作自然衔接，避免突然跳位。',
                    expression='依据本段动作和台词表演，不添加新的剧情反应。',
                    environment=scene['heading'], effects='无额外特效。',
                    sound=line or '当前场景环境声及动作音效，无背景音乐。'))
            beat_cursor += duration
        if 'sourceUnits' in blueprint:
            segments=[];dialogue=[]
            for unit in blueprint['sourceUnits']:
                voiced=unit['kind'] in ('dialogue','voiceover')
                line=f"{unit['speaker'] or '旁白'}：{unit['text']}" if voiced else ''
                if line:dialogue.append(line)
                action=('画外音不增加出镜人物，不驱动画面人物对口型。' if unit['kind']=='voiceover' else
                        f"{unit['speaker']}按完整台词表达，动作与切镜由当前导演模板编排。" if voiced else
                        '延续已经开始的动作，不重新开始；动作原句仅供识别：'+unit['text'] if unit['continuation'] else unit['text'])
                segments.append(dict(startSeconds=unit['startSeconds'],endSeconds=unit['endSeconds'],
                    camera='按本段观察目标选择景别，保持同场轴线。',action=action,
                    motionVisual='沿用当前动作相位和持物关系。',expression='依据原剧本已有信息表演。',
                    environment=scene['heading'],effects='无额外特效。',sound=line or '原场景环境声与动作拟音。'))
        if not segments:
            raise ValueError('剧本节拍未覆盖场次时间轴，不能快速拆镜')
        same_scene = bool(groups and groups[-1]['sceneIndex'] == scene['index'])
        continuity = ('承接上一镜末尾动作、人物位置、服装、持物和视线，动作不得重新开始。'
                      if same_scene else '按本场剧本建立场景与人物，场次切换不继承上一场空间站位。')
        group = {key: blueprint[key] for key in ('index', 'sceneIndex', 'startSeconds', 'endSeconds', 'durationSeconds')}
        group.update(purpose=scene['objective'], hookType='剧本节拍自然衔接',
            metadata=f"{scene['heading']} · 本地快捷拆镜草稿", sceneDescription=scene['heading'],
            firstFrameLock=continuity, segments=segments,
            qualityBase='人物身份、服装和场景外观以当前项目绑定资产为准。',
            visualStyle='沿用当前项目视觉标准及资产参考图。',
            subjects=blueprint.get('characters',scene['characters']) or ['场景环境'],
            spatialRelations='沿用剧本明确的空间关系；未指定的站位不作为已确认事实。',
            actionTimeline='\n'.join(f"{s['startSeconds']:g}—{s['endSeconds']:g}秒：{s['action']}" for s in segments),
            cameraLanguage='稳定机位、自然切换，保持同场轴线和屏幕方向。',
            emotionalTurn='依据当前节拍和台词推进，不增加剧情。', keyDialogue='\n'.join(dialogue),
            negativePrompt='无字幕、无水印、无背景音乐；不增加未出场人物；不重复上一镜台词和动作。',
            generationParams=f"{blueprint['durationSeconds']:g}秒，{aspect_ratio}，24fps", videoPrompt='')
        groups.append(group)
    return groups


class QuickStoryboardRequest(BaseModel):
    screenplayUpdatedAt: str
    targetModel: str = Field(default='', max_length=160)
    aspectRatio: Literal["16:9", "9:16"] = "16:9"


def register_legacy_boards(application, database_path, require_valid_published_scope, get_storyboards, revisions):
    app, list_boards, stamp = application, get_storyboards, utc_now
    current, archive, rebind_assets = revisions
    @application.get('/api/projects/{project_id}/storyboards/semantic-preview')
    def preview_semantic_storyboards(project_id: str, aspectRatio: Literal["16:9","9:16"] | None = None):
        require_valid_published_scope(project_id)
        with connect(database_path) as connection:
            row=connection.execute('SELECT * FROM project_screenplays WHERE project_id=?',(project_id,)).fetchone()
            if not row or row['status']!='approved':raise HTTPException(409,'请先采用剧本')
            asset=connection.execute('SELECT payload FROM project_assets WHERE project_id=?',(project_id,)).fetchone()
            prior=connection.execute('SELECT aspect_ratio FROM project_storyboards WHERE project_id=? ORDER BY episode_number LIMIT 1',(project_id,)).fetchone()
            ratio=aspectRatio or (prior['aspect_ratio'] if prior else '16:9')
            board_version=connection.execute('SELECT MAX(updated_at) FROM project_storyboards WHERE project_id=?',(project_id,)).fetchone()[0] or ''
        names={x['name'] for x in json.loads(asset['payload'])['items'] if x['kind']=='character'} if asset else set()
        screenplay=ScreenplayPayload.model_validate(json.loads(row['payload']));boards=[];missing=[]
        for episode in screenplay.episodes:
            try:
                bps=storyboard_group_blueprints(episode,semantic=True)
                groups=[StoryboardGroup.model_validate(g) for g in compile_quick_groups(episode.model_dump(),bps,aspect_ratio=ratio)]
                for group in groups:group.videoPrompt=compile_storyboard_group_prompt(group)
                board=StoryboardPayload(segmentationVersion=SEMANTIC_VERSION,episodeNumber=episode.episodeNumber,episodeTitle=episode.title,
                    styleBible='本地结构预览；导演模板将在实际提示词编译时应用。',groups=groups,continuityNotes=['保持原话、完整动作与自然句读。'])
                validate_storyboard_structure(board,episode,bps)
            except ValueError as error:raise HTTPException(422,f'第{episode.episodeNumber}集：{error}') from error
            boards.append(board)
            for subject in dict.fromkeys(name for group in groups for name in group.subjects):
                if subject not in names and subject not in ('场景环境','无','无人物'):missing.append(dict(episodeNumber=episode.episodeNumber,name=subject))
        return dict(screenplayUpdatedAt=row['updated_at'],storyboardUpdatedAt=board_version,segmentationVersion=SEMANTIC_VERSION,boards=boards,missingCharacters=missing,
                    persisted=False,paidCalls=0,aspectRatio=ratio)

    @application.post('/api/projects/{project_id}/storyboards/quick-build/all', response_model=list[StoryboardOut])
    def quick_build_storyboards(project_id: str, payload: QuickStoryboardRequest):
        require_valid_published_scope(project_id)
        with connect(database_path) as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute('SELECT * FROM project_screenplays WHERE project_id=?', (project_id,)).fetchone()
            source = connection.execute('SELECT updated_at FROM project_sources WHERE project_id=?', (project_id,)).fetchone()
            plan = connection.execute('SELECT updated_at FROM project_script_plans WHERE project_id=?', (project_id,)).fetchone()
            if (not row or row['status'] != 'approved' or not source or not plan
                or row['updated_at'] != payload.screenplayUpdatedAt
                or row['source_updated_at'] != source['updated_at'] or row['plan_updated_at'] != plan['updated_at']):
                raise HTTPException(409, '剧本版本已变化或尚未采用，请刷新当前剧本后继续')
            assert_asset_automation_idle(connection, project_id)
            screenplay = ScreenplayPayload.model_validate(json.loads(row['payload']))
            rows = connection.execute("SELECT * FROM project_storyboards WHERE project_id=?", (project_id,)).fetchall()
            existing = {saved["episode_number"]: saved["screenplay_updated_at"] for saved in rows}
            stale = [ep.episodeNumber for ep in screenplay.episodes
                     if ep.episodeNumber in existing and existing[ep.episodeNumber] != row["updated_at"]]
            if stale:
                _, archive, _ = revisions
                archive(connection, project_id, row, rows, "本地预拆分前的旧剧本分镜", stale)
            for episode in screenplay.episodes:
                if existing.get(episode.episodeNumber) == row["updated_at"]:
                    continue
                try:
                    blueprints = storyboard_group_blueprints(episode, semantic=True)
                    groups = [StoryboardGroup.model_validate(value) for value in compile_quick_groups(
                        episode.model_dump(), blueprints, aspect_ratio=payload.aspectRatio)]
                    for group in groups:
                        group.videoPrompt = compile_storyboard_group_prompt(group)
                    storyboard = StoryboardPayload(segmentationVersion=SEMANTIC_VERSION,episodeNumber=episode.episodeNumber, episodeTitle=episode.title,
                        styleBible='本地快捷分镜草稿：沿用当前项目资产风格，依据已采用剧本拆分动作、台词与时间轴；可选AI精修。',
                        groups=groups, continuityNotes=['同场承接人物状态、动作和空间关系；换场依据剧本。',
                            '这是本地基础编排，未经过AI导演精修，也不代表视频首尾帧已绑定。'])
                    validate_storyboard_structure(storyboard, episode, blueprints)
                except ValueError as error:
                    raise HTTPException(422, f'第{episode.episodeNumber}集无法快速拆镜：{error}') from error
                connection.execute('''INSERT INTO project_storyboards VALUES(?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(project_id,episode_number) DO UPDATE SET model=excluded.model,
                    target_model=excluded.target_model,aspect_ratio=excluded.aspect_ratio,fps=excluded.fps,
                    total_seconds=excluded.total_seconds,payload=excluded.payload,
                    screenplay_updated_at=excluded.screenplay_updated_at,updated_at=excluded.updated_at''',
                    (project_id, episode.episodeNumber, 'local-screenplay-compiler-v1', payload.targetModel,
                     payload.aspectRatio, 24, episode.estimatedSeconds, storyboard.model_dump_json(), row['updated_at'], utc_now()))
            connection.execute("UPDATE projects SET stage='storyboard',updated_at=? WHERE id=?", (utc_now(), project_id))
            return [row_to_storyboard(item) for item in connection.execute(
                'SELECT * FROM project_storyboards WHERE project_id=? ORDER BY episode_number', (project_id,))]

    @app.post('/api/projects/{project_id}/storyboards/adopt-semantic')
    def adopt(project_id:str,request:RevisionRequest):
        candidate=preview_semantic_storyboards(project_id)
        if candidate['screenplayUpdatedAt']!=request.screenplayUpdatedAt:raise HTTPException(409,'剧本版本已变化')
        with connect(database_path) as connection:
            formats={r['episode_number']:r['aspect_ratio'] for r in connection.execute('SELECT episode_number,aspect_ratio FROM project_storyboards WHERE project_id=?',(project_id,))}
        variants={candidate['aspectRatio']:candidate}
        for ratio in set(formats.values()):
            if ratio not in variants:variants[ratio]=preview_semantic_storyboards(project_id,aspectRatio=ratio)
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
            rebind_assets(connection,project_id,script['updated_at'],version,before=rows)
        return dict(changed=True,backupRevisionId=revision,boards=list_boards(project_id))
