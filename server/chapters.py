"""Shared server chapter recognition. Offsets always address the unchanged source."""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import NamedTuple

# Legacy matcher retained for old-scope regression fixtures only. Production uses chapter_index.
CHAPTER_HEADING = re.compile(
    r"^[\ufeff \t\u3000]*(?:#{1,6}[ \t]+)?"
    r"(?P<title>(?:第[ \t\u3000]*[0-9０-９零〇一二三四五六七八九十百千万两]{1,16}"
    r"[ \t\u3000]*[章节回卷部]|楔子|序章|序言|前言|引子|番外|尾声|后记|"
    r"[Cc][Hh][Aa][Pp][Tt][Ee][Rr][ \t]+[0-9０-９]{1,8})"
    r"(?:[ \t\u3000:：、.．\-—]+[^\r\n]{0,100})?)[ \t\u3000]*\r?$",
    re.MULTILINE,
)


# Match on a disposable view of one line. Never count normalized characters
# when computing offsets, including for surrogate pairs and CRLF files.
class Heading(NamedTuple):
    title: str
    start: int
    end: int
    kind: str

_NUM = r"[0-9零〇一二三四五六七八九十百千万兩两壹贰貳叁參肆伍陆陸柒捌玖拾佰仟廿卅]{1,16}"
_MARK = re.compile(
    rf"(?:(?:正文\s*)?(?:第\s*)?{_NUM}\s*(?P<unit>[章节節回集幕场場话話卷部篇])"
    rf"|(?P<special>楔子|序章|序言|前言|引子|番外(?:\s*{_NUM})?|尾声|尾聲|后记|後記|大结局|終章|终章|prologue|epilogue)"
    rf"|(?P<english>chapter|chap|ch|episode|ep|scene|act|part|vol(?:ume)?)\.?\s*[-:#]?\s*(?:\d{{1,8}}|[ivxlcdm]{{1,10}})(?![a-z0-9]))",
    re.I)
# Weak headings require repeated structure. Do not split decimal numbers,
# subtitle timestamps, or dialogue just because they contain punctuation.
_NUMBERED = re.compile(rf"(?:{_NUM}|[ivxlcdm]{{1,8}}(?=[.、)]|$))(?:[、.．)】\]：:]\s*(?!\d)|[ \t]+|$)", re.I)
_SCENE = re.compile(r"(?:\d+\s*[-.]\s*\d+\s+)?(?:INT\./EXT\.?|INT\.?|EXT\.?|内景|外景|內景|场景|場景)(?:[ :./-]|$)", re.I)
_LINES = re.compile(r"[^\r\n\v\f\x85\u2028\u2029]+")
_IGNORED = dict.fromkeys(map(ord, "\ufeff\u200b\u2060\u00ad\u200e\u200f"))
_CONTENTS = re.compile(r"(?:目录|目錄|目次|Contents|Table of Contents)", re.I)


def _visible(raw):
    line = raw.translate(_IGNORED).strip()
    # Emoji, book ornaments, markdown, borders, bullets and quoted headings.
    pos = 0
    while pos < len(line) and not line[pos].isalnum():
        pos += 1
    return unicodedata.normalize("NFKC", line[pos:]).rstrip("*# \t")


def _heading(raw):
    if len(raw) > 256:
        return None
    line = _visible(raw)
    marker = _MARK.match(line)
    if marker:
        unit = marker['unit'] or ''
        rest = line[marker.end():]
        if rest and rest[0].isalnum():
            if marker['special'] or len(rest) > 40 or re.search(r'[。！？!?，,；;]', rest):
                return None
            if re.match(r'的|里|中|时|時|提到|讲到|开始了|便|就', rest):
                return None
        if unit and not line.startswith(('第', '正文第')) and rest and rest[0].isalnum():
            return None
        if unit in ('部', '卷') or (marker['english'] or '').lower().startswith('vol'):
            return 'volume'
        if unit in ('幕','场','場') or (marker['english'] or '').lower() in ('scene','act'):
            return 'scene'
        return 'main'
    if _SCENE.match(line) or re.match(r'^\d{1,4}\s*[-.]\s*\d{1,4}\s+\D',line):
        return 'scene'
    if re.match(r"^\d{1,2}:\d{2}(?:[.,:]\d+)?",line):
        return None
    if len(line) <= 60 and not re.search(r'[。！？!?；;，,]', line) and _NUMBERED.match(line):
        return 'number'
    if raw.lstrip().startswith(('# ', '## ', '### ', '#### ')) and line and not _CONTENTS.fullmatch(line):
        return 'markdown'
    return None


def _headings(text):
    marks = []
    for match in _LINES.finditer(text):
        if match.end()-match.start() > 256:
            continue
        raw = match.group()
        kind = _heading(raw)
        if kind:
            # Keep the source spelling and width of titles for downstream references.
            title = re.sub(r'^#{1,6}\s+', '', raw.translate(_IGNORED).strip())[:140]
            marks.append(Heading(title, *match.span(), kind))
    kinds = {m.kind for m in marks}
    if 'main' in kinds:
        return [m for m in marks if m.kind in ('main','volume')]
    if 'scene' in kinds:
        return [m for m in marks if m.kind == 'scene']
    if "-->" in text and re.search(r"\d\d:\d\d[.,]\d{3}\s*-->\s*\d\d:", text):
        # SRT / WebVTT indices are cues, not production chapters.
        return []
    for kind in ('number','markdown','volume'):
        subset = [m for m in marks if m.kind == kind]
        if len(subset) >= 2 or (subset and kind == 'volume'):
            return subset
    return []


def _heading_key(title: str) -> str:
    return re.sub(r'\s+', '', _visible(title)).casefold()


def _narrative(text: str) -> bool:
    for match in _LINES.finditer(text):
        line = match.group().strip()
        if line and not re.fullmatch(r"[.．…·\d０-９\s\-—]+|目录|目錄|目次|Contents|Table of Contents|正文初稿", line, re.I):
            return True
    return False


def chapter_index(text: str) -> list[dict]:
    matches = _headings(text)
    fallback = [{"index": 1, "title": "全文（未识别章节）", "start": 0, "end": len(text)}]
    if not matches:
        return fallback
    has_body = [_narrative(text[m.end:matches[i+1].start if i+1 < len(matches) else len(text)])
                for i,m in enumerate(matches)]
    later_body = set()
    keep = [True] * len(matches)
    has_chapters = any(m.kind == 'main' for m in matches)
    for i in range(len(matches)-1, -1, -1):
        key = _heading_key(matches[i].title)
        if (not has_body[i] and key in later_body) or (has_chapters and matches[i].kind == 'volume'):
            keep[i] = False
        if has_body[i]:
            later_body.add(key)
    contents = next((m.end() for m in _LINES.finditer(text) if m.end()-m.start() < 60
                     and _CONTENTS.fullmatch(_visible(m.group()))), None)
    if contents:
        for i, m in enumerate(matches):
            if m.start < contents:
                continue
            if has_body[i]:
                break
            keep[i] = False
    selected = [m for i,m in enumerate(matches) if keep[i]]
    if not selected:
        return fallback
    removed_contents = any(not keep[i] and not has_body[i] and m.kind != 'volume' for i,m in enumerate(matches))
    return [dict(index=i+1, title=m.title, start=0 if i == 0 and not removed_contents else m.start,
                 end=selected[i+1].start if i+1 < len(selected) else len(text)) for i,m in enumerate(selected)]


def recognized_chapter_count(text: str) -> int:
    chapters = chapter_index(text)
    return 0 if chapters[0]['title'] == '全文（未识别章节）' else len(chapters)


@lru_cache(maxsize=2)
def _chapter_scope(text: str):
    # A run is checked several times per step; do not rescan a whole novel each time.
    return tuple((c['start'], c['end']) for c in chapter_index(text))


def source_scope_issue(text: str, state: dict) -> str | None:
    """Detect legacy runs pointing at contents instead of the current chapter body."""
    if state.get('settings', {}).get('workflow') != 'chapter-batches':
        return None
    chapters = _chapter_scope(text)
    first = state.get('chapterStart', 1) - 1
    count = state['settings'].get('chaptersPerBatch', 10)
    expected = chapters[first:first + count]
    saved = state.get('chapters', [])
    if expected and saved and list(expected) != [(c['start'], c['end']) for c in saved]:
        return '当前分章与旧任务的范围不同，请核对目录和章节。旧稿已保留，可按新范围重建本批。'
    return None


def require_narrative(text: str):
    matches = _headings(text)
    spans = [text[m.end:matches[i+1].start if i+1 < len(matches) else len(text)]
             for i,m in enumerate(matches) if m.kind != "volume"]
    if matches and not spans:
        spans = [text[m.end:matches[i+1].start if i+1 < len(matches) else len(text)]
                 for i,m in enumerate(matches)]
    if not any(_narrative(span) for span in spans or [text]):
        raise ValueError('所选范围只有目录或章节标题，没有正文；未调用模型，请检查导入内容')


def source_chunks(text: str, limit: int = 24_000) -> list[dict]:
    result = []
    for chapter in chapter_index(text):
        start = chapter["start"]
        part = 1
        while start < chapter["end"]:
            end = min(start + limit, chapter["end"])
            if end < chapter["end"]:
                boundary = text.rfind("\n", start + limit // 2, end)
                if boundary >= 0:
                    end = boundary + 1
            result.append({"index": len(result) + 1, "chapter": chapter["index"],
                           "title": chapter["title"], "part": part, "start": start, "end": end})
            start = end
            part += 1
    return result


def episode_ranges(text: str, count: int) -> list[dict]:
    chapters = chapter_index(text)
    start_offset = chapters[0]['start']
    length = len(text) - start_offset
    if length < count:
        raise ValueError("原文字符数不足以分配这些剧集")
    boundaries = [start_offset]
    for number in range(1, count):
        target = start_offset + length * number // count
        # Prefer a chapter boundary near the target, otherwise a paragraph boundary.
        tolerance = min(2000, max(1, length // count // 4))
        nearby = [c["start"] for c in chapters if abs(c["start"] - target) <= tolerance]
        end = min(nearby, key=lambda x: abs(x - target)) if nearby else target
        if not nearby:
            paragraph = text.find("\n", target, min(len(text), target + tolerance))
            if paragraph >= 0:
                end = paragraph + 1
        boundaries.append(max(boundaries[-1] + 1, min(end, len(text) - (count - number))))
    boundaries.append(len(text))
    result = []
    for i, (start, end) in enumerate(zip(boundaries, boundaries[1:])):
        refs = [c["title"] for c in chapters if c["start"] < end and c["end"] > start]
        result.append({"episodeNumber": i + 1, "start": start, "end": end, "sourceRefs": refs,
                       "sourceRange": refs[0] if len(refs) == 1 else f"{refs[0]}—{refs[-1]}"})
    return result
