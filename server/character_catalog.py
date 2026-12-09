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
    for match in re.finditer(pattern, source):
        prefix = source[max(0, match.start() - 60):match.start()]
        if re.search(r'(?:名字|姓名|名为|名叫|叫作|叫做|称作|称为|[这那]?[一二三四五六七八九十两0-9]+个字)[^。！？!?\n]{0,30}$', prefix):
            spellings.append(match.group())
    return spellings


def evidence_issues(findings, source, category="characters"):
    """Validate literal quotes and source-grounded names without discarding findings."""
    issues = []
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
            if quote in source:
                continue
            if compact_source is None:
                positions = [m.start() for m in re.finditer(r'\S', source)]
                compact_source = ''.join(source[pos] for pos in positions)
            compact_quote = re.sub(r'\s+', '', quote)
            start = compact_source.find(compact_quote) if compact_quote else -1
            if start >= 0:
                # Store a literal span; never change punctuation, wording or names.
                original = source[positions[start]:positions[start + len(compact_quote) - 1] + 1]
                if len(original) <= 400:
                    finding['evidence'][i] = original
                    continue
            issue(f'evidence.{i}', f'第{i + 1}条引用不是本批原文逐字短引；请从原文复制，不要概括或拼接')
        if not any(any(spelling in quote for forms in spellings.values() for spelling in forms) for quote in finding['evidence']):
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
    for index, finding in enumerate(findings):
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
