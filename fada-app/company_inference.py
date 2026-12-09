"""Invoke the owner-bound GoClaw endpoint with an authenticated Portal actor."""
import json
import re
import secrets
import time
from urllib.error import HTTPError
from uuid import UUID

from ai_lifecycle import check_connection,cleanup_company,epoch,gateway_port,resource_lock
from company_workspace import PERSONAL,company_lease
from personal_ai import cipher
from personal_tenants import TenantProvisionError
from task_pipeline import StaleRun


class ModelUnavailable(ValueError):
    pass


def run(c,root,email,connection,messages,*,authorize,read_task=None,native_task=None):
    if authorize is None:
        raise TenantProvisionError('An authenticated Portal session is required')
    generation=epoch(c,email)+1

    def recheck():
        check_connection(c,email,connection)
        person=authorize(c)
        if not person or person['email']!=email or epoch(c,email)+1!=generation:
            raise StaleRun()
        if read_task is not None:
            read_task()

    def reference(call):
        try:
            result=call(PERSONAL)
        except HTTPError as error:
            if error.code!=409:
                raise
            result={}
        if result.get('generation',0)<generation:
            result=call(PERSONAL,{'display_name':connection['display_name'],'kind':connection['provider'],
                'credential':cipher(root).decrypt(connection['credential']).decode(),
                'generation':generation},method='PUT')
        if result.get('generation')!=generation or result.get('kind')!=connection['provider']:
            raise StaleRun()
        return str(UUID(result['id']))

    started=int(time.time())
    try:
        recheck()
        with company_lease(c,root,gateway_port(),email,authorize=authorize) as (scope,call):
            with resource_lock(root,email):
                recheck()
                if not cleanup_company(c,root,email=email):
                    raise ModelUnavailable('Chưa xác nhận ngắt khóa AI cũ.')
                ref=reference(call)
            params={'provider_id':ref,'generation':generation,'model':connection['model']}
            if native_task:
                params.update(native_task)
                endpoint=PERSONAL+'/work/run'
            else:
                params.update(messages=messages,task_reader=read_task is not None)
                endpoint=PERSONAL+'/run'
            recheck()
            result=call(endpoint,params)
            tokens=(result.get('usage') or {}).get('total_tokens')
            tool_calls=result.get('tool_calls') or []
            if tool_calls:
                if native_task or read_task is None or len(tool_calls)!=1:
                    raise ModelUnavailable('Agent yêu cầu công cụ ngoài phạm vi.')
                tool=tool_calls[0]
                tool_id=tool.get('id','')
                if (tool.get('name')!='read_current_task' or tool.get('arguments') or tool.get('parse_error') or
                        not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,120}',tool_id)):
                    raise ModelUnavailable('Agent yêu cầu công cụ ngoài phạm vi.')
                recheck()
                data=read_task()
                params['messages']=[*messages,
                    {'role':'assistant','content':'','tool_calls':[{'id':tool_id,'name':'read_current_task','arguments':{}}]},
                    {'role':'tool','tool_call_id':tool_id,'tool_name':'read_current_task','content':json.dumps(data,ensure_ascii=False)}]
                params['task_reader']=False
                recheck()
                result=call(PERSONAL+'/run',params)
                tool_tokens=(result.get('usage') or {}).get('total_tokens')
                tokens=tokens+tool_tokens if type(tokens) is int and type(tool_tokens) is int else None
            recheck()
    except HTTPError as error:
        if error.code in (401,403,409):
            raise ModelUnavailable('Kết nối AI chưa sử dụng được. Kiểm tra lại khóa và mô hình.') from None
        raise
    content=result.get('content')
    if result.get('tool_calls') or not isinstance(content,str) or not content.strip():
        raise ModelUnavailable('Model chưa trả kết quả.')
    if type(tokens) is not int or tokens<0:
        tokens=None
    return content[:16000],tokens,('fada-'+secrets.token_hex(16),email,scope.tenant_id,
                                    ref,connection['model'],started,int(time.time()),tokens)
