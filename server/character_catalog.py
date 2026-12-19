"""Lossless, per-run character findings, separate from the bounded story digest.

A name group is a navigation aid, not an assertion that homonyms are one person.
Aliases never merge identities automatically. Every finding keeps its source quote.
"""
from __future__ import annotations
import json
import re
from typing import Annotated
from pydantic import BaseModel, Field, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


class CharacterFinding(BaseModel):
    name: Name
    aliases: list[Name] = Field(default_factory=list)
    description: str = Field(default="", max_length=1200)
    evidence: list[Quote] = Field(min_length=1)


class CharacterReply(BaseModel):
    characters: list[CharacterFinding]


CHARACTER_INSTRUCTION = (
    'characters是本批原文中所有可识别的人物线索，不是主角摘要，不限固定人数。包含配角、仅被提及者、'
    '可区分的无名人物；不把地点、武器、组织或广告当人。不臆测未写出的姓名。'
    'name必须是本批原文实际出现的称呼。aliases只填本批明确出现且明确属于此人的称呼；'
    '有疑问保持独立记录，说明歧义，不能擅自合并同名或别名。每条evidence至少一处含人物称呼的原文逐字短引。'
    '结构："characters":[{"name":"原文称呼","aliases":[],"description":"身份、行为或歧义，原文没有的不要编",'
    '"evidence":["含人物称呼的原文逐字短引"]}]。本批确实无人时返回空数组。'
)


def initialize_catalog(connection):
    connection.executescript('''
      CREATE TABLE IF NOT EXISTS project_character_batches (
        run_id TEXT NOT NULL REFERENCES project_longform_runs(id) ON DELETE CASCADE,
        batch_index INTEGER NOT NULL, model TEXT NOT NULL, updated_at TEXT NOT NULL,
        PRIMARY KEY(run_id,batch_index));
      CREATE TABLE IF NOT EXISTS project_character_findings (
        run_id TEXT NOT NULL REFERENCES project_longform_runs(id) ON DELETE CASCADE,
        batch_index INTEGER NOT NULL, ordinal INTEGER NOT NULL, name TEXT NOT NULL,
        aliases TEXT NOT NULL, description TEXT NOT NULL, evidence TEXT NOT NULL, chapter_title TEXT NOT NULL,
        PRIMARY KEY(run_id,batch_index,ordinal));
      CREATE INDEX IF NOT EXISTS character_run_name ON project_character_findings(run_id,name);
    ''')


def source_name_spellings(name, source):
    """Keep canonical names while recognizing explicitly spelled-out Chinese names.

    This is not general punctuation removal: require a naming/spelling cue and
    preserve each literal source spelling for the evidence check.
    """
    spellings = [name] if name in source else []
    if not re.fullmatch(r'[\u3400-\u9fff]{2,6}', name):
        return spellings
    pattern = r'(?<![\u3400-\u9fff])' + r'\s*、\s*'.join(map(re.escape, name)) + r'(?![\u3400-\u9fff])'
    # Allow line wrapping inside an otherwise exact Chinese name.
    if not spellings:
        wrapped = r'[ \t　]*[\r\n]+[ \t　]*'
        for cut in range(1, len(name)):
            split = re.escape(name[:cut]) + wrapped + re.escape(name[cut:])
            spellings.extend(dict.fromkeys(m.group() for m in re.finditer(split, source)))
    for match in re.finditer(pattern, source):
        prefix = source[max(0, match.start() - 60):match.start()]
        if re.search(r'(?:名字|姓名|名为|名叫|叫作|叫做|称作|称为|[这那]?[一二三四五六七八九十两0-9]+个字)[^。！？!?\n]{0,30}$', prefix):
            spellings.append(match.group())
    return spellings


_QUOTE_PAIRS = {'“”', '‘’', '「」', '『』', '""', "''", '＂＂', '«»', '‹›', '〝〞', '﹁﹂', '﹃﹄'}
# One input code point per output position. Never discard punctuation, join
# separated words across punctuation, or change the spelling of a name.
_PRINT = str.maketrans({
    **{i: i-0xfee0 for i in range(0xff01,0xff5f)},
    **{c: '"' for c in '“”「」〝〞﹁﹂'},
    **{c: "'" for c in '‘’『』﹃﹄'},
    '•': '·', '‧': '·', '。': '.', '﹐': ',', '﹗': '!', '﹖': '?', '﹕': ':', '︰': ':',
})


def _significant(c):
    return not c.isspace() and c not in '\ufeff\u200b\u2060\u00ad'


def _printed(text):
    return ''.join(c for c in text if _significant(c)).translate(_PRINT)


def _literal_candidates(quote):
    # Prefer the complete quotation, including any punctuation in the source.
    # Excerpts may have one extra pair of delimiters added by the model.
    yield quote
    if len(quote) > 2 and quote[0] + quote[-1] in _QUOTE_PAIRS:
        inner = quote[1:-1].strip()
        if inner:
            yield inner


def excerpt_suggestion(quote, source):
    """Offer, never apply, one unambiguous literal excerpt for human review."""
    # Only a single surplus edge character. Never remove interior words,
    # infer a missing name, or join separate fragments.
    choices = set()
    boundaries = '。！？；：，、.!?;:,\n“”「」『』'
    for text in _literal_candidates(quote):
        if len(text) < 13:
            continue
        for candidate, leading in ((text[1:], True), (text[:-1], False)):
            pos = source.find(candidate)
            if pos < 0 or source.find(candidate, pos + 1) >= 0:
                continue
            edge = pos - 1 if leading else pos + len(candidate)
            if edge < 0 or edge >= len(source) or source[edge] in boundaries:
                choices.add(candidate)
    return choices.pop() if len(choices) == 1 else None


def _named_span(quote, source, names, others):
    """Recover a clipped subject in the immediately preceding clause only.

    Always return a literal substring. A repeated excerpt, new sentence,
    dialogue turn or competing subject must stay available for human review.
    """
    if len(_printed(quote)) < 6 or not names:
        return None
    start = source.find(quote)
    if start < 1 or source.find(quote, start + 1) >= 0:
        return None
    left = source[max(0, start-97):start]
    if len(left) == 97 and not re.search(r'[。！？!?；;：:.\r\n“”「」『』"…，,]', left):
        return None
    clause = re.split(r'[。！？!?；;：:.\r\n“”「」『』"…]', left)[-1]
    # One adjacent clause, optionally introduced by a narrative cue.
    parts = re.split(r'[，,]', clause.rstrip('，, \t　'))
    prefix = parts[-1].lstrip()
    matches = [name for name in names if prefix.startswith(name)]
    if not matches:
        return None
    subject = max(matches, key=len)
    if len(_printed(subject)) < 2 or len(prefix) > 64:
        return None
    if len(parts) > 1 and parts[-2].strip() in ('说着','此时','这时','随后','忽然','只见','只听'):
        prefix = clause[clause.rfind(parts[-2]):].lstrip()
    else:
        prefix = clause[clause.rfind(prefix):]
    span = source[start-len(prefix):start+len(quote)]
    if len(span) > 400 or re.search(r'[他她它牠您谁]|对方|二人|两人|另一个|那人|转向|望向|看向', span):
        return None
    if re.search(r'[。！？!?；;：:.\r\n“”「」『』"…]', quote.rstrip('。！？!?.')):
        return None
    if any(other in span for other in others if other and other not in subject):
        return None
    return span


def evidence_issues(findings, source, category="characters"):
    """Validate literal quotes and source-grounded names without discarding findings."""
    issues = []
    known = {name for item in findings if item.get('kind','character') == 'character'
             for name in (item['name'], *item.get('aliases', []))}
    compact_source = None
    positions = None
    for index, finding in enumerate(findings):
        names = [finding['name'], *finding.get('aliases', [])]
        label = '人物' if category == 'characters' else {'character': '人物资产', 'scene': '场景资产', 'prop': '道具资产'}[finding['kind']]
        def issue(field, message):
            issues.append(dict(category=category, index=index, name=finding['name'], label=label,
                               field=field, message=message))
        spellings = {name: source_name_spellings(name, source) for name in names}
        for name in names:
            if not spellings[name]:
                issue('name' if name == finding['name'] else 'aliases', f'称呼“{name}”未出现在本批原文；请使用原文称呼')
        for i, quote in enumerate(finding['evidence']):
            for candidate in _literal_candidates(quote):
                if candidate in source:
                    finding['evidence'][i] = candidate
                    break
                if compact_source is None:
                    positions = [pos for pos, c in enumerate(source) if _significant(c)]
                    compact_source = _printed(source)
                compact_quote = _printed(candidate)
                if not any(c.isalnum() for c in compact_quote):
                    continue
                start = compact_source.find(compact_quote)
                variants = set()
                while start >= 0:
                    original = source[positions[start]:positions[start + len(compact_quote) - 1] + 1]
                    variants.add(original)
                    if len(variants) > 1 or len(original) > 400:
                        break
                    start = compact_source.find(compact_quote, start + 1)
                if len(variants) == 1 and len(original) <= 400:
                    finding['evidence'][i] = original
                    break
            else:
                issue(f'evidence.{i}', f'第{i + 1}条引用不是本批原文逐字短引；请从原文复制，不要概括或拼接')
        forms = {name for variants in spellings.values() for name in variants}
        if any(form in q for q in finding['evidence'] for form in forms):
            continue
        recovered = False
        if finding.get('kind', 'character') == 'character' and all(spellings.values()):
            for i, quote in enumerate(finding['evidence']):
                span = _named_span(quote, source, forms, known.difference(names))
                if span:
                    finding['evidence'][i] = span
                    recovered = True
                    break
        if not recovered:
            issue('evidence', '至少一条引用需包含此条目的原文称呼')
    return issues


def validate_findings(findings, source):
    issues = evidence_issues(findings, source)
    if issues:
        first = issues[0]
        raise ValueError(f"{first['label']}第{first['index'] + 1}项“{first['name']}”：{first['message']}")


def store_findings(connection, run_id, batch, findings, model, now):
    connection.execute('INSERT INTO project_character_batches VALUES(?,?,?,?)',
                       (run_id,batch['index'],model,now))
    append_findings(connection, run_id, batch, findings)


def append_findings(connection, run_id, batch, findings):
    """Add previously held rows without marking the chapter complete twice."""
    if not findings:
        return
    offset = connection.execute(
        'SELECT COALESCE(MAX(ordinal),-1)+1 FROM project_character_findings WHERE run_id=? AND batch_index=?',
        (run_id, batch['index'])).fetchone()[0]
    for index, finding in enumerate(findings, offset):
        connection.execute('INSERT INTO project_character_findings VALUES(?,?,?,?,?,?,?,?)',
            (run_id,batch['index'],index,finding['name'],json.dumps(finding['aliases'],ensure_ascii=False),
             finding['description'],json.dumps(finding['evidence'],ensure_ascii=False),batch['title']))


def catalog_stats(connection, run_id):
    processed=connection.execute('SELECT COUNT(*) FROM project_character_batches WHERE run_id=?',(run_id,)).fetchone()[0]
    totals=connection.execute('SELECT COUNT(DISTINCT name),COUNT(*) FROM project_character_findings WHERE run_id=?',(run_id,)).fetchone()
    return {'characterBatches':processed,'characterNames':totals[0],'characterFindings':totals[1]}


def missing_batch(connection, state):
    completed={r[0] for r in connection.execute('SELECT batch_index FROM project_character_batches WHERE run_id=?',(state['runId'],))}
    return next((chunk for chunk in state['chunks'] if chunk['index'] not in completed),None)


def copy_catalog(connection, previous, current):
    connection.execute('INSERT INTO project_character_batches SELECT ?,batch_index,model,updated_at FROM project_character_batches WHERE run_id=?',(current,previous))
    connection.execute('INSERT INTO project_character_findings SELECT ?,batch_index,ordinal,name,aliases,description,evidence,chapter_title FROM project_character_findings WHERE run_id=?',(current,previous))


def list_characters(connection, run_id, search, page, page_size):
    run_ids=run_id if isinstance(run_id,list) else [run_id]
    current_run=run_ids[-1]
    scope=','.join('?' for _ in run_ids)
    pattern='%'+search.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
    where=f"run_id IN ({scope}) AND (name LIKE ? ESCAPE '\\' OR aliases LIKE ? ESCAPE '\\')"
    params=(*run_ids,pattern,pattern)
    total=connection.execute(f'SELECT COUNT(DISTINCT name) FROM project_character_findings WHERE {where}',params).fetchone()[0]
    rows=connection.execute(f'''SELECT name,COUNT(*) AS findings,COUNT(DISTINCT chapter_title) AS chapters
        FROM project_character_findings WHERE {where} GROUP BY name ORDER BY name LIMIT ? OFFSET ?''',
        (*params,page_size,(page-1)*page_size)).fetchall()
    items=[]
    for row in rows:
        # List pages only need one evidence sample; all findings remain available in detail pages.
        first=connection.execute(f'SELECT * FROM project_character_findings WHERE run_id IN ({scope}) AND name=? ORDER BY rowid LIMIT 1',
                                 (*run_ids,row['name'])).fetchone()
        items.append({'name':row['name'],'findingCount':row['findings'],'chapterCount':row['chapters'],
                      'aliases':json.loads(first['aliases']),'description':first['description'],
                      'firstChapter':first['chapter_title'],'evidence':json.loads(first['evidence'])})
    return {'runId':current_run,'total':total,'page':page,'pageSize':page_size,'items':items}


def character_detail(connection, run_id, name, page, page_size):
    ids=run_id if isinstance(run_id,list) else [run_id]
    scope=','.join('?' for _ in ids)
    total=connection.execute(f'SELECT COUNT(*) FROM project_character_findings WHERE run_id IN ({scope}) AND name=?',(*ids,name)).fetchone()[0]
    rows=connection.execute(f'''SELECT * FROM project_character_findings WHERE run_id IN ({scope}) AND name=?
        ORDER BY rowid LIMIT ? OFFSET ?''',(*ids,name,page_size,(page-1)*page_size)).fetchall()
    return {'runId':ids[-1],'name':name,'total':total,'page':page,'pageSize':page_size,
            'items':[{'batch':r['batch_index'],'chapter':r['chapter_title'],'aliases':json.loads(r['aliases']),
                      'description':r['description'],'evidence':json.loads(r['evidence'])} for r in rows]}


def relevant_characters(connection, state, assigned):
    batches=[c['index'] for c in state['chunks'] if c['start']<assigned['end'] and c['end']>assigned['start']]
    if not batches:return []
    placeholders=','.join('?' for _ in batches)
    rows=connection.execute(f'''SELECT name,aliases,description,chapter_title FROM project_character_findings
        WHERE run_id=? AND batch_index IN ({placeholders}) ORDER BY batch_index,ordinal''',(state['runId'],*batches)).fetchall()
    return [{'name':r['name'],'aliases':json.loads(r['aliases']),'description':r['description'],'chapter':r['chapter_title']} for r in rows]
