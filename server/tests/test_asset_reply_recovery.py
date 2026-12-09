import json
import sqlite3
from collections import Counter

import httpx
from fastapi.testclient import TestClient

from server.app import AssetCardBatchResult, AssetItem
from server.asset_reply import parse_asset_drafts
from server.model_reply import decode_chat_response, retain_chat_response
from server.tests.test_asset_automation import AssetsModel, seed_assets, start, image_config
from server.tests.test_longform import app_for


class RepairModel(AssetsModel):
    def __init__(self, mode):
        super().__init__(); self.mode=mode; self.bad_id=None

    def respond(self, request):
        if self.mode == 'unknown-image' and request.url.path.endswith('/media/generate'):
            self.submissions.append(json.loads(request.content))
            raise httpx.ReadTimeout('mock response lost after submit', request=request)
        response=super().respond(request)
        if not request.url.path.endswith('/chat/completions'):
            return response
        body=json.loads(request.content)
        try: requested=json.loads(body['messages'][-1]['content'])
        except ValueError: return response
        if 'assets' not in requested or 'visualStandard' not in requested:
            return response
        payload=response.json(); message=payload['choices'][0]['message']
        assets=json.loads(message['content'])['assets']
        if self.mode=='shrink' and len(self.text_batches)==1:
            message['content']='{ not complete'
        elif self.mode=='truncated' and len(self.text_batches)==1:
            message['content']='{"assets":['+json.dumps(assets[0],ensure_ascii=False)+',{"id":'
            payload['choices'][0]['finish_reason']='length'
        elif self.mode in ('one-missing', 'persistent'):
            self.bad_id=self.bad_id or assets[-1]['id']
            if self.mode=='persistent' or len(self.text_batches)==1:
                assets=[a for a in assets if a['id']!=self.bad_id]
            message['content']=json.dumps({'assets':assets},ensure_ascii=False)
        elif self.mode=='blocks':
            message['content']=[{'type':'text','text':'```json\n'+json.dumps(assets,ensure_ascii=False)+'\n```'}]
        elif self.mode=='envelope':
            return httpx.Response(200,json={'wrong':'endpoint'})
        message['reasoning_content']='private mock reasoning must not be retained'
        return httpx.Response(200,json=payload)


def test_missing_row_is_repaired_without_repeating_good_rows(tmp_path):
    model=RepairModel('one-missing')
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,10);image_config(client)
        state=start(client,prefix,lib)
        assert state['status']=='completed',state
        assert [len(g) for g in model.text_batches]==[8,1,2]
        assert model.text_batches[1][0]['id']==model.bad_id
        assert len(model.submissions)==10
        with sqlite3.connect(tmp_path/'mingyan.sqlite3') as db:
            rows=db.execute('select status,response from asset_automation_replies').fetchall()
        assert [r[0] for r in rows]==['partial','complete','complete']
        assert 'private mock reasoning' not in str(rows)
        before=len(model.text_batches)
        for _ in range(3): client.get(prefix+'/assets/automation')
        assert len(model.text_batches)==before


def test_persistent_bad_card_is_bounded_others_generate_then_resume_appends_only_missing_job(tmp_path):
    model=RepairModel('persistent')
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,12);image_config(client)
        state=start(client,prefix,lib)
        assert state['status']=='failed' and state['pendingPreparation']==1,state
        assert state['prepared']==11 and state['completed']==11
        assert state['preparationProblems'][0]['reason']=='未返回该资产'
        counts=Counter(a['id'] for group in model.text_batches for a in group)
        assert counts[model.bad_id]==3 and max(counts.values())==3
        assert all(count==1 for aid,count in counts.items() if aid!=model.bad_id)
        saved=client.get(prefix+'/assets').json(); old_images={a['id']:a['referenceImages'] for a in saved['items']}
        batch_id=state['batchId']; before=len(model.text_batches)
        model.mode='good'
        state=start(client,prefix,saved)
        assert state['status']=='completed' and state['completed']==12,state
        assert state['batchId']==batch_id and len(model.submissions)==12
        assert len(model.text_batches)==before+1 and len(model.text_batches[-1])==1
        after=client.get(prefix+'/assets').json()
        assert all(a['referenceImages']==old_images[a['id']] for a in after['items'] if a['id']!=model.bad_id)


def test_entire_invalid_group_is_automatically_split(tmp_path):
    model=RepairModel('shrink')
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,9);image_config(client)
        state=start(client,prefix,lib)
        assert state['status']=='completed',state
        assert [len(g) for g in model.text_batches]==[8,4,4,1]
        assert len(model.submissions)==9


def test_truncated_reply_keeps_complete_top_level_cards_only(tmp_path):
    model=RepairModel('truncated')
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,3);image_config(client)
        state=start(client,prefix,lib)
        assert state['status']=='completed',state
        assert [len(g) for g in model.text_batches]==[3,2]
        assert model.text_batches[0][0]['id'] not in {a['id'] for a in model.text_batches[1]}


def test_content_blocks_and_root_array_are_accepted(tmp_path):
    model=RepairModel('blocks')
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,2);image_config(client)
        assert start(client,prefix,lib)['status']=='completed'
        assert len(model.text_batches)==1


def test_wrong_endpoint_stops_without_retry_loop(tmp_path):
    model=RepairModel('envelope')
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,2);image_config(client)
        state=start(client,prefix,lib)
        assert state['status']=='failed' and '未自动重试' in state['error']
        assert len(model.text_batches)==1 and not model.submissions


def test_ambiguous_image_submit_is_not_automatically_or_on_resume_reposted(tmp_path):
    model=RepairModel('unknown-image')
    with TestClient(app_for(tmp_path,model)) as client:
        prefix,lib=seed_assets(client,2);image_config(client)
        state=start(client,prefix,lib)
        assert state['status']=='interrupted' and '提交结果未知' in state['error'],state
        assert len(model.submissions)==2
        state=start(client,prefix,client.get(prefix+'/assets').json())
        assert state['status']=='interrupted' and len(model.submissions)==2


def card(aid, name='站务员'):
    return dict(id=aid,kind='character',name=name,description='剧本中负责站台值守的人物，穿着工作服，承担接收信件和引导旅客的职责。',
                visualAnchor='轮廓、年龄、身高、五官比例、衣物结构、固定主色和材质应保持统一，采用清楚的视觉识别点。'*3,
                continuityNotes='固定人物身份、五官、身高和基本比例，状态变化使用新版本，不覆盖已确认的服装和外观。')


def test_card_validation_rejects_wrong_identity_and_duplicates_but_preserves_siblings():
    items=[AssetItem(id=str(i),name=f'站务员{i}',kind='character') for i in range(4)]
    rows=[card(a.id,a.name) for a in items]
    rows[0]['id']='other-project-id'
    rows[1]['description']='短'
    rows.append(rows[2].copy())
    good,issues=parse_asset_drafts({'assets':rows},items,AssetCardBatchResult)
    assert [a.id for a in good]==['3']
    assert issues=={'0':'未返回该资产','1':'资产说明不足30字符','2':'同一资产重复返回'}
    del rows[3]['id']
    good,_=parse_asset_drafts({'assets':[rows[3]]},items,AssetCardBatchResult)
    assert [a.id for a in good]==['3']


def test_asset_reply_retention_scrubs_key_and_ignores_nested_fake_card_prefix():
    raw=json.dumps({'choices':[{'message':{'content':'{"assets":'+json.dumps([card('x')])+',"api_key":"secret-value"}',
                               'reasoning_content':'hidden'},'finish_reason':'stop'}]})
    retained=retain_chat_response(raw,'secret-value')
    assert 'secret-value' not in json.dumps(retained) and 'hidden' not in json.dumps(retained)
    result=decode_chat_response(retained,list_key='assets')
    assert result['assets'][0]['id']=='x'
    nested={'example':{'assets':[card('unrelated')]}}
    from server.model_reply import complete_episode_prefix
    assert complete_episode_prefix(json.dumps(nested)[:-1],array_key='assets',identity_keys=('id','name'))==[]
