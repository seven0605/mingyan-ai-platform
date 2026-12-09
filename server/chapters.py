"""Shared server chapter recognition. Offsets always address the unchanged source."""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

# Horizontal whitespace only: never swallow the next line or a chapter body.
CHAPTER_HEADING = re.compile(
    r"^[\ufeff \t\u3000]*(?:#{1,6}[ \t]+)?"
    r"(?P<title>(?:第[ \t\u3000]*[0-9０-９零〇一二三四五六七八九十百千万两]{1,16}"
    r"[ \t\u3000]*[章节回卷部]|楔子|序章|序言|前言|引子|番外|尾声|后记|"
    r"[Cc][Hh][Aa][Pp][Tt][Ee][Rr][ \t]+[0-9０-９]{1,8})"
    r"(?:[ \t\u3000:：、.．\-—]+[^\r\n]{0,100})?)[ \t\u3000]*\r?$",
    re.MULTILINE,
)


def _heading_key(title: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", title))


def _narrative(text: str) -> bool:
    """Headings, whitespace and TOC page numbers alone are not story content."""
    lines = [line.strip() for line in text.splitlines()]
    return any(line and not CHAPTER_HEADING.fullmatch(line)
               and not re.fullmatch(r"[.．…·\d０-９\s\-—]+|目录|目次|Contents|Table of Contents|正文初稿", line, re.I)
               for line in lines)


def chapter_index(text: str) -> list[dict]:
    matches = list(CHAPTER_HEADING.finditer(text))
    if not matches:
        return [{"index": 1, "title": "全文（未识别章节）", "start": 0, "end": len(text)}]
    # A short/empty heading followed by the same heading with body text is a
    # contents entry. Do not deduplicate real chapters that repeat across volumes.
    bodies = [text[m.end():matches[i + 1].start() if i + 1 < len(matches) else len(text)]
              for i, m in enumerate(matches)]
    has_body = [_narrative(body) for body in bodies]
    later_body = set()
    keep = [True] * len(matches)
    for i in range(len(matches) - 1, -1, -1):
        key = _heading_key(matches[i].group('title'))
        if not has_body[i] and key in later_body:
            keep[i] = False
        if has_body[i]:
            later_body.add(key)
    # Volumes group chapters; they are not themselves extra production chapters.
    has_chapters = any(re.match(r'第.*[章节回]|[Cc][Hh][Aa][Pp][Tt][Ee][Rr]', m.group('title')) for m in matches)
    for i, m in enumerate(matches):
        if has_chapters and re.match(r'第[\s0-9０-９零〇一二三四五六七八九十百千万两]+[卷部]', m.group('title')):
            keep[i] = False
    # An explicit contents list can differ in punctuation/page numbers from the
    # body headings. Until the first heading with prose, skip its empty entries.
    contents = re.search(r'^\s*(?:目录|目次|Contents|Table of Contents)\s*$', text, re.M | re.I)
    if contents:
        for i, m in enumerate(matches):
            if m.start() < contents.end():
                continue
            if has_body[i]:
                break
            keep[i] = False
    selected = [m for i, m in enumerate(matches) if keep[i]]
    if not selected:
        return [{"index": 1, "title": "全文（未识别章节）", "start": 0, "end": len(text)}]
    removed_contents = any(not keep[i] and not has_body[i]
                           and not re.match(r'第.*[卷部]', m.group('title')) for i, m in enumerate(matches))
    result = []
    # Preserve preface text; it is not silently discarded when the first heading starts later.
    for i, match in enumerate(selected):
        result.append({"index": i + 1, "title": match.group("title").strip(),
                       "start": 0 if i == 0 and not removed_contents else match.start(),
                       "end": selected[i + 1].start() if i + 1 < len(selected) else len(text)})
    return result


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
        return '旧任务把目录或卷标题当成正文，原文范围有误；旧稿已保留，请按正文重建本批。'
    return None


def require_narrative(text: str):
    matches = list(CHAPTER_HEADING.finditer(text))
    spans = [text[m.end():matches[i + 1].start() if i + 1 < len(matches) else len(text)]
             for i, m in enumerate(matches) if not re.match(r'第.*[卷部]', m.group('title'))]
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
