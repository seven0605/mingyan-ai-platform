import json
import httpx
from server.text_parameters import inspect_text_parameters, inspect_text_estimates, provider_error_summary


def test_public_schema_and_same_provider_metadata_only_never_generate_or_return_secret():
    calls=[]
    def respond(req):
        calls.append((req.method,req.url.path));assert req.method=='GET'
        if req.url.path=='/openapi.json':
            assert 'authorization' not in req.headers
            return httpx.Response(200,json={'paths':{'/v1/skills/models/{model_name}':{}}})
        assert req.headers['authorization']=='Bearer synthetic-key'
        return httpx.Response(200,json={'name':'user-model','params':[{'name':'thinking_budget','enum':['low','medium']}], 'account':'private','authorization':'must-not-return'})
    result=inspect_text_parameters('https://configured.invalid/v1','user-model','synthetic-key',httpx.MockTransport(respond))
    assert result['httpStatus']==200 and result['document']['params']
    assert 'synthetic-key' not in json.dumps(result) and 'private' not in json.dumps(result)
    assert calls==[('GET','/openapi.json'),('GET','/v1/skills/models/user-model')]


def test_provider_without_declared_metadata_endpoint_never_receives_credential():
    def respond(req):
        assert 'authorization' not in req.headers
        return httpx.Response(200,json={'paths':{}})
    assert inspect_text_parameters('https://configured.invalid','user-model','synthetic-key',httpx.MockTransport(respond))=={'supported':False}


def test_safe_errors_keep_field_code_and_request_id_but_remove_secret_and_echoed_inputs():
    response=httpx.Response(422,json={'error':{'code':'unsupported_param_combo','message':'Invalid max_tokens; synthetic-key Bearer hidden-token'},'detail':[{'loc':['body','temperature'],'type':'extra_forbidden','input':{'api_key':'synthetic-key','original':'entire novel'}}]},headers={'x-request-id':'req-123'})
    result=provider_error_summary(response,'synthetic-key')
    assert 'unsupported_param_combo' in result and 'max_tokens' in result and 'body.temperature' in result and 'req-123' in result
    assert all(value not in result for value in ('synthetic-key','hidden-token','entire novel'))


def test_capability_estimate_cannot_call_generation():
    def respond(req):
        if req.method=='GET':return httpx.Response(200,json={'paths':{'/v1/pricing-estimate/batch':{}}})
        assert req.url.path=='/v1/pricing-estimate/batch'
        body=json.loads(req.content);assert all('messages' not in item for item in body['items'])
        return httpx.Response(200,json={'results':[{'index':0,'error':{'code':'unsupported_param_combo'}},{'index':1,'estimate':{'candidate_count':1,'channels':[]}}]})
    result=inspect_text_estimates('https://configured.invalid','user-model','synthetic-key',httpx.MockTransport(respond))
    assert result['generationRequests']==0 and result['results'][0]['error']['code']=='unsupported_param_combo'
