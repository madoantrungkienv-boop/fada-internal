"""Verify the task browser API can create and list actual GoClaw resources."""

from contextlib import closing
import json
from threading import Thread
from uuid import uuid4

from check_access import A, B, LEAD, portal, seed
from check_team_tasks_trial import create, login, request
from company_workspace import configured_tenant_id, enroll
from personal_tenants import TenantDirectory


def verify():
    seed()
    directory=TenantDirectory(portal.ROOT,portal.ai_lifecycle.gateway_port())
    with closing(portal.db()) as conn:
        for email in (A,B,LEAD):
            enroll(conn,directory,email,configured_tenant_id())
    with portal.ThreadingHTTPServer(('127.0.0.1',0),portal.Portal) as server:
        port=server.server_port
        portal.ORIGIN=f'http://localhost:{port}'
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            lead, member, other=(login(port,email) for email in (LEAD,A,B))
            task=create(port,lead)
            marker=uuid4().hex[:8]
            request(port,task,303,cookie=member,form={'decision':'start'})
            for category,title in [('agents','Native QA Agent'),('skills','Native QA Skill')]:
                title += ' '+marker
                request(port,'/ai/work/'+category,204,cookie=member,form={'name':title,'instructions':'Produce a draft for review.'})
                _, visible=request(port,'/v1/fada/work/'+category,200,cookie=member)
                _, hidden=request(port,'/v1/fada/work/'+category,200,cookie=other)
                assert any(item['name']==title for item in json.loads(visible)['items'])
                assert not any(item['name']==title for item in json.loads(hidden)['items'])
                item=next(item for item in json.loads(visible)['items'] if item['name']==title)
                request(port,'/ai/work/'+category,204,cookie=member,
                        form={'resource':item['id'],'name':title+' edited','instructions':'Produce a revised draft.'})
                _, updated=request(port,'/v1/fada/work/'+category+'?resource='+item['id'],200,cookie=member)
                assert json.loads(updated)['name']==title+' edited'
                request(port,'/v1/fada/work/'+category+'?resource='+item['id'],404,cookie=other)
                if category=='agents':
                    _, chat=request(port,'/v1/fada/chat',200,cookie=member)
                    _, other_chat=request(port,'/v1/fada/chat',200,cookie=other)
                    assert any(entry['id']==item['id'] for entry in json.loads(chat)['agents'])
                    assert not any(entry['id']==item['id'] for entry in json.loads(other_chat)['agents'])
                shared=title+' for project'
                request(port,'/ai/work/'+category,204,cookie=lead,form={'name':shared,'instructions':'Use only for this project.'})
                _, created=request(port,'/v1/fada/work/'+category,200,cookie=lead)
                item=next(item for item in json.loads(created)['items'] if item['name']==shared)
                kind=category[:-1]
                request(port,'/jobs/projects',303,cookie=lead,
                        form={'project':1,'resource':item['id'],'action':'share_'+kind})
                scoped='/v1/fada/work/'+category+'?task='+task[5:]
                _, granted=request(port,scoped,200,cookie=member)
                assert any(entry['id']==item['id'] and entry['shared'] for entry in json.loads(granted)['items'])
                request(port,scoped,404,cookie=other)
                request(port,'/jobs/projects',303,cookie=lead,
                        form={'project':1,'resource':item['id'],'action':'revoke_'+kind})
                _, revoked=request(port,scoped,200,cookie=member)
                assert not any(entry['id']==item['id'] for entry in json.loads(revoked)['items'])
            request(port,task,303,cookie=member,form={'draft':'Bàn giao thủ công','revision':0,'assignment_version':0})
            _, data=request(port,'/v1/fada/report',200,cookie=lead)
            assert any(item['id']==task[5:] for item in json.loads(data)['pending'])
            request(port,task,303,cookie=lead,form={'decision':'approve','revision':1})
        finally:
            server.shutdown()
            thread.join()
    print('PASS real Gateway and Portal over HTTP: create private Agent/Skill, actor isolation, Lead report and manual submission')


if __name__=='__main__':
    verify()
