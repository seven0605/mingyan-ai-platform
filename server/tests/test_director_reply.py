import json

from fastapi.testclient import TestClient
import httpx
import pytest
from server.director_reply import recoverable_text, decode_group
from server.model_reply import ModelReplyError
from server.tests.test_director_boards import BoardModel, setup, start, step, ROUTE, LIB
from server.tests.test_longform import app_for
from server.tests.test_storyboard_dialogue import speech_fixture, LINE


def flat(g):
    return {k:g[k] for k in ("purpose","subjects","firstFrameLock","spatialRelations","segments","videoPrompt")}


class Compact(BoardModel):
    def respond(self,req):
        response=super().respond(req)
        sys=json.loads(req.content)["messages"][0]["content"]
        if "七维描述" not in sys:
            return response
        assert "扁平 JSON" in sys and '"groups":' not in sys
        choice=response.json()["choices"][0]
        group=flat(json.loads(choice["message"]["content"])["groups"][0])
        group["styleBible"]="写实自然光"
        group["subjects"]="、".join(group["subjects"])
        group["purpose"]=["开场","跟拍"]
        group["segments"][0]["effects"]=None
        if len(self.shots)==2:
            group["segments"][0].pop("camera")
        choice["message"]=dict(content=json.dumps(group,ensure_ascii=False),reasoning_content="不可保存")
        return httpx.Response(200,json={"choices":[choice]})


def local(c,p,state,**body):
    return c.post(p+ROUTE+"/advance",json=dict(id=state["id"], revision=state["revision"],**body))


def test_compact_and_local_correction_after_reopen(tmp_path):
    model=Compact()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        speech_fixture(tmp_path,model)
        state=start(c,p,c.get(LIB).json()[1],[1])
        state=step(c,p,state).json()
        assert state["done"]==1 and not state["error"]
        assert local(c,p,state,correction="{}").status_code==409
        state=step(c,p,state).json()
        assert state["done"]==1 and "第 1 镜的运镜" in state["error"] and "repairText" not in state
        assert len(model.shots)==2
    with TestClient(app_for(tmp_path,model)) as c:
        state=c.get(p+ROUTE).json()
        assert "不可保存" not in str(state)
        raw=json.loads(state["repairText"])
        assert local(c,p,state,correction="{}",retry=True).status_code==409
        broken=local(c,p,state,correction="{}").json()
        assert broken["done"]==1 and broken["error"]
        raw["segments"][0]["camera"]="Medium shot, slow pan"
        fixed=local(c,p,broken,correction=json.dumps(raw)).json()
        assert fixed["done"]==2 and not fixed["error"] and len(model.shots)==2
        after=c.get(p+ROUTE).json()
        assert "repairText" not in after
        assert after["boards"][0]["groups"][1]["videoPrompt"].count(LINE)==1
        assert local(c,p,broken,correction="{}").status_code==409
        assert len(model.shots)==2


def test_local_drafts_cannot_be_loaded_or_spend_credit(tmp_path):
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        state=start(c,p,c.get(LIB).json()[1],[1])
        assert local(c,p,state,draftToken="a"*64).status_code==422
        assert not model.shots and "draft" not in c.get(p+ROUTE).json()


def test_no_unsafe_archive_or_truncation():
    for body in (dict(invalidEnvelope="secret"),dict(content="<think>secret"),
                 dict(content='{"reasoning_content":"secret"}'),dict(content="Bearer secret12345"),
                 dict(content="text",refusal="blocked")):
        assert not recoverable_text(body)
    assert recoverable_text(dict(content="<think>private</think>正文"))=="正文"
    assert decode_group(dict(content='{"test":["a,}",],}'))=={"test":["a,}"]}
    for content in ('{"videoPrompt":"missing','{}{}'):
        with pytest.raises(ModelReplyError):
            decode_group(dict(content=content))
    with pytest.raises(ModelReplyError):
        decode_group(dict(content='{}',finishReason="length"))


def test_complete_legacy_and_flat_preserve_creative_fields_and_reject_wrong_times(tmp_path):
    from server.app import StoryboardPayload, ScreenplayPayload, storyboard_group_blueprints,validate_storyboard_structure
    from server.director_boards import Plan
    from server.director_reply import assemble
    model=BoardModel()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        ep=ScreenplayPayload.model_validate(c.get(p+"/screenplay").json()).episodes[0]
        bp=storyboard_group_blueprints(ep,semantic=True)[0]
        plan=Plan.model_validate(start(c,p,c.get(LIB).json()[1],[1])["plan"])
        group=flat(model.boards[1]["groups"][0])
        group["video_prompt"]=["镜头一","看向信封"]
        group.pop("videoPrompt")
        group["segments"][0]["motion_visual"]=group["segments"][0].pop("motionVisual")
        for data in (group,dict(groups=group),dict(group=group),dict(groups=[group])):
            board=assemble(data,StoryboardPayload,ep,bp,plan,None)
            validate_storyboard_structure(board,ep,[bp],partial=True)
            assert board.groups[0].videoPrompt=="镜头一\n看向信封"
        for data in (dict(group,videoPrompt=""),dict(group,segments=[]),dict(groups=[group,group]),
                     dict(group,index=999),dict(group,episodeNumber=2),dict(group,endSeconds=500)):
            with pytest.raises(ValueError):
                board=assemble(data,StoryboardPayload,ep,bp,plan,None)
                validate_storyboard_structure(board,ep,[bp],partial=True)


@pytest.mark.parametrize("value",["0.0s–4.5s","0 至 4.5 秒","0—4.5","0秒 - 4.5秒"])
def test_shot_time_is_preserved_across_formats(value):
    from server.director_reply import normalize_shot
    shot=normalize_shot(dict(time_range=value,motion_visual="Slow arc",sound="一声叮"),1)
    assert shot["startSeconds"]==0 and shot["endSeconds"]==4.5
    assert shot["motionVisual"]=="Slow arc" and shot["sound"]=="一声叮"


@pytest.mark.parametrize("fields",[
    {"startSeconds":True}, {"timeRange":"00:01-00:15"}, {"timeRange":"1–2","endSeconds":4},
    {"timeRange":"1–2","startSeconds":None}, {"endSeconds":4,"end_seconds":3},
    {"motionVisual":"pan","motion_visual":"tilt"}])
def test_conflicting_time_or_spelling_never_guessed(fields):
    from server.director_reply import normalize_shot
    with pytest.raises(ValueError):
        normalize_shot(fields,1)


def test_single_group_array_is_opt_in_and_never_accepts_incomplete_result():
    from server.model_reply import decode_chat_response
    obj={"videoPrompt":"台词中的逗号，保持不变。"}
    reply=dict(content=json.dumps([obj]))
    assert decode_group(reply)==obj
    with pytest.raises(ModelReplyError):
        decode_chat_response(reply)
    for content in ('[]', '[{},{}]', '["shot"]', '[{"a":1}, {"b":', '[{}]{}'):
        with pytest.raises(ModelReplyError):
            decode_group(dict(content=content))
    with pytest.raises(ModelReplyError):
        decode_group(dict(reply,finishReason="length"))


@pytest.mark.parametrize("label",["[分镜结果]", "[JSON]：", "［分镜头提示词］", "[导演分镜]"])
def test_director_heading_and_mixed_punctuation_leave_creative_text_intact(label):
    fence=chr(96)*3
    original='台词，｛保留｝，］“你好”\n他说："右转,}"'
    value=json.dumps(original,ensure_ascii=False).replace("\\n","\n")
    body=label+"\n"+fence+"json\n"+'｛"videoPrompt"：'+value+'，"segments"：［｛"sound"："雨声"，｝，］，｝\n'+fence
    got=decode_group({"content":['<THINK>{"videoPrompt":"秘密"}</THINK>',{"text":body}]})
    assert got=={"videoPrompt":original,"segments":[{"sound":"雨声"}]}


@pytest.mark.parametrize(("content","code"),[
    ('{"videoPrompt":"一","videoPrompt":"二"}',"duplicate_field"),
    (r'{"segments":[{"camera":"秘密","\u0063amera":"二"}]}',"duplicate_field"),
    ('{"videoPrompt":"一"}\n另一版如下：\n{"videoPrompt":"二"}',"multiple_json"),
    ('{"videoPrompt":"一"}\n另一版如下：\n[{"videoPrompt":"二"}]',"multiple_json"),
    ('{"videoPrompt":"一"}\n或 {"videoPrompt":',"multiple_json"),
    ('<Think>{"videoPrompt":"秘密"}',"reasoning"),
    ('<reasoning>{"videoPrompt":"秘密"}</reasoning>',"reasoning"),
    ('[{"videoPrompt":"一"}',"json_format"),
    ('[内容不明] {"videoPrompt":"一"}',"json_format"),
])
def test_director_never_guesses_between_responses(content,code):
    with pytest.raises(ModelReplyError) as exc:
        decode_group({"content":content})
    assert exc.value.code==code and "秘密" not in str(exc.value)


def test_ambiguous_director_reply_requires_explicit_choice_no_new_charge(tmp_path):
    class Alternatives(BoardModel):
        def respond(self,req):
            response=super().respond(req)
            if "七维描述" not in json.loads(req.content)["messages"][0]["content"]:
                return response
            choice=response.json()["choices"][0]
            body=choice["message"]["content"]
            fence=chr(96)*3
            if len(self.shots)==1:
                choice["message"]["content"]="[分镜结果]："+body[:-1]+"，｝"
            else:
                alt=json.loads(body)
                alt["groups"][0]["purpose"]="用户选定的备选"
                self.alt=json.dumps(alt,ensure_ascii=False)
                choice["message"]["content"]=fence+"json\n"+body+"\n"+fence+"\n备选\n"+fence+"json\n"+self.alt+"\n"+fence
            return httpx.Response(200,json={"choices":[choice]})
    model=Alternatives()
    with TestClient(app_for(tmp_path,model)) as c:
        p=setup(c,model)
        state=start(c,p,c.get(LIB).json()[1],[1])
        state=step(c,p,state).json()
        assert state["done"]==1 and not state["error"]
        state=step(c,p,state).json()
        assert state["done"]==1 and "多个独立JSON" in state["error"]
    with TestClient(app_for(tmp_path,model)) as c:
        state=c.get(p+ROUTE).json()
        assert model.alt in state["repairText"] and len(model.shots)==2
        fixed=local(c,p,state,correction=model.alt).json()
        assert fixed["done"]==2 and not fixed["error"] and len(model.shots)==2
        assert c.get(p+ROUTE).json()["boards"][0]["groups"][1]["purpose"]=="用户选定的备选"
