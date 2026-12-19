from copy import deepcopy
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from server.app import (AssetItem, AssetImageVersion, AssetLibraryPayload, ScreenplayEpisode,
    StoryboardGroup, StoryboardPayload, storyboard_group_blueprints, validate_storyboard_structure,
    compile_storyboard_group_prompt, build_video_plan_items)
from server.tests.legacy_boards import compile_quick_groups
from server.tests.test_longform import episode, app_for, revision
from server.tests.test_quick_draft import DirectModel, start_direct


def state_episode(number=1, ref='第1章'):
    draft=episode(number,ref,60)
    first=draft['scenes'][0];first['characters']=['值班员','旅客遗体']
    first['estimatedSeconds']=30
    first['beats'][0].update(text='值班员检查旅客手腕，将旅客遗体旁的信件放回原处，保持现场的物品位置不变。',estimatedSeconds=30)
    second=deepcopy(first);second.update(index=2,heading='日 外 站台回忆',characters=['旅客'])
    second['beats'][0]['text']='旅客坐在站台长椅上，拿起信件翻看片刻，然后将信件装回自己的衣袋。'
    draft['scenes']=[first,second]
    return draft


def compile_board(draft):
    ep=ScreenplayEpisode.model_validate(draft);blueprints=storyboard_group_blueprints(ep)
    groups=[StoryboardGroup.model_validate(g) for g in compile_quick_groups(draft,blueprints,aspect_ratio='16:9')]
    for group in groups:group.videoPrompt=compile_storyboard_group_prompt(group)
    return ep,blueprints,StoryboardPayload(episodeNumber=ep.episodeNumber,episodeTitle=ep.title,
        styleBible='本地编排',groups=groups,continuityNotes=['按已采用剧本连续制作'])


def test_original_short_name_in_action_does_not_add_another_on_screen_state():
    draft=state_episode();ep,bps,board=compile_board(draft)
    validate_storyboard_structure(board,ep,bps)
    assert board.groups[0].segments[0].action==draft['scenes'][0]['beats'][0]['text']
    assert board.groups[0].subjects==['值班员','旅客遗体']
    assert board.groups[2].subjects==['旅客']


@pytest.mark.parametrize('field',['subjects','action','camera','cameraLanguage'])
def test_source_reference_never_allows_an_added_visual_character(field):
    ep,bps,board=compile_board(state_episode());group=board.groups[0]
    if field=='subjects':group.subjects.append('旅客')
    elif field=='cameraLanguage':group.cameraLanguage+='旅客出现在前景。'
    else:setattr(group.segments[0],field,getattr(group.segments[0],field)+'旅客站在镜头左侧。')
    with pytest.raises(ValueError,match='本组未出镜人物：旅客'):
        validate_storyboard_structure(board,ep,bps)


@pytest.mark.parametrize('kind',['dialogue','voiceover'])
def test_spoken_mention_and_offscreen_voice_survive_group_boundaries_without_becoming_cast(kind):
    draft=state_episode();first=draft['scenes'][0];first['characters']=['值班员']
    text='旅客旅客' if kind=='dialogue' else '旅客记得站台的来信，那封信件仍然保存在旧衣袋里。'
    speaker='值班员' if kind=='dialogue' else '旅客'
    first['beats'][0].update(kind=kind,speaker=speaker,text=text)
    ep,bps,board=compile_board(draft);validate_storyboard_structure(board,ep,bps)
    assert ''.join(g.keyDialogue.removeprefix(speaker+'：') for g in board.groups[:2])==text
    assert all(g.subjects==['值班员'] for g in board.groups[:2])
    if kind=='voiceover':assert all('不增加出镜人物' in s.action for g in board.groups[:2] for s in g.segments)
    board.groups[0].segments[0].action+='旅客站在前景。'
    with pytest.raises(ValueError,match='未出镜人物'):
        validate_storyboard_structure(board,ep,bps)


def test_reference_plan_uses_longest_visible_state_name_not_quoted_base_name():
    ep,bps,board=compile_board(state_episode())
    images=[AssetImageVersion(id=f'image-{i}',url=f'/synthetic/image-{i}.png',prompt='合成参考',
        model='synthetic-image',taskId=f'synthetic-{i}',aspectRatio='9:16',resolution='1K',createdAt='2026-01-01T00:00:00Z') for i in range(3)]
    library=AssetLibraryPayload(items=[AssetItem(id=f'asset-{i}',kind='character',name=name,
        status='confirmed',referenceImages=[images[i]]) for i,name in enumerate(['值班员','旅客遗体','旅客'])])
    row=dict(project_id='synthetic-project',model='local-screenplay-compiler-v1',target_model='user-chosen-video',aspect_ratio='16:9',
        fps=24,total_seconds=60,screenplay_updated_at='version',updated_at='version',payload=board.model_dump_json())
    items,_,_=build_video_plan_items([row],dict(payload=library.model_dump_json(),updated_at='version',storyboard_updated_at='version'))
    assert [[r.name for r in item.assetReferences] for item in items]==[
        ['值班员','旅客遗体'],['值班员','旅客遗体'],['旅客'],['旅客']]


class StateModel(DirectModel):
    def respond(self,request):
        response=super().respond(request);payload=response.json()
        data=json.loads(payload['choices'][0]['message']['content'])
        for item in data['episodes']:
            draft=item['episode']
            if draft['episodeNumber']==6:item['episode']=state_episode(6,draft['sourceRange'])
        payload['choices'][0]['message']['content']=json.dumps(data,ensure_ascii=False)
        return httpx.Response(200,json=payload)


def test_eight_episode_batch_and_edit_do_not_fail_at_six_or_bill_any_model(tmp_path):
    model=StateModel()
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,state=start_direct(client,8)
        while len(state['episodes'])<8:
            result=client.post(prefix+'/longform/advance',json={**revision(state),'batch':True});result.raise_for_status();state=result.json()
        client.post(prefix+'/longform/publish',json={**revision(state),'asDraft':True}).raise_for_status()
        script=client.get(prefix+'/screenplay').json()
        client.post(prefix+'/screenplay/approve',json={'acceptCurrentDraft':True,'expectedUpdatedAt':script['updatedAt']}).raise_for_status()
        script=client.get(prefix+'/screenplay').json();before=len(model.calls)
        request=dict(screenplayUpdatedAt=script['updatedAt'],aspectRatio='16:9')
        response=client.post(prefix+'/storyboards/quick-build/all',json=request)
        assert response.status_code==200,response.text
        boards=response.json();assert len(boards)==8 and len(model.calls)==before
        sixth=next(b for b in boards if b['episodeNumber']==6)
        sixth['groups'][0]['purpose']='保留本地编辑的镜头目的'
        saved=client.put(prefix+'/storyboards/6',json=sixth);assert saved.status_code==200,saved.text
        again=client.post(prefix+'/storyboards/quick-build/all',json=request).json()
        assert next(b for b in again if b['episodeNumber']==6)['groups'][0]['purpose']=='保留本地编辑的镜头目的'
        assert client.get(prefix+'/screenplay').json()==script
        assert len(model.calls)==before and client.get(prefix+'/tasks').json()==[]
