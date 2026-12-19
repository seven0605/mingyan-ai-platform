"""Manuscript intake, visual punctuation, and round trips. No external requests."""
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import split_source_into_episode_segments
from server.chapters import chapter_index, source_chunks, recognized_chapter_count, episode_ranges, require_narrative
from server.character_catalog import evidence_issues
from server.model_reply import decode_chat_response, ModelReplyError
from server.screenplay_generation import canonical_source_reference
from server.source_import import extract
from server.story_analysis import analyze_story
from server.tests.test_longform import Model, app_for, configure, prepare, confirm_outline, advance


def archive(files):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as target:
        for path, value in files.items():
            target.writestr(path, value)
    return buf.getvalue()


def test_classic_headings_and_line_endings():
    cases = json.loads((Path(__file__).parent/'fixtures/chapters.json').read_text())
    for item in cases:
        assert recognized_chapter_count(item['text'])==item['count']


@pytest.mark.parametrize('codec,explicit,body', [
    ('utf-8','auto','第一章 标题\r\n正文。📖'),
    ('utf-8-sig','auto','第一章 标题\r\n正文。'),
    ('utf-16','auto','第一章 标题\r\n正文。'),
    ('utf-16-be','auto','第一章 标题\r\n正文。'),
    ('utf-16-le','auto','第一章 标题\r\n正文。'),
    ('utf-32','auto','第一章 标题\r\n正文。'),
    ('gbk','auto','第一章 标题\r\n正文。'),
    ('gb18030','auto','第一章 标题\r\n正文。𠀀'),
    ('big5','big5','第一章 標題\r\n正文。'),
    ('cp932','shift_jis','第一章\r\n彼は駅に来た。'),
    ('cp1252','windows-1252','Chapter 1\nCafé.'),
])
def test_encoding_without_replacement_characters(codec,explicit,body):
    assert extract(body.encode(codec),'unknown',explicit)['text']==body


@pytest.mark.parametrize('left,right', [
    ('℃★【第壹章】启程☆','《第貳章》归来'),
    ('\ufeff第 １ 章：开始','第\u200b二章归来'),
    ('## 第１集 · 开场','🎬第二集｜重逢'),
    ('ＥＰ.０１  序幕','EP-02 / Night'),
    ('第1話「出发」','第2話「归来」'),
    ('CHAPTER IV - West','Chapter V: East'),
    ('INT. HALL - DAY','EXT. ROAD - NIGHT'),
    ('1-1 站台 日 外','1-2 车站 夜 内'),
    ('第一場　日 外','第２场　夜 内'),
    ('001. 启程','002. 重逢'),
    ('一、雨天','二、放晴'),
    ('## 日落','## 月升'),
])
@pytest.mark.parametrize('separator',['\r\n','\r','\u2028','\n'])
def test_raw_offsets_survive_heading_styles(left,right,separator):
    text=separator.join([left,'🌧️她看见“《夜》”💡……',right,'小南：收工！'])
    parts=chapter_index(text)
    assert len(parts)==2 and text[parts[1]['start']:].startswith(right)
    require_narrative(text)
    for spans in (parts,source_chunks(text,9),episode_ranges(text,3)):
        assert ''.join(text[x['start']:x['end']] for x in spans)==text


def test_nested_scene_numbers_do_not_split_episode_or_count_toc():
    text='目录\n第1集 开场\n第2集 夜雨\n第1集 开场\n1-1 站台\n林安（低声）：快走！\n第2集 夜雨\n1-2 小路\n【阿南】：好的。'
    parts=chapter_index(text)
    assert len(parts)==2 and text[parts[0]['start']:].startswith('第1集 开场\n1-1')
    assert {r['name'] for r in analyze_story(text)['characters']}=={'林安','阿南'}


def test_unstructured_text_preserves_whole_body_and_dialogue():
    text='她在第一章说过这件事。\n第一章的时候他不在。\n林安：A+B≠C 👩‍🚀\n阿南（小声）：不要！'
    assert recognized_chapter_count(text)==0
    assert ''.join(s[1] for s in split_source_into_episode_segments(text,3))==text
    assert {r['name'] for r in analyze_story(text)['characters']}=={'林安','阿南'}
    assert len(source_chunks("🌀"+'无换行的正文'*5000,8000))==4


def test_import_archives_use_document_order_and_never_execute_markup():
    docx=archive({'word/document.xml': '<w:document xmlns:w="urn:w"><w:p><w:r><w:t>第1</w:t><w:t>章</w:t></w:r></w:p><w:tbl><w:p><w:t>林安</w:t><w:tab/><w:t>好！</w:t><w:br/><w:t>好的</w:t></w:p></w:tbl></w:document>'})
    assert extract(docx,'unknown')['text']=='第1章\n林安\t好！\n好的'
    odt=archive({'content.xml':'<d xmlns:t="urn:oasis:names:tc:opendocument:xmlns:text:1.0"><t:h>第一场</t:h><t:p>甲<t:span>：来</t:span>！</t:p></d>'})
    assert extract(odt)['text']=='第一场\n甲：来！'
    epub=archive({'META-INF/container.xml':'<container><rootfile full-path="OPS/index.opf"/></container>',
        'OPS/index.opf':'<package><manifest><item id="b" href="b.html"/><item id="a" href="a.html"/></manifest><spine><itemref idref="a"/><itemref idref="b"/></spine></package>',
        'OPS/b.html':'<p>第二回</p>', 'OPS/a.html':'<p>第一回</p><script>NEVER</script>'})
    assert extract(epub)['text']=='第一回\n\n第二回'
    html='<html><head><style>hidden</style></head><body><p>A &amp; B</p><img src="https://example.invalid/no"></body></html>'
    assert extract(html.encode())['text']=='A & B'
    fdx='<FinalDraft><Content><Paragraph Type="Scene Heading"><Text>INT. STATION</Text></Paragraph><Paragraph Type="Dialogue"><Text>你好！</Text></Paragraph></Content></FinalDraft>'
    assert extract(fdx.encode())['text']=='INT. STATION\n你好！'


@pytest.mark.skipif(sys.platform!='darwin', reason='macOS native text extraction')
def test_rtf():
    assert 'Chapter 1' in extract(br'{\rtf1\ansi Chapter 1\par Hello}')['text']


def test_file_and_paste_same_result_failure_does_not_write(tmp_path):
    model=Model()
    with TestClient(app_for(tmp_path,model)) as c:
        pid=c.post('/api/projects',json={'name':'原稿'}).json()['id']
        prefix='/api/projects/'+pid
        text='【第壹集】夜雨\n内景：车站 夜\n林安（低声）：还好吗？\n第２集 回家\n阿南：走！'
        headers={'content-type':'application/octet-stream'}
        loaded=c.post('/api/source/import?extension=unknown',content=text.encode(),headers=headers)
        assert loaded.json()['text']==text
        assert c.get(prefix+'/source').json() is None
        assert c.post('/api/source/preview',json={'content':text}).json()['chapterCount']==2
        saved=c.put(prefix+'/source',json={'title':'夜雨','content':text}).json()
        assert saved['chapterCount']==2 and saved['content']==text
        for bad in (b'',b'\xff\x81\xff',b'PK\x03\x04',b'\0\0\0\0',archive({'unknown':'data'})):
            assert c.post('/api/source/import',content=bad,headers=headers).status_code==422
        assert c.get(prefix+'/source').json()==saved and not model.calls
        analysis=c.post(prefix+'/analysis',json={}).json()
        assert analysis['coverage']['processedChapters']==2
        assert '车站' in {x['name'] for x in analysis['scenes']}
        configure(c)
        state=c.post(prefix+'/longform',json=dict(sourceKind='script',workflow='chapter-batches',
            generationMode='detailed',episodeCount=2,targetSeconds=90)).json()
        state=advance(c,prefix,confirm_outline(c,prefix,prepare(c,prefix,state)))
        assert len(state['episodes'])==1
        assert '剧本' in model.calls[0]['messages'][0]['content']
        assert '已有剧本' in model.calls[-1]['messages'][0]['content']


def test_only_unique_matching_source_is_used():
    text='甲：春风，来了！\n甲：春风, 来了！'
    assert evidence_issues([dict(name='甲',evidence=['甲:春风,来了!'])],text)
    unique='甲：春风，来\u200b了！'
    item=dict(name='甲',evidence=['「甲:春风,来了!」'])
    assert evidence_issues([item],unique)==[] and item['evidence']==[unique]
    for quote in ['甲：春风来了！','甲：春风，不来了！','甲：春风……来了！']:
        assert evidence_issues([dict(name='甲',evidence=[quote])],unique)
    assert canonical_source_reference('EP1',['EP10']) is None
    assert canonical_source_reference('第1集',['【第１集】 雨'])=='【第１集】 雨'
    assert canonical_source_reference('第1集',['第1集 雨','第1集 雪']) is None


def test_structural_symbols_never_rewrite_dialogue():
    text='“甲，快来！”\n｛人物：李，编号［７］｝"quoted"'
    reply='｛"text"：'+json.dumps(text,ensure_ascii=False)+'，"beats"：［1，2］｝'
    assert decode_chat_response({'content':reply})==dict(text=text,beats=[1,2])
    with pytest.raises(ModelReplyError):
        decode_chat_response({'content':reply[:-1]})


def test_subtitle_numbers_are_not_chapters():
    text='1\n00:00:02,000 --> 00:00:04,000\n林安：别走！\n\n2\n00:00:05,000 --> 00:00:06,000\n阿南：停！'
    assert recognized_chapter_count(text)==0
    assert analyze_story(text)['coverage']['processedCharacters']==len(text)


@pytest.mark.parametrize("extension", ["xlsx","csv","tsv"])
def test_dialogue_tables(extension):
    if extension=="xlsx":
        data=archive({
            'xl/workbook.xml':'<workbook xmlns:r="urn:r"><sheets><sheet r:id="r1"/></sheets></workbook>',
            'xl/_rels/workbook.xml.rels':'<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>',
            'xl/sharedStrings.xml':'<sst><si><t>角色</t></si><si><t>台词</t></si></sst>',
            'xl/worksheets/sheet1.xml':'<worksheet><row><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
              '<row><c r="A2" t="inlineStr"><is><t>小云</t></is></c><c r="B2" t="inlineStr"><is><t>走,还是留？</t></is></c></row></worksheet>'})
    else:
        data=('角色,台词\n小云,"走,还是留？"' if extension=='csv' else '角色\t台词\n小云\t走,还是留？').encode()
    text=extract(data,extension)['text']
    assert '小云：走,还是留？' in text
    assert '小云' in {r['name'] for r in analyze_story(text)['characters']}
