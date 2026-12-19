from types import SimpleNamespace

import pytest

from server.storyboard_dialogue import bind_speech, SpeechConflict


def perform(text, line="等等！", sound="雨声"):
    group=SimpleNamespace(videoPrompt=text,segments=[SimpleNamespace(startSeconds=0,endSeconds=4,sound=sound)])
    source=dict(characters=["小雨"],sourceUnits=[
        dict(text=line,kind="dialogue",speaker="小雨",startSeconds=0,endSeconds=4)])
    bind_speech(group,source)
    return group


@pytest.mark.parametrize("text",[
    "画左的木门“砰”地一声被推开。",
    "鞋跟「嗒嗒」作响，镜头平移。",
    "他转过身，门锁发出“咔哒”一声。",
    '脚步声与一声"咚"交错。',
    "音效：『叮当』，钥匙滚远。",
    "瓷器落地，“啪”的脆响。",
    "拟音“哐当”，随后“砰”的关门声。"
])
def test_foley_never_rewrites_speech_or_prompt(text):
    group=perform(text,sound=text)
    for value in (group.videoPrompt,group.segments[0].sound):
        assert value.startswith(text+"\n") and value.count("小雨：等等！")==1


@pytest.mark.parametrize("text",[
    "小雨喊出“砰”一声。", "口中模仿“叮当”声响。", "门锁“咔哒，然后喊出一句话。",
    "他说“等一等”。", "小雨：等等", "“停”", "门外“砰”地一声，她道“走吧”。",
    "门外“不要敲门”一声响起。", '她说"不行"。', "“咔哒”", "雨声。等等！"
])
def test_uncertain_or_quoted_dialogue_still_pauses(text):
    with pytest.raises(SpeechConflict):
        perform(text)
    with pytest.raises(SpeechConflict):
        perform("镜头拉远。",sound=text)


def test_approved_words_even_if_onomatopoeia_are_not_silently_removed():
    with pytest.raises(SpeechConflict):
        perform("“砰”一声。",line="砰")


def test_cast_roster_before_wardrobe_is_visual_only():
    text = "白天。出镜人物仅限冷霜与两名大将军府护卫：冷霜着深墨色暗纹利落劲装。"
    def build(prompt, sound="脚步声"):
        group=SimpleNamespace(videoPrompt=prompt,segments=[SimpleNamespace(startSeconds=0,endSeconds=4,sound=sound)])
        source=dict(characters=["冷霜","大将军府护卫"],sourceUnits=[
            dict(text="我乃皇族暗影卫冷霜，敢阻我者，格杀勿论！",kind="dialogue",speaker="冷霜",startSeconds=0,endSeconds=4)])
        bind_speech(group,source)
        return group.videoPrompt
    value=build(text)
    assert value.startswith(text) and value.count("格杀勿论！")==1
    for invalid in (text+"冷霜：让开！", text+"“走！”", text.replace("冷霜着","不许过！"),
                    text+"我乃皇族暗影卫冷霜，敢阻我者，格杀勿论！"):
        with pytest.raises(SpeechConflict):
            build(invalid)
    with pytest.raises(SpeechConflict):
        build("近景。",text)
