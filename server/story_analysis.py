"""Local candidate index, not semantic/AI character identification.

Scan every source span and retain every candidate; counts are literal string hits.
A multi-pattern matcher avoids rescanning a multi-million-character book per name.
"""
from __future__ import annotations

from collections import Counter, defaultdict, deque
import re
from server.chapters import chapter_index

ACTIONS = (
    "说道|问道|答道|喝道|笑道|低声道|沉声道|冷道|怒道|开口|命令|"
    "脸色|神色|目光|眉头|眼底|咬牙|一怔|冷笑|转头|抬手|起身|走到|走进|走出|"
    "跪下|领命|闻言|看着|皱眉|震惊|愤怒|不敢置信"
)
CHARACTER_PATTERN = re.compile(
    rf"(?<![\u4e00-\u9fff·])([\u4e00-\u9fff·]{{2,4}}?)(?=(?:(?:轻声|低声|缓缓|冷冷|突然|连忙))?(?:{ACTIONS}))"
)
ENGLISH_CHARACTER_PATTERN = re.compile(
    r"\b([A-Z][A-Za-z'’-]+(?: [A-Z][A-Za-z'’-]+){0,2})(?=\s+(?:said|asked|replied|whispered)\b)"
)
STOP_NAMES = set("一个 两个 众人 男人 女人 少年 少女 老者 他们 我们 大家 此人 有人 对方 自己 只见 只听 这时 随后 结果 忽然 可是 但是 终于 原来 此刻 不禁 于是 仿佛 缓缓 冷冷 轻轻 连忙 突然 他的 她的 它的 我的 你的 眼中 眼神 不由 不由得 无限 急忙 差点 正要 看他 三人 两人 轻声 皱着 才收回 拂袖站 少女皱起 平静 惊恐 无力".split())
# Generic location nouns, not project-specific place names.
LOCATION_TERMS = tuple("办公室 研究所 实验室 医院 教室 学校 车站 站台 机场 码头 仓库 工厂 广场 公园 街道 巷口 客厅 卧室 房间 厨房 庭院 走廊 长廊 前院 后院 城门 皇宫 宫殿 大殿 大牢 祠堂 客栈 酒楼 战场 山谷 森林 宗门 洞府".split())
LOCATION_CONTEXT = re.compile(r"(?:走进|走入|来到|到达|位于|进入|离开|赶到)([\u4e00-\u9fff·]{2,20})(?=[，。！？；：\s]|$)")


def split_chapters(text: str) -> list[dict[str, object]]:
    return [{"index": c["index"], "title": c["title"], "content": text[c["start"]:c["end"]]}
            for c in chapter_index(text)]


def match_candidates(chapters: list[dict[str, object]], patterns: set[str]) -> dict[str, dict]:
    if not patterns:
        return {}
    transitions: list[dict[str, int]] = [{}]
    failure = [0]
    outputs: list[list[str]] = [[]]
    for word in sorted(patterns):
        node = 0
        for character in word:
            if character not in transitions[node]:
                transitions[node][character] = len(transitions)
                transitions.append({}); failure.append(0); outputs.append([])
            node = transitions[node][character]
        outputs[node].append(word)
    queue = deque(transitions[0].values())
    while queue:
        parent = queue.popleft()
        for character, child in transitions[parent].items():
            queue.append(child)
            fallback = failure[parent]
            while fallback and character not in transitions[fallback]:
                fallback = failure[fallback]
            failure[child] = transitions[fallback].get(character, 0)
            outputs[child].extend(outputs[failure[child]])
    counts = Counter(); locations = defaultdict(set); evidence = {}
    for chapter in chapters:
        body = str(chapter["content"]); node = 0
        for position, character in enumerate(body):
            while node and character not in transitions[node]:
                node = failure[node]
            node = transitions[node].get(character, 0)
            for word in outputs[node]:
                counts[word] += 1
                locations[word].add(int(chapter["index"]))
                if word not in evidence:
                    start = position - len(word) + 1
                    evidence[word] = body[max(0, start - 30):position + 51].replace("\n", " ").strip()
    return {word: {"name": word, "mentions": counts[word], "chapters": sorted(locations[word]),
                   "evidence": evidence[word]} for word in counts}


# Speaker/slug cues are suggestions for the local preview, not verified findings.
_SPEAKER = re.compile(
    r"^\s*[>*#【\[「『（(]*\s*([^\W\d_][\w·.'’ -]{0,29}?)\s*[】\]」』）)]?"
    r"(?:\s*[(（【\[][^\n）)】\]]{0,26}[）)】\]])?\s*(?:[:：﹕︰]|——)\s*\S")
_SLUG = re.compile(r"^\s*(?:第?\d+[-.]\d+\s+|第\S{1,6}[场場]\s*[:：-]?\s*)?"
                   r"(?:INT\.?/EXT\.?|EXT\b\.?|INT\b\.?|内景|內景|外景|场景|場景)\s*[:：.\-]?\s*(.{1,70})$", re.I)
_META = set('时间 地点 人物 角色 出场人物 演员 场景 場景 标题 动作 台词 对白 镜头 字幕 画面 音效 旁白 说明 注 音乐 备注'.split())


def candidate_seeds(text: str):
    names = set(CHARACTER_PATTERN.findall(text)) | set(ENGLISH_CHARACTER_PATTERN.findall(text))
    names = {name for name in names if name not in STOP_NAMES and not name.endswith(tuple("的地得着了")) and len(set(name)) > 1}
    scenes = {term for term in LOCATION_TERMS if term in text} | set(LOCATION_CONTEXT.findall(text))
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        cue = re.fullmatch(r'【([^【】\n]{1,25})】', line)
        if cue and cue[1] not in _META and not re.match(r'第.*[章节集幕场場]',cue[1]):
            names.add(cue[1])
            continue
        scene = _SLUG.match(line) if len(line)<160 else None
        if scene:
            place = re.split(r"\s+[-—–]\s+|\s+(?:日|夜|黄昏|清晨)$", scene[1])[0].strip()
            if place:
                scenes.add(place)
            continue
        speaker = _SPEAKER.match(line[:160])
        if speaker:
            name = speaker[1].strip()
            if name.endswith(('说道','问道','答道','喊道','开口','说','道','回答','低声道','笑道','叫道','喊','问','答')) and any(name[:i] in names for i in range(1, min(5, len(name)))):
                continue
            if name not in _META and not re.match(r'^(?:第.+[章节集幕场場]|chapter\s*\d|ep\.?\s*\d)', name, re.I):
                names.add(name)
    return names, scenes


def extract_characters(text: str, chapters: list[dict[str, object]]) -> list[dict[str, object]]:
    names, _ = candidate_seeds(text)
    return sorted(match_candidates(chapters, names).values(), key=lambda item: (-item["mentions"], item["name"]))


def extract_scenes(text: str, chapters: list[dict[str, object]]) -> list[dict[str, object]]:
    _, scenes = candidate_seeds(text)
    return sorted(match_candidates(chapters, scenes).values(), key=lambda item: (-item["mentions"], item["name"]))


def text_anchor(paragraphs: list[str], from_end: bool = False) -> str:
    return "".join(paragraphs[-2:] if from_end else paragraphs[:4])[:120]


def extract_plot_nodes(chapters: list[dict[str, object]]) -> list[dict[str, object]]:
    result = []
    for chapter in chapters:
        content = str(chapter["content"])
        paragraphs = [line.strip() for line in content.splitlines() if line.strip()]
        result.append({"index": int(chapter["index"]), "title": str(chapter["title"]),
                       "charCount": len(content), "opening": text_anchor(paragraphs),
                       "closing": text_anchor(paragraphs, True)})
    return result


def analyze_story(text: str, start_chapter: int = 1, chapter_count: int | None = None) -> dict[str, object]:
    all_chapters = split_chapters(text)
    chapters = all_chapters[start_chapter - 1 : start_chapter - 1 + chapter_count] if chapter_count else all_chapters
    if not chapters:
        raise ValueError("起始章节超出原文范围")
    selected = "".join(str(c["content"]) for c in chapters)
    names, scenes = candidate_seeds(selected)
    matches = match_candidates(chapters, names | scenes)
    order = lambda item: (-item["mentions"], item["name"])
    return {"characters": sorted((matches[n] for n in names if n in matches), key=order),
            "scenes": sorted((matches[n] for n in scenes if n in matches), key=order),
            "plotNodes": extract_plot_nodes(chapters),
            "coverage": {"processedCharacters": len(selected), "totalCharacters": len(text),
                         "processedChapters": len(chapters), "totalChapters": len(all_chapters),
                         "chapterStart": chapters[0]["index"], "chapterEnd": chapters[-1]["index"],
                         "semanticAnalysis": False, "candidateLimit": None}}
