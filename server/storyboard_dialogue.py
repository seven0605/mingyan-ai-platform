"""Bind speech from approved semantic units, independently of visual cuts."""
import re


def speech_units(blueprint):
    return [u for u in blueprint.get("sourceUnits", []) if u["kind"] in ("dialogue", "voiceover")]


def literal(unit):
    return f"{unit['speaker'] or '旁白'}：{unit['text']}"


def timeline(unit):
    kind = "画外音，不驱动口型" if unit["kind"] == "voiceover" else "对白"
    return f"{unit['startSeconds']:g}–{unit['endSeconds']:g}秒 · {kind} · {literal(unit)}"


class SpeechConflict(ValueError):
    """A director wrote speech into fields reserved for visuals or effects."""


# Only mask matched, unambiguously non-verbal sound effects while checking
# quotes. The original text is never altered. Unknown quoted speech still pauses.
_SOUND = r"(?:砰|嘭|咚|哐|啪|叮|铛|轰|咔嚓|咔哒|吱呀|嗒|滴答|滴|哗啦|窸窣|噼啪|噔|咣当|哐当|叮当){1,3}[！!]?"
_QUOTED_SOUND = re.compile("|".join(left+_SOUND+right for left,right in
                                    (("“","”"),("「","」"),("『","』"),('"','"'))))
_SOUND_BEFORE = re.compile(r"(?:拟音|音效|声效|门板|门框|脚步|落地|撞击|碰撞|钟摆|雨滴|鞋跟|木门|玻璃|金属|门锁|关门|摔门|开门|拍桌|瓷器|撞门|一声|发出)[声响了：:，、 \t]{0,4}$")
_SOUND_AFTER = re.compile(r"^\s*(?:地?一声|作响|声响|响起|的?(?:闷响|巨响|脆响|撞击声|碰撞声|关门声|脚步声|落地声|开门声|敲门声|碎裂声))")
_SPEAKING = re.compile(r"(?:说|喊|道|念|叫|模仿|学着|口型|台词|对白|开口|出声|回答|口中)[^，。！？；\n]{0,8}$")


def has_ambiguous_quote(text):
    def check(match):
        before=text[max(0,match.start()-22):match.start()]
        after=text[match.end():match.end()+12]
        if not _SPEAKING.search(before) and (_SOUND_BEFORE.search(before) or _SOUND_AFTER.search(after)):
            return ""
        return match.group()
    return bool(re.search(r'[“”「」『』"]',_QUOTED_SOUND.sub(check,text)))


def bind_speech(group, blueprint):
    units = speech_units(blueprint)
    if not units:
        return
    if not group.segments or not group.videoPrompt.strip():
        raise ValueError("缺少镜头或视频提示词，未绑定台词")
    # Don't append a second, competing voice track. Ambiguous returned text
    # is retained for local review; never fuzzy-match or silently drop it.
    speakers = {u["speaker"] for u in units if u["speaker"]}
    speakers.update(blueprint["characters"])
    labels = "|".join(re.escape(n) for n in sorted(speakers))
    speech_label = re.compile(r"(?:台词|对白|说出|喊道|说道|问道|答道" +
                              ("|" + labels if labels else "") + r")\s*[:：]")
    # A cast list can end in a character name immediately before the colon.
    # Only exempt a roster followed by a named costume description in the
    # visual field. Check all other labels, quotes and original lines as usual.
    roster = re.compile(r"(?:^|[。！？；\n])\s*出镜人物仅限[^：:。！？；\n]{0,80}$")
    costume = re.compile(r"\s*(?:" + labels + r")(?:身穿|身着|着|穿着)")
    def is_dialogue_label(text, visual):
        for match in speech_label.finditer(text):
            if (visual and match.group().rstrip("：:").strip() in speakers
                    and roster.search(text[:match.start()])
                    and costume.match(text, match.end())):
                continue
            return True
        return False

    fields = [("视频提示词", group.videoPrompt)]
    fields.extend((f"第 {i} 镜声音", seg.sound) for i, seg in enumerate(group.segments, 1))
    for label, text in fields:
        if (has_ambiguous_quote(text) or is_dialogue_label(text, label == "视频提示词")
                or any(u["text"].strip() in text for u in units if u["text"].strip())):
            raise SpeechConflict(f"{label}中可能重复写入了对白。请保留画面和音效，移除引语或台词后本地核对。")

    lines = [timeline(u) for u in units]
    group.keyDialogue = "\n".join(map(literal, units))
    group.videoPrompt += "\n【原声时间轴】按本组时间连续发声，每条只说一次，切镜不重念。\n" + "\n".join(lines)
    # Anchor a full line to the first intersecting shot, with its real start
    # and end. Subsequent shots continue the same sound without repeating text.
    for i, (u, line) in enumerate(zip(units, lines, strict=True), 1):
        spans = [s for s in group.segments if s.startSeconds < u["endSeconds"] and s.endSeconds > u["startSeconds"]]
        if not spans:
            raise ValueError(f"第 {i} 句原声与镜头时间不相交")
        spans[0].sound += "\n" + line
        for s in spans[1:]:
            s.sound += f"\n延续第 {i} 条原声至 {min(s.endSeconds,u['endSeconds']):g} 秒，不重念。"
