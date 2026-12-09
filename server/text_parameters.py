"""Read-only capability inspection and safe provider error summaries."""
from __future__ import annotations
import json
import re
from urllib.parse import quote
import httpx


def inspect_text_parameters(base_url, model, api_key, transport=None):
    # Query only the configured provider; credentials are never attached to a
    # public schema request, an unexpected path, or a redirected destination.
    base=base_url.rstrip('/')
    origin=base[:-3] if base.endswith('/v1') else base
    with httpx.Client(transport=transport,timeout=15,follow_redirects=False) as client:
        schema=client.get(origin+'/openapi.json')
        if not schema.is_success:return {'supported':False,'httpStatus':schema.status_code}
        try: paths=schema.json().get('paths',{})
        except ValueError:return {'supported':False}
        path='/v1/skills/models/{model_name}'
        if path not in paths:return {'supported':False}
        response=client.get(origin+path.replace('{model_name}',quote(model,safe='')),headers={'Authorization':'Bearer '+api_key})
        if not response.is_success:return {'supported':True,'httpStatus':response.status_code}
        body=response.json()
        # Provider capability documents are metadata. Return no request headers,
        # credential values, account information, or server exception bodies.
        if not isinstance(body,dict):return {'supported':True,'httpStatus':200,'invalidDocument':True}
        fields=('id','model','name','type','params','parameters','param_schema','capabilities','linkages','deprecated','deprecation_note','data')
        return {'supported':True,'httpStatus':200,'document':{key:body[key] for key in fields if key in body}}


def provider_error_summary(response, secret=''):
    """Keep actionable validation details and request ID, never echoed inputs."""
    try: body=response.json()
    except ValueError:body={}
    error=body.get('error',{}) if isinstance(body,dict) else {}
    if isinstance(error,str):error={'message':error}
    if not isinstance(error,dict):error={}
    parts=[]
    for key in ('code','type','message'):
        value=error.get(key)
        if isinstance(value,(str,int)):
            text=str(value)
            if secret:text=text.replace(secret,'[已隐藏]')
            text=re.sub(r'(?i)Bearer\s+\S+|\bsk-[A-Za-z0-9_-]+','[已隐藏]',text)
            text=re.sub(r'(?i)(api[_-]?key|token|authorization|password|cookie)\s*[:=]\s*[\"\']?[^\s,;\"\']+',r'\1=[已隐藏]',text)
            parts.append(text[:600])
    details=body.get('detail') if isinstance(body,dict) else None
    if isinstance(details,list):
        for issue in details[:4]:
            if isinstance(issue,dict):
                loc='.'.join(str(x) for x in issue.get('loc',[]) if isinstance(x,(str,int)))
                # FastAPI input/ctx may contain secrets or an entire screenplay.
                kind=issue.get('type','invalid_value')
                parts.append(f'{loc}: {kind}')
    request_id=response.headers.get('x-request-id','')
    if re.fullmatch(r'[A-Za-z0-9_.:-]{1,160}',request_id):parts.append('请求号 '+request_id)
    return '；'.join(dict.fromkeys(parts))[:1600]


def inspect_text_estimates(base_url, model, api_key, transport=None):
    """Compare request options via a declared pricing-only endpoint, never generate."""
    base=base_url.rstrip('/');origin=base[:-3] if base.endswith('/v1') else base
    with httpx.Client(transport=transport,timeout=20,follow_redirects=False) as client:
        schema=client.get(origin+'/openapi.json');schema.raise_for_status()
        if '/v1/pricing-estimate/batch' not in schema.json().get('paths',{}):return {'supported':False}
        options=[{'temperature':.2,'max_tokens':6000},{},{'max_tokens':6000},{'temperature':.2}]
        response=client.post(origin+'/v1/pricing-estimate/batch',headers={'Authorization':'Bearer '+api_key},json={'items':[{'model':model,'modality':'chat','params':params} for params in options],'include_all_channels':True})
        if not response.is_success:return {'httpStatus':response.status_code,'error':provider_error_summary(response,api_key)}
        results=[]
        for entry in response.json().get('results',[]):
            index=entry.get('index',-1);estimate=entry.get('estimate',{})
            row={'index':index,'params':options[index] if isinstance(index,int) and 0<=index<len(options) else {},'error':entry.get('error'),
                 'candidate_count':estimate.get('candidate_count'),'channels':[{'lane':c.get('lane'),'param_schema':c.get('param_schema')} for c in estimate.get('channels',[])]}
            results.append(row)
        return {'httpStatus':response.status_code,'results':results,'generationRequests':0}


def inspect_text_availability(base_url, model, api_key, transport=None):
    """A provider-declared pricing check is optional; never probe generation."""
    base=base_url.rstrip('/');origin=base[:-3] if base.endswith('/v1') else base
    try:
        with httpx.Client(transport=transport,timeout=12,follow_redirects=False) as client:
            schema=client.get(origin+'/openapi.json')
            if not schema.is_success or '/v1/pricing-estimate' not in schema.json().get('paths',{}):
                return {'supported':False,'available':None,'message':'服务商未提供当前模型的免费渠道预检。'}
            response=client.post(origin+'/v1/pricing-estimate',headers={'Authorization':'Bearer '+api_key},json={'model':model,'modality':'chat','params':{'temperature':.2,'max_tokens':6000}})
            if response.is_success:return {'supported':True,'available':True,'message':'当前文本通道免费预检通过。'}
            try: code=response.json().get('error',{}).get('code','')
            except (ValueError,AttributeError):code=''
            detail=provider_error_summary(response,api_key)
            message=('文本密钥绑定的服务商渠道已停用或不适用当前模型，请在服务商解除渠道锁定，或在API设置更换可用的文本配置。' if code=='pinned_channel_unavailable' else '文本服务商拒绝当前请求配置。')
            return {'supported':True,'available':False,'code':code,'message':message,'detail':detail}
    except (httpx.RequestError,ValueError,TypeError,AttributeError):
        # Providers without discovery support keep the standard OpenAI-compatible
        # request path. Never infer that a missing document means an outage.
        return {'supported':False,'available':None,'message':'暂时无法进行免费的文本通道预检，未调用生成接口。'}
