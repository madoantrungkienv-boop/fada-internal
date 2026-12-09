import base64
from contextlib import closing
import hashlib
import json
import socket
import struct
from threading import Event, Thread
import uuid

import gateway_access
import company_chat
from company_workspace import configured_tenant_id
from personal_tenants import TenantProvisionError
from access_policy import is_owner
from native_gateway import GatewayError, identity
from workspace import ACTIVE, can_read, manages

TENANT = '00000000-0000-0000-0000-000000000000'
STATUS = {'Đã giao':'pending','Đang làm':'in_progress','Cần sửa':'in_progress','Bị chặn':'blocked',
          'Chờ duyệt':'in_progress','Đã duyệt':'completed','Hoàn thành':'completed'}


def project_uid(project):
    return str(uuid.uuid5(uuid.NAMESPACE_URL,f'https://fada.mkstudio.io.vn/jobs/projects/{project["id"]}'))


def job_uid(job):
    return str(uuid.UUID(job['id']))


def accessible_projects(c, person):
    return [p for p in c.execute('SELECT * FROM projects ORDER BY name') if manages(c,person,p['id'])
            or c.execute('SELECT 1 FROM jobs WHERE project_id=? AND assignee=? LIMIT 1',
                         (p['id'],person['email'])).fetchone()]


def visible_task(c, person, task_id):
    try:
        plain=uuid.UUID(task_id).hex
    except (TypeError,ValueError,AttributeError):
        return None
    task=c.execute('SELECT * FROM jobs WHERE id=? OR native_task_id=?',(plain,str(uuid.UUID(plain)))).fetchone()
    return task if can_read(c,person,task) else None


def team_data(p):
    return {'id':project_uid(p),'name':p['name'],'description':'Dự án Fada','status':'active',
            'created_by':'fada','lead_agent_id':'','settings':{'version':2},'member_count':0}


def task_data(job, project, person):
    return {'id':job_uid(job),'team_id':project_uid(project),'subject':job['title'],
            'identifier':job['native_task_code'] or 'FADA-'+job['id'][:8].upper(),
            'description':job['brief'],'status':STATUS.get(job['status'],'pending'),
            'priority':1 if job['priority']=='Cao' else 0,
            'assignee_user_id':identity(job['assignee']),'user_id':identity(person['email']),
            'task_type':'fada-human','progress_step':job['status'],'comment_count':0,'attachment_count':0}


EMPTY = {'status':{},'health':{'status':'ok'},'agents.list':{'agents':[]},'agents.links.list':{'links':[]},
         'sessions.list':{'sessions':[],'count':0},'skills.list':{'skills':[]},
         'config.get':{},'device.pair.list':{'devices':[]},'usage.summary':{},'usage.get':{},'cron.list':{'jobs':[]}}

class Denied(Exception):
    pass


def rpc(c,person,method,args,root=None):
    tenant=configured_tenant_id() or TENANT
    if method=='connect':
        owner=is_owner(person)
        return {'role':'owner' if owner else 'operator','tenant_id':tenant,'tenant_slug':'fada','tenant_name':'Fada',
                'user_id':identity(person['email']),
                'is_owner':owner,'is_master_scope':owner,'edition':'standard','server':{'name':'Fada'}}
    if method in ('tenants.list','tenants.mine'):
        return {'tenants':[{'id':tenant,'name':'Fada','slug':'fada','role':'operator'}]}
    if method in ('fada.chat.list','fada.chat.get'):
        chat_id=args.get('id','') if method=='fada.chat.get' else ''
        if method=='fada.chat.get' and (not isinstance(chat_id,str) or len(chat_id)!=32):
            raise Denied()
        try:
            return company_chat.load(c,person,chat_id)
        except (PermissionError,LookupError):
            raise Denied() from None
    if root and is_owner(person) and method in gateway_access.OWNER_RPC:
        return gateway_access.owner_call(root,person,method,args)
    if method in EMPTY:
        return EMPTY[method]
    if method=='teams.list':
        teams=[team_data(p) for p in accessible_projects(c,person)]
        return {'teams':teams,'count':len(teams)}
    allowed=('teams.get','teams.scopes','teams.tasks.list','teams.tasks.get','teams.tasks.get-light',
             'teams.tasks.events','teams.tasks.comments')
    if method not in allowed:
        raise Denied()
    project=next((p for p in accessible_projects(c,person) if project_uid(p)==args.get('teamId')),None)
    if project is None:
        raise Denied()
    if method=='teams.get':
        return {'team':team_data(project),'members':[]}
    if method=='teams.scopes':
        return {'scopes':[]}
    if method=='teams.tasks.list':
        tasks=[task_data(j,project,person) for j in c.execute('SELECT * FROM jobs WHERE project_id=? ORDER BY due',(project['id'],))
               if can_read(c,person,j)]
        status=args.get('status')
        tasks=[task for task in tasks if task['status']==status] if status and status!='all' else tasks
        return {'tasks':tasks,'count':len(tasks)}
    task=visible_task(c,person,args.get('taskId'))
    if not task or task['project_id']!=project['id']:
        raise Denied()
    data=task_data(task,project,person)
    if method=='teams.tasks.events':
        return {'events':[]}
    if method=='teams.tasks.comments':
        return {'comments':[]}
    return {'task':data,'comments':[],'events':[],'attachments':[]}


def write_frame(sock,opcode,payload):
    length=len(payload)
    header=bytes([length]) if length<126 else b'\x7e'+struct.pack('!H',length) if length<=65535 else b'\x7f'+struct.pack('!Q',length)
    sock.sendall(bytes([0x80|opcode])+header+payload)


def receive_frame(reader):
    data=reader.read(2)
    if len(data)!=2:
        raise EOFError()
    flags,length=data
    if flags not in (0x81,0x88,0x89,0x8a) or not length&128:
        raise ValueError('Invalid frame')
    length&=127
    if length in (126,127):
        length=int.from_bytes(reader.read(2 if length==126 else 8),'big')
    if length>65536:
        raise ValueError('Frame too large')
    mask=reader.read(4)
    message=reader.read(length)
    if len(mask)!=4 or len(message)!=length:
        raise EOFError()
    return flags&15,bytes(v^mask[i%4] for i,v in enumerate(message))


def serve(handler,db,root):
    key=handler.headers.get('Sec-WebSocket-Key','')
    try:
        correct=len(base64.b64decode(key,validate=True))==16
    except ValueError:
        correct=False
    if not correct or handler.headers.get('Upgrade','').lower()!='websocket' or handler.headers.get('Sec-WebSocket-Version')!='13':
        return handler.send(400)
    with closing(db()) as c:
        initial=handler.person(c)
        if initial is None:
            return handler.send(403)
    expected=(initial['email'],initial['role'])
    def active(c):
        person=handler.person(c)
        return person if person and (person['email'],person['role'])==expected else None
    accept=base64.b64encode(hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
    handler.send_response(101)
    for name,val in [('Upgrade','websocket'),('Connection','Upgrade'),('Sec-WebSocket-Accept',accept)]:
        handler.send_header(name,val)
    handler.end_headers()
    handler.close_connection=True
    handler.connection.settimeout(90)
    connected=False
    stopped=Event()

    def watch_session():
        while not stopped.wait(1):
            try:
                with closing(db()) as c:
                    if active(c):
                        continue
            except OSError:
                pass
            try:
                handler.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return

    watcher=Thread(target=watch_session,daemon=True)
    watcher.start()
    try:
        while True:
            opcode,raw=receive_frame(handler.rfile)
            if opcode==8:
                write_frame(handler.connection,8,b'')
                break
            if opcode==9:
                write_frame(handler.connection,10,raw)
                continue
            if opcode==10:
                continue
            msg=json.loads(raw)
            if not isinstance(msg,dict) or msg.get('type')!='req' or not isinstance(msg.get('id'),str):
                raise ValueError('Invalid request')
            method,args=msg.get('method'),msg.get('params') or {}
            response={'type':'res','id':msg['id']}
            with closing(db()) as c:
                person=active(c)
                try:
                    if not person or not isinstance(args,dict) or not isinstance(method,str) or (not connected and method!='connect'):
                        raise Denied()
                    result=rpc(c,person,method,args,root)
                    if not active(c):
                        raise Denied()
                    connected=True
                    response.update(ok=True,payload=result)
                except (Denied,gateway_access.Denied):
                    response.update(ok=False,error={'code':'UNAUTHORIZED' if person else 'TENANT_ACCESS_REVOKED','message':'Tài khoản chưa có quyền cho thao tác này.'})
                except (GatewayError,OSError,TenantProvisionError):
                    response.update(ok=False,error={'code':'UNAVAILABLE','message':'GoClaw chưa phản hồi.'})
            write_frame(handler.connection,1,json.dumps(response,ensure_ascii=False).encode())
            if not person:
                break
    except (OSError,EOFError,ValueError,UnicodeError):
        return
    finally:
        stopped.set()
