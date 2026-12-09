import hashlib
import io
import zipfile
import personal_agents
import native_api
import task_pipeline as pipeline
from fada_views import badge, date_label, due_state, display_names, person_label, heading, result_markup
import hmac
import html
import json
import logging
import os
import re
import secrets
import sqlite3
import sys
import time
from threading import Thread
from contextlib import closing
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit
from urllib.request import urlopen
import ai_login
import account_password
import ai_lifecycle
import company_chat
import company_knowledge
import goclaw_work
from company_inference import ModelUnavailable
from company_workspace import configured_tenant_id,enroll
from personal_tenants import TenantDirectory,TenantProvisionError
import staff_board
import work_database
import access_policy as access
import gateway_access
from native_gateway import identity
from native_gateway import master, GatewayError
from login_mail import send_login
from workspace import ACTIVE, VN, can_read, deadline, manages, migrate, record
from datetime import datetime, timedelta
from cryptography.fernet import InvalidToken
from personal_ai import PROFILES, cipher
from facebook_publish import media_kind, publish
from goclaw_bridge import run as run_goclaw
from goclaw_bridge import inventory
from integrations import connect_facebook, connect_telegram, load_settings, save_settings, settings_path

ROOT = Path(os.environ.get('FADA_ROOT', '/opt/fada'))
ORIGIN = os.environ.get('FADA_ORIGIN', 'https://fada.mkstudio.io.vn')
COOKIE = '__Host-fada'
RECOVERY_LINK = '<a href="/join/forgot-password">Quên mật khẩu?</a>'
WORKFLOWS = {
    'social': ('Nội dung social', ('Đọc brief và tài liệu thương hiệu', 'Soạn caption', 'Chuẩn bị ảnh hoặc video', 'Rà soát và nộp duyệt')),
    'general': ('Công việc tổng quát', ('Xác nhận yêu cầu', 'Thực hiện', 'Kiểm tra và nộp duyệt')),
}
SKILLS = {
    'caption': ('Caption social', 'Soạn 2 hook và 1 caption hoàn chỉnh có CTA. Bám brand voice, không tự đặt giá hoặc thông số.'),
    'visual': ('Brief thiết kế', 'Đề xuất concept, bố cục, headline và prompt tạo ảnh. Nêu rõ tài liệu đầu vào còn thiếu.'),
    'review': ('Rà soát trước khi nộp', 'Đối chiếu từng tiêu chí với brief. Liệt kê lỗi cần sửa rồi đề xuất bản chỉnh.'),
}
STATUSES = ('Đã giao', 'Đang làm', 'Bị chặn', 'Chờ duyệt', 'Cần sửa', 'Đã duyệt', 'Hoàn thành')


def db():
    dsn_file = os.environ.get('FADA_WORK_DATABASE_FILE')
    if dsn_file:
        return work_database.connect(Path(dsn_file).read_text(encoding='utf8').strip())
    conn = sqlite3.connect(ROOT / 'portal.sqlite3', timeout=10)
    conn.row_factory = sqlite3.Row
    return conn

def initialize():
    with closing(db()) as c, c:
        if isinstance(c, work_database.Database):
            c.execute('BEGIN IMMEDIATE')
            access.bootstrap(c,json.loads((ROOT / 'bootstrap-roles.json').read_text()))
            return
        c.executescript("""
        CREATE TABLE IF NOT EXISTS people (email TEXT PRIMARY KEY, role TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS invites (digest TEXT PRIMARY KEY, email TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (digest TEXT PRIMARY KEY, email TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS jobs (
          id TEXT PRIMARY KEY, title TEXT NOT NULL, brief TEXT NOT NULL, assignee TEXT NOT NULL,
          due TEXT NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
          draft TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS job_workflows (
          job_id TEXT PRIMARY KEY REFERENCES jobs(id), template TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS job_checklist (
          job_id TEXT NOT NULL REFERENCES jobs(id), step INTEGER NOT NULL,
          PRIMARY KEY(job_id,step)
        );
        CREATE TABLE IF NOT EXISTS attachments (
          id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
          name TEXT NOT NULL, data BLOB NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ai_connections (
          email TEXT PRIMARY KEY, credential BLOB NOT NULL, model TEXT NOT NULL, notes TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ai_runs (
          id TEXT PRIMARY KEY, email TEXT NOT NULL, job_id TEXT NOT NULL,
          profile TEXT NOT NULL, model TEXT NOT NULL, output TEXT NOT NULL,
          tokens INTEGER, created INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS facebook_receipts (
          job_id TEXT NOT NULL, revision INTEGER NOT NULL, page_id TEXT NOT NULL,
          status TEXT NOT NULL, post_id TEXT, permalink TEXT, PRIMARY KEY(job_id,revision)
        );
        """)
        migrate(c)
        c.execute('BEGIN IMMEDIATE')
        columns = {row['name'] for row in c.execute('PRAGMA table_info(facebook_receipts)')}
        for column, default in (('asset_id', ''), ('kind', 'text')):
            if column not in columns:
                c.execute(f"ALTER TABLE facebook_receipts ADD COLUMN {column} TEXT NOT NULL DEFAULT '{default}'")
        roles = json.loads((ROOT / 'bootstrap-roles.json').read_text())
        access.bootstrap(c,roles)

def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()

def invite(email):
    key = secrets.token_urlsafe(32)
    with closing(db()) as c, c:
        if not c.execute('SELECT 1 FROM people WHERE email=? AND email NOT IN (SELECT email FROM locked_people)', (email,)).fetchone():
            raise ValueError('Unknown account')
        c.execute('DELETE FROM invites WHERE email=?', (email,))
        c.execute('INSERT INTO invites VALUES (?,?,?)', (digest(key), email, int(time.time()) + 86400))
    return ORIGIN + '/join#' + key

def redeem(key):
    session = secrets.token_urlsafe(32)
    with closing(db()) as c, c:
        row = c.execute('DELETE FROM invites WHERE digest=? AND expires>? RETURNING email',
                        (digest(key), int(time.time()))).fetchone()
        if not row or c.execute('SELECT 1 FROM locked_people WHERE email=?', (row['email'],)).fetchone():
            return None
        c.execute('INSERT INTO sessions VALUES (?,?,?)', (digest(session), row['email'], int(time.time()) + 86400))
    return session

def landing(value):
    return value if re.fullmatch(r'/job/[a-f0-9]{32}',value) else '/'


def esc(v):
    return html.escape(str(v), quote=True)

def page(title, body, role=None, current='/jobs/board', *, include_heading=True):
    logo = '<img src="/brand/logo.png" alt="Fada" width="114" height="38">'
    brand = f'<a class="brand" href="/">{logo}<span>Hệ thống nội bộ Fada</span></a>'
    if role:
        destinations = [('/jobs/board','Công việc'), ('/ai/agents','Agent cá nhân'), ('/ai/skills','Skill cá nhân'), ('/account','Tài khoản')]
        if role in (access.OWNER,access.LEAD):
            destinations[1:1] = [('/jobs/projects','Dự án'),('/team','Thành viên'),('/report','Báo cáo')]
            destinations.extend([('/integrations','Tích hợp'),('/overview','GoClaw')])
        links = ''.join(f'<a href="{url}"'+(' aria-current="page"' if current==url else '')+f'>{label}</a>'
                        for url,label in destinations)
        navigation = f'<aside class="sidebar">{brand}<nav class="primary-nav" aria-label="Không gian Fada">{links}</nav></aside>'
    else:
        navigation = f'<header class="guest">{brand}</header>'
    top=heading(title) if include_heading else ''
    return ('<!doctype html><html lang="vi"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{esc(title)} · Hệ thống nội bộ Fada</title><link rel="stylesheet" href="/brand/workspace.css"></head>'
            f'<body><div class="{"shell" if role else "public"}">{navigation}<main>{top}{body}</main></div></body></html>')


class Portal(BaseHTTPRequestHandler):
    def log_request(self, code='-', size='-'):
        self.log_message('%s %s %s', self.command, urlsplit(self.path).path, code)

    def session_ref(self):
        cookie = SimpleCookie(self.headers.get('Cookie', ''))
        return digest(cookie[COOKIE].value) if COOKIE in cookie else ''

    def send(self, status, body='', headers=(), content_type='text/html; charset=utf-8'):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        for k, v in [('Content-Type', content_type), ('Content-Length', str(len(data))),
                     ('Cache-Control', 'no-store'), ('Referrer-Policy', 'same-origin'),
                     ('X-Content-Type-Options', 'nosniff'), ('X-Frame-Options', 'DENY'), *headers]:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, path='/', headers=()):
        if self.headers.get('X-Fada-Client')=='native':
            return self.send(200,json.dumps({'location':path}),headers=headers,content_type='application/json')
        self.send(303, headers=[('Location', path), *headers])

    def person(self, c):
        cookie = SimpleCookie(self.headers.get('Cookie', ''))
        key = cookie.get(COOKIE)
        if not key:
            return None
        return access.session_person(c,digest(key.value))

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/brand/logo.png':
            return self.send(200, Path(__file__).with_name('logo.png').read_bytes(), content_type='image/png')
        if path in ('/brand/fada.js','/brand/dashboard.css','/brand/workspace.css','/brand/workspace.js'):
            asset = path.rsplit('/',1)[1]
            content_type = 'application/javascript; charset=utf-8' if asset.endswith('.js') else 'text/css; charset=utf-8'
            return self.send(200, Path(__file__).with_name(asset).read_bytes(), content_type=content_type)
        if path == '/staff-ws' and self.headers.get('Origin')==ORIGIN:
            return staff_board.serve(self,db,ROOT)
        if path in ('/goclaw/access','/brand/session.js'):
            return self.send(410)
        if path == '/health':
            return self.send(200, 'ok')
        if path == '/join':
            after = landing(parse_qs(urlsplit(self.path).query).get('next',[''])[0])
            reset_message = '<p role="status">Đã đặt lại mật khẩu. Hãy đăng nhập bằng mật khẩu mới.</p>' if urlsplit(self.path).query == 'password=reset' else ''
            return self.send(200, page('Đăng nhập Fada', reset_message + '''<form method="post" action="/join">
<input type="hidden" name="next" value="''' + esc(after) + '''">
<label id="code">Mã đăng nhập<input name="key" maxlength="43" autocomplete="off" required></label>
<button>Tiếp tục với mã đăng nhập</button></form>
<section><h2>Đăng nhập bằng mật khẩu</h2><form method="post" action="/join">
<input type="hidden" name="next" value="''' + esc(after) + '''">
<label>Email<input name="email" type="email" autocomplete="username" maxlength="254" required></label>
<label>Mật khẩu<input name="password" type="password" autocomplete="current-password" maxlength="256" required></label>
<button name="action" value="password">Đăng nhập</button></form><p>''' + RECOVERY_LINK + '''</p></section>
<section><h2>Nhận link qua email</h2><form method="post" action="/join">
<input type="hidden" name="next" value="''' + esc(after) + '''">
<label>Email được mời<input name="email" type="email" maxlength="254" required></label>
<button name="action" value="request">Gửi link đăng nhập</button></form></section>
<script>const key=location.hash.slice(1);if(/^[A-Za-z0-9_-]{43}$/.test(key)){const input=document.querySelector('input[name="key"]');input.value=key;input.type='hidden';document.querySelector('#code').hidden=true;history.replaceState(null,'',location.pathname+location.search)}</script>'''))
        if path == '/join/forgot-password':
            return self.send(200,page('Quên mật khẩu','''<p>Nhập email bạn dùng để đăng nhập Fada.</p>
<form method="post" action="/join/forgot-password">
<label>Email<input name="email" type="email" autocomplete="username" maxlength="254" required></label>
<button>Gửi link đặt lại mật khẩu</button></form><p><a href="/join">Về đăng nhập</a></p>'''))
        if path == '/join/reset-password':
            return self.reset_page()
        if path == '/ai/openrouter/callback':
            values = parse_qs(urlsplit(self.path).query)
            state = esc(values.get('state',[''])[0][:128])
            code = esc(values.get('code',[''])[0][:2048])
            if not state or not code:
                return self.redirect('/ai?connection=failed')
            body = f'''<form method="post" action="/ai/openrouter/callback">
<input type="hidden" name="state" value="{state}"><input type="hidden" name="code" value="{code}">
<button>Hoàn tất kết nối OpenRouter</button></form><script>history.replaceState(null,'','/ai/openrouter/callback')</script>'''
            return self.send(200, page('Kết nối OpenRouter', body))
        with closing(db()) as c:
            person = self.person(c)
            if path.startswith('/v1/fada/'):
                if not person:
                    return self.send(401,'{}',content_type='application/json')
                try:
                    data=native_api.data(c,person,path[len('/v1/fada/'):],parse_qs(urlsplit(self.path).query),ROOT,self.person)
                except PermissionError:
                    return self.send(403,'{}',content_type='application/json')
                except LookupError:
                    return self.send(404,'{}',content_type='application/json')
                except (TenantProvisionError,GatewayError,OSError,ValueError):
                    return self.send(503,'{}',content_type='application/json')
                return self.send(200,json.dumps(data,ensure_ascii=False),content_type='application/json')
            if path == '/_owner-auth':
                return self.send(204 if access.is_owner(person) else 403)
            if path == '/_fada-auth':
                if not person:
                    return self.send(403)
                return self.send(204)
            if path.startswith('/v1/'):
                return gateway_access.http(self,person,ROOT,ORIGIN,db)
            if path == '/jobs/board-task' and person:
                taskid=parse_qs(urlsplit(self.path).query).get('task',[''])[0]
                task=staff_board.visible_task(c,person,taskid)
                if not task:
                    return self.send(404)
                files=[{'name':r['name'],'url':'/attachment/'+r['id']} for r in
                       c.execute('SELECT id,name FROM attachments WHERE job_id=?',(task['id'],))]
                reviews=[dict(r) for r in c.execute(
                    "SELECT event,actor,note FROM job_history WHERE job_id=? AND event IN ('Nhận xét','Cần sửa','Đã duyệt') AND note<>'' ORDER BY id DESC LIMIT 12",
                    (task['id'],))]
                managed=manages(c,person,task['project_id'])
                data={'id':task['id'],'due':task['due'],'status':task['status'],'assignee':task['assignee'],
                      'brief':task['brief'],'draft':task['draft'],'files':files,'revision':task['revision'],'reviews':reviews,
                      'canReview':managed and task['revision']>0, 'canWork':task['assignee']==person['email'] and task['status'] in ACTIVE}
                return self.send(200,json.dumps(data),content_type='application/json; charset=utf-8')
            if not person:
                next_path = landing(path)
                if next_path != '/':
                    return self.redirect('/join?next=' + quote(next_path,safe=''))
                return self.send(200, page('Hệ thống nội bộ Fada', '<p>Dùng link đăng nhập được cấp cho tài khoản của bạn.</p><p><a href="/join">Đăng nhập</a></p>')) if path == '/' else self.send(403, page('Cần đăng nhập', ''))
            if path == '/':
                return self.redirect('/work' if self.headers.get('X-Fada-UI-Release')=='native' else '/jobs/board')
            if self.headers.get('X-Fada-UI-Release')=='native':
                destination=native_api.legacy_location(path)
                if destination:
                    query=urlsplit(self.path).query
                    return self.redirect(destination+(('&' if '?' in destination else '?') + query if query else ''))
            if path == '/jobs/board':
                return self.dashboard(c, person)
            if path == '/jobs/skills':
                return self.redirect('/ai/skills')
            if path == '/ai/skills' or re.fullmatch(r'/ai/skills/[a-f0-9]{32}',path):
                return self.skill_page(c,person,path.rsplit('/',1)[-1] if path!='/ai/skills' else '')
            if path == '/ai/channel':
                task=parse_qs(urlsplit(self.path).query).get('task',[''])[0]
                return self.channel_page(c,person,task_id=task)
            if path == '/ai/agents' or re.fullmatch(r'/ai/agents/[a-f0-9]{32}',path):
                fields=parse_qs(urlsplit(self.path).query)
                task_id=fields.get('task',[''])[0]
                mode=fields.get('mode',['work'])[0]
                return self.agent_page(c,person,path.rsplit('/',1)[-1] if path!='/ai/agents' else '',task_id=task_id,mode=mode)
            if re.fullmatch(r'/job/[a-f0-9]{32}/download',path):
                job=c.execute('SELECT * FROM jobs WHERE id=?',(path.split('/')[2],)).fetchone()
                return self.download_job(c,job) if can_read(c,person,job) else self.send(404)
            if path == '/account':
                return self.account_page(c, person)
            if path == '/ai':
                row = c.execute('SELECT model,notes,provider FROM ai_connections WHERE email=?', (person['email'],)).fetchone()
                return self.ai_page(row, person, parse_qs(urlsplit(self.path).query).get('connection',[''])[0])
            if path == '/jobs/projects' and access.is_manager(person):
                return self.redirect('/work/projects')
            if path == '/team' and access.is_owner(person):
                return self.team_page(c, person)
            if path == '/report' and access.is_manager(person):
                return self.redirect('/work/report')
            if path == '/goclaw' and access.is_owner(person):
                try:
                    sections = inventory(ROOT)
                except (OSError, ValueError):
                    return self.send(503, page('Chưa đọc được GoClaw', '', person['role'], '/goclaw'))
                body = '<section><h2>Dashboard quản trị</h2><p><a href="/overview">Mở Dashboard GoClaw</a></p></section>'
                for title, items in sections.items():
                    content = '<p>Chưa đọc được dữ liệu.</p>' if items is None else '<p>Chưa có mục nào.</p>'
                    if items:
                        content = '<ul>' + ''.join('<li>'+esc(name)+'</li>' for name in items if name) + '</ul>'
                    body += '<section><h2>'+esc(title)+'</h2>'+content+'</section>'
                return self.send(200, page('GoClaw của Fada', body, person['role'], '/goclaw'))
            if path in ('/team','/goclaw','/integrations') and not access.is_owner(person):
                return self.send(403, page('Chỉ Owner có quyền truy cập', '', person['role']))
            if path == '/integrations' and access.is_owner(person):
                try:
                    with urlopen('http://127.0.0.1:14621/health', timeout=2) as response:
                        ready = response.status == 200
                except OSError:
                    ready = False
                state = 'Đang hoạt động trên mạng nội bộ' if ready else 'Chưa phản hồi'
                return self.integration_page(c, person, state)
            if path.startswith('/attachment/'):
                file = c.execute('SELECT a.name,a.data,j.assignee,j.project_id FROM attachments a JOIN jobs j ON j.id=a.job_id WHERE a.id=?',
                                 (path.removeprefix('/attachment/'),)).fetchone()
                if can_read(c, person, file):
                    disposition = "attachment; filename*=UTF-8''" + quote(file['name'], safe='')
                    return self.send(200, file['data'], [('Content-Disposition', disposition)], 'application/octet-stream')
            if path.startswith('/job/'):
                job = c.execute('SELECT * FROM jobs WHERE id=?', (path[5:],)).fetchone()
                if can_read(c, person, job):
                    files = c.execute('SELECT id,name,substr(data,1,16) AS prefix FROM attachments WHERE job_id=? ORDER BY rowid', (job['id'],)).fetchall()
                    receipt = c.execute('SELECT permalink,status FROM facebook_receipts WHERE job_id=? AND revision=?',
                                        (job['id'],job['revision'])).fetchone()
                    template = c.execute('SELECT template FROM job_workflows WHERE job_id=?', (job['id'],)).fetchone()
                    workflow = WORKFLOWS[template['template'] if template else 'general']
                    done = {r['step'] for r in c.execute('SELECT step FROM job_checklist WHERE job_id=?', (job['id'],))}
                    return self.job_page(c, job, person, files, receipt, workflow, done)
            self.send(404, page('Không tìm thấy', ''))

    def dashboard(self, c, person):
        projects = c.execute('SELECT * FROM projects ORDER BY name').fetchall()
        managed = [p for p in projects if manages(c,person,p['id'])]
        managing = access.is_owner(person) or bool(managed)
        names = display_names(c)
        project_names = {p['id']:p['name'] for p in projects}
        params = parse_qs(urlsplit(self.path).query)
        project, owner, scope = (params.get(key,[''])[0] for key in ('project','assignee','scope'))
        all_jobs = [j for j in c.execute('SELECT * FROM jobs ORDER BY due,id') if can_read(c,person,j)]
        jobs = [j for j in all_jobs if (not project or str(j['project_id'])==project) and (not owner or j['assignee']==owner)]
        now = datetime.now(VN)
        states = {j['id']:due_state(j,now) for j in jobs}
        groups = (('review','Chờ duyệt',lambda j:j['status']=='Chờ duyệt'),
                  ('overdue','Quá hạn',lambda j:states[j['id']]=='overdue'),
                  ('today','Đến hạn trong 24 giờ',lambda j:states[j['id']]=='today'))
        title='Công việc' if managing else 'Việc của tôi'
        action='<a class="button" href="#assign-task">Giao việc</a>' if managed else ''
        if scope not in {name for name,_,_ in groups}:
            scope=''
        kept={key:value for key,value in (('project',project),('assignee',owner)) if value}
        body=heading(title,action)
        body+='<div class="metrics" aria-label="Tình trạng công việc">'+''.join(
            f'<a class="metric" href="/jobs/board?{esc(urlencode(kept | {"scope":name}))}"'
            + (' aria-current="page"' if scope==name else '')
            + f'><span>{esc(label)}</span><strong>{sum(matches(j) for j in jobs)}</strong></a>'
            for name,label,matches in groups)+'</div>'
        if managing:
            project_ids={j['project_id'] for j in all_jobs}|{p['id'] for p in managed}
            project_options=''.join(f'<option value="{key}"{" selected" if project==str(key) else ""}>{esc(project_names.get(key,"Dự án"))}</option>'
                                    for key in sorted(project_ids,key=lambda k:project_names.get(k,'')))
            owners=sorted({j['assignee'] for j in all_jobs})
            owner_options=''.join(f'<option value="{esc(email)}"{" selected" if owner==email else ""}>{esc(person_label(email,names))}</option>'
                                  for email in owners)
            body+=f'''<section class="panel"><form action="/jobs/board" class="filter-grid">
<label>Dự án<select name="project"><option value="">Tất cả dự án</option>{project_options}</select></label>
<label>Người phụ trách<select name="assignee"><option value="">Tất cả thành viên</option>{owner_options}</select></label>
<div class="actions"><button class="secondary">Lọc công việc</button><a href="/jobs/board">Xóa bộ lọc</a></div></form></section>'''
        if scope:
            _,label,matches=next(item for item in groups if item[0]==scope)
            jobs=[j for j in jobs if matches(j)]
            body+=f'<p class="split"><strong>{esc(label)}</strong><a href="/jobs/board?{esc(urlencode(kept))}">Xem tất cả trạng thái</a></p>'
        if jobs:
            order=('Chờ duyệt','Bị chặn','Đang làm','Đã giao','Cần sửa','Đã duyệt','Hoàn thành') if managing else STATUSES
            body+='<div class="task-groups">'
            for status in order:
                tasks=[job for job in jobs if job['status']==status]
                if not tasks:
                    continue
                cards=[]
                for job in tasks:
                    timing=states[job['id']]
                    due=esc(date_label(job['due']))
                    if timing=='overdue':
                        due='Quá hạn · '+due
                    owner_line = f'<span class="task-owner">{esc(person_label(job["assignee"],names))}</span>' if managing else ''
                    cards.append(f'''<li><a class="task-card" href="/job/{job["id"]}">
<span class="task-name">{esc(job["title"])}</span>
<span class="task-meta"><span class="due {timing}">{due}</span><span>{esc(project_names.get(job["project_id"],"Dự án"))}</span></span>{owner_line}</a></li>''')
                body+=f'<section class="panel task-group"><div class="title-row"><h2>{esc(status)}</h2><span class="row-count">{len(tasks)}</span></div><ul class="task-list">{"".join(cards)}</ul></section>'
            body+='</div>'
        else:
            message='Không có công việc khớp với bộ lọc.' if scope or project or owner else 'Chưa có công việc được giao.'
            body+=f'<section class="panel"><p class="empty">{message}</p></section>'
        if managed:
            options=self.assignee_options(c)
            choices=''.join(f'<option value="{p["id"]}">{esc(p["name"])}</option>' for p in managed)
            body+=f'''<section class="panel" id="assign-task" style="margin-top:1rem"><h2>Giao việc</h2><form class="form-grid" method="post" action="/jobs">
<label class="wide">Tên công việc<input name="title" maxlength="160" required></label>
<label class="wide">Brief và yêu cầu bàn giao<textarea name="brief" required></textarea></label>
<label>Dự án<select name="project">{choices}</select></label><label>Người phụ trách<select name="assignee" required><option value="">Chọn thành viên</option>{options}</select></label>
<label>Hạn nộp, giờ Việt Nam<input type="datetime-local" name="due" required></label>
<label>Ưu tiên<select name="priority"><option>Bình thường</option><option>Cao</option></select></label>
<label class="wide"><input type="checkbox" name="requires_publish" value="yes"> Cần đăng Facebook sau khi duyệt</label>
<div class="wide"><button>Giao việc</button></div></form></section>'''
        self.send(200,page(title,body,person['role'],'/jobs/board',include_heading=False))

    def ai_page(self, row, person, result):
        model = esc(row['model']) if row else 'gpt-4.1-mini'
        notes = esc(row['notes']) if row else ''
        connection = row['provider'] if row else ''
        state = {'openai':'Đã kết nối OpenAI API', 'openrouter':'Đã đăng nhập OpenRouter'}.get(connection,'Chưa kết nối')
        feedback = {'ok':'Đã xác nhận kết nối.', 'failed':'Phiên kết nối đã hết hạn hoặc OpenRouter từ chối. Hãy thử kết nối lại.'}.get(result,'')
        mode = '<input type="hidden" name="action" value="settings">' if connection == 'openrouter' else '<input type="hidden" name="action" value="save"><label>Khóa OpenAI API<input type="password" name="key" autocomplete="off" maxlength="512"></label>'

        self.send(200, page('Kết nối tài khoản AI', f'''<a href="/">Về công việc</a><section><p>{state}</p><p role="status">{feedback}</p>
<form method="post" action="/ai"><button name="action" value="openrouter">Đăng nhập bằng OpenRouter</button></form>
<p>Lượt chạy sử dụng hạn mức của tài khoản bạn kết nối. Nếu đã liên kết OpenRouter, ngắt kết nối trong Fada và thu hồi khóa trong OpenRouter khi cần.</p>
<form method="post" action="/ai">{mode}
<label>Mô hình<input name="model" value="{model}" required></label><label>Ghi chú cá nhân<textarea name="notes" maxlength="6000">{notes}</textarea></label>
<button>Lưu cấu hình</button></form>
<form method="post" action="/ai"><button name="action" value="disconnect">Ngắt kết nối</button></form></section>''', person['role'], '/ai/agents'))

    def report_page(self, c, person):
        people=display_names(c)
        jobs=c.execute('SELECT * FROM jobs ORDER BY due,id').fetchall()
        posts={r['job_id']:r for r in c.execute("""SELECT f.* FROM facebook_receipts f JOIN jobs j
            ON j.id=f.job_id AND j.revision=f.revision WHERE f.status='published' AND f.permalink IS NOT NULL""")}
        users=c.execute("SELECT email FROM people WHERE role='member' ORDER BY email").fetchall()
        rows=[]
        for member in users:
            email=member['email']
            assigned=[job for job in jobs if job['assignee']==email]
            review=sum(j['status']=='Chờ duyệt' for j in assigned)
            approved=sum(j['status']=='Đã duyệt' for j in assigned)
            done=sum(j['status']=='Hoàn thành' for j in assigned)
            late=sum(due_state(j)=='overdue' for j in assigned)
            posted=sum(j['id'] in posts for j in assigned)
            rows.append(f'<article><h3>{esc(person_label(email,people))}</h3><p>{len(assigned)} việc · {review} chờ duyệt · {approved} đã duyệt · {done} hoàn thành · {posted} đã đăng · {late} quá hạn</p><a href="/jobs/board?{esc(urlencode({"assignee":email}))}">Xem công việc</a></article>')
        links=''.join(f'<li><a href="/job/{j["id"]}">{esc(j["title"])}</a> · {esc(person_label(j["assignee"],people))} · <a href="{esc(posts[j["id"]]["permalink"])}">Link Facebook</a></li>' for j in jobs if j['id'] in posts)
        body='<section><h2>Tiến độ từng nhân viên</h2>'+''.join(rows)+'</section><section><h2>Bài đã đăng</h2>'+('<ul>'+links+'</ul>' if links else '<p>Chưa có bài đã xác nhận.</p>')+'</section>'
        self.send(200,page('Báo cáo tiến độ',body,person['role'],'/report'))

    def integration_page(self, c, person, state):
        fb = load_settings(ROOT, 'facebook') if settings_path(ROOT, 'facebook').is_file() else {}
        native = c.execute('SELECT channel,chat FROM native_reminder_target WHERE id=1').fetchone()
        reminders = dict(c.execute('SELECT state,count(*) FROM native_reminder_events GROUP BY state'))
        reminder_line = 'Đã xác nhận: ' + str(reminders.get('confirmed',0)) + ' · Chưa xác nhận: ' + str(reminders.get('unconfirmed',0))
        body = f'''<section><h2>GoClaw</h2><p>{state}</p><a href="/ai">Kết nối AI cá nhân</a></section>
<section><h2>Nhắc hẹn Telegram qua GoClaw</h2>
<p>Kết nối bot trong Channels của GoClaw và gắn với agent Quản lý Fada (fada-manager). Sau khi thêm bot vào nhóm, nhập tên channel và ID nhóm ở đây. Fada gửi theo mẫu cố định qua channel này.</p>
<p>{esc(reminder_line)}</p><form method="post" action="/integrations"><input type="hidden" name="service" value="native_reminders">
<label>Tên channel Telegram trong GoClaw<input name="channel" value="{esc(native['channel'] if native else '')}" required></label>
<label>ID nhóm Telegram<input name="chat" value="{esc(native['chat'] if native else '')}" required></label>
<button>Lưu nơi nhận nhắc hẹn</button></form>
<form method="post" action="/integrations"><button name="service" value="native_reminders_off">Tạm dừng nhắc hẹn</button></form></section>
<section><h2>Facebook Page</h2><p>{esc(fb.get('label','Chưa kết nối'))}</p>
<form method="post" action="/integrations"><input type="hidden" name="service" value="facebook">
<label>Page access token<input type="password" name="token" autocomplete="off" required></label>
<label>Page ID<input name="page" value="{esc(fb.get('page_id',''))}" required></label>
<label>Phiên bản Graph API<input name="version" value="{esc(fb.get('version','v27.0'))}" required></label>
<button>Kiểm tra và lưu Trang</button></form></section>'''
        self.send(200, page('Tích hợp', '<p><a href="/goclaw">Quản trị GoClaw</a></p>'+body, person['role'], '/integrations'))

    def assignee_options(self, c, selected=''):
        return ''.join(f'<option{" selected" if r["email"] == selected else ""}>{esc(r["email"])}</option>'
                       for r in c.execute("SELECT email FROM people WHERE role='member' AND email NOT IN (SELECT email FROM locked_people) ORDER BY email"))

    def projects_page(self, c, person):
        body = '<section><h2>Tạo dự án</h2><form method="post" action="/jobs/projects"><label>Tên dự án<input name="name" maxlength="100" required></label><button name="action" value="create">Tạo dự án</button></form></section>'
        for project in c.execute('SELECT * FROM projects ORDER BY name'):
            users = {r['email'] for r in c.execute('SELECT email FROM project_managers WHERE project_id=?', (project['id'],))}
            body += f'''<section><h2>{esc(project["name"])}</h2><p>Quản lý dự án: {esc(", ".join(sorted(users)) or "Chưa có")}</p>
<form method="post" action="/jobs/projects"><input type="hidden" name="project" value="{project["id"]}">
<label>Thành viên<select name="member">{self.assignee_options(c)}</select></label>
<button name="action" value="grant">Cấp quyền quản lý</button> <button name="action" value="revoke">Thu hồi quyền</button></form>
<form method="post" action="/jobs/projects"><input type="hidden" name="project" value="{project["id"]}">
<label>Telegram Topic ID trong nhóm đã kết nối<input name="topic" inputmode="numeric" value="{esc(project["topic"] or "")}"></label>
<button name="action" value="topic">Lưu topic</button></form>
<form method="post" action="/jobs/projects"><input type="hidden" name="project" value="{project["id"]}">
<label>ID đội GoClaw hiện có<input name="team" value="{esc(project["native_team_id"] or "")}"></label>
<button name="action" value="native_team">Liên kết Task Board</button></form></section>'''
        self.send(200, page('Dự án', body, person['role']))

    def save_project(self, c, field):
        c.execute('BEGIN IMMEDIATE')
        person=self.person(c)
        if not access.is_manager(person):
            return self.send(403)
        action = field('action')
        if action == 'create' and 0 < len(field('name')) <= 100:
            if not access.is_owner(person):
                return self.send(403)
            if not c.execute('INSERT INTO projects(name) VALUES (?) ON CONFLICT(name) DO NOTHING', (field('name'),)).rowcount:
                return self.send(409, page('Tên dự án đã tồn tại','<a href="/jobs/projects">Về dự án</a>'))
        else:
            project = field('project')
            if not c.execute('SELECT 1 FROM projects WHERE id=?', (project,)).fetchone():
                return self.send(404)
            if not manages(c,person,project):
                return self.send(403)
            member = field('member')
            if action in ('share_agent','share_skill','revoke_agent','revoke_skill'):
                verb,kind=action.split('_',1)
                if goclaw_work.enabled() and verb=='share':
                    item=field('resource')
                    try:
                        items=goclaw_work.catalogue(c,ROOT,person,self.person,kind+'s')['items']
                    except (OSError,ValueError,GatewayError,TenantProvisionError):
                        return self.send(503,page('GoClaw chưa phản hồi',''))
                    if not any(row['id']==item and row.get('owned') for row in items):
                        return self.send(403,page('Không thể chia sẻ tài nguyên này',''))
                    c.execute('INSERT INTO project_ai_grants VALUES (?,?,?,?) ON CONFLICT(project_id,kind,item_id) DO NOTHING',
                              (project,kind,item,person['email']))
                    c.commit()
                    return self.redirect('/jobs/projects')
                if not pipeline.project_grant(c,person,project,kind,field('resource'),revoke=verb=='revoke'):
                    return self.send(403,page('Không thể thay đổi tài nguyên chia sẻ',''))
                return self.redirect('/jobs/projects')
            if not access.is_owner(person):
                return self.send(403)
            if action == 'grant' and c.execute("""SELECT 1 FROM people WHERE email=? AND role IN ('member','lead')
                                                   AND email NOT IN (SELECT email FROM locked_people)""",(member,)).fetchone():
                audit_change=c.execute('INSERT INTO project_managers VALUES (?,?) ON CONFLICT(project_id,email) DO NOTHING',
                                       (project, member)).rowcount
                if audit_change:
                    access.audit(c,person['email'],member,'project_grant','',str(project))
            elif action == 'revoke':
                if c.execute('DELETE FROM project_managers WHERE project_id=? AND email=?', (project, member)).rowcount:
                    access.audit(c,person['email'],member,'project_revoke',str(project),'')
            elif action == 'native_team':
                chosen = field('team')
                if chosen:
                    if not re.fullmatch(r'[0-9a-f-]{36}',chosen):
                        return self.send(400, page('ID đội không hợp lệ','<a href="/jobs/projects">Về dự án</a>'))
                    try:
                        with master(ROOT,int(os.environ.get('FADA_GOCLAW_PORT','14621'))) as goclaw:
                            known = {row['id'] for row in (goclaw.call('teams.list',{}).get('teams') or [])}
                        if chosen not in known:
                            return self.send(404, page('Không tìm thấy đội','<a href="/jobs/projects">Về dự án</a>'))
                    except (OSError,GatewayError,KeyError,ValueError):
                        return self.send(503, page('GoClaw chưa phản hồi','<a href="/jobs/projects">Về dự án</a>'))
                c.execute('UPDATE projects SET native_team_id=? WHERE id=?',(chosen or None,project))
            elif action == 'topic' and (not field('topic') or re.fullmatch(r'[1-9][0-9]{0,9}',field('topic'))):
                c.execute('UPDATE projects SET topic=? WHERE id=?', (field('topic') or None, project))
            else:
                return self.send(400)
        c.commit()
        self.redirect('/jobs/projects')

    def active_member(self, c, email):
        return c.execute("SELECT 1 FROM people WHERE role='member' AND email=? AND email NOT IN (SELECT email FROM locked_people)", (email,)).fetchone()

    def team_page(self, c, person):
        members = c.execute('SELECT email,role,email IN (SELECT email FROM locked_people) AS locked FROM people ORDER BY role,email').fetchall()
        entries = ''
        for m in members:
            label = {'owner':'Owner','lead':'Lead','member':'Thành viên'}[m['role']]
            entries += f'<li>{esc(m["email"])} · {label}' + (' · Đã khóa' if m['locked'] else '')
            if m['email'] != person['email'] and m['role'] != 'owner':
                action, button = ('unlock','Mở khóa') if m['locked'] else ('lock','Khóa tài khoản')
                role_action, role_button = ('demote','Chuyển thành thành viên') if m['role']=='lead' else ('promote','Cấp quyền Lead')
                entries += f'''<form method="post" action="/team"><input type="hidden" name="email" value="{esc(m["email"])}">
<button name="action" value="{action}">{button}</button> <button name="action" value="{role_action}">{role_button}</button></form>'''
            entries += '</li>'
        body = f'<a href="/">Về công việc</a><section><h2>Thành viên</h2><ul>{entries}</ul></section>'
        body += '''<section><h2>Cấp lời mời</h2><form method="post" action="/team">
<label>Email<input name="email" type="email" maxlength="254" required></label>
<label>Vai trò<select name="role"><option value="member">Thành viên</option><option value="lead">Lead</option></select></label>
<button name="action" value="invite_email">Gửi email mời</button>
<button name="action" value="invite_link">Chỉ tạo link</button></form></section>'''
        self.send(200, page('Thành viên Fada', body, person['role'], '/team'))

    def job_page(self, c, job, person, files, receipt, workflow, done):
        job_id=job['id']
        url='/job/'+job_id
        managed=manages(c,person,job['project_id'])
        assigned=job['assignee']==person['email']
        editable=job['status'] in ACTIVE
        names=display_names(c)
        owner=esc(person_label(job['assignee'],names))
        project=c.execute('SELECT name,native_team_id FROM projects WHERE id=?',(job['project_id'],)).fetchone()
        group=esc(project['name'] if project else 'Dự án')
        timing=due_state(job)
        due=('Quá hạn · ' if timing=='overdue' else '')+esc(date_label(job['due']))
        history=c.execute('SELECT event,actor,note,created FROM job_history WHERE job_id=? ORDER BY id DESC',(job_id,)).fetchall()
        reviews=[r for r in history if r['event'] in ('Nhận xét','Cần sửa','Đã duyệt') and r['note']]
        title=f'''<a class="breadcrumb" href="/jobs/board">← Công việc</a>
<header class="task-top task-heading"><div class="split">{badge(job["status"])}<span class="muted">{group}</span></div>
<h1>{esc(job["title"])}</h1><div class="task-meta"><span>Phụ trách · {owner}</span><span class="due {timing}">Hạn · {due}</span></div></header>'''
        labels=['Nhận việc','Thực hiện','Chờ duyệt','Đã duyệt']+(['Đăng bài'] if job['requires_publish'] else [])+['Hoàn thành']
        current={'Đã giao':0,'Đang làm':1,'Bị chặn':1,'Cần sửa':1,'Chờ duyệt':2,'Đã duyệt':4 if job['requires_publish'] else 3,
                 'Hoàn thành':len(labels)-1}.get(job['status'],0)
        title+='<ol class="task-flow" aria-label="Quy trình công việc">'+''.join(
            f'<li{" aria-current=step" if index==current else ""}>{label}</li>' for index,label in enumerate(labels))+'</ol>'
        if assigned and editable and reviews and job['status']=='Cần sửa':
            title+=f'<p class="notice"><strong>Yêu cầu sửa</strong> · {esc(reviews[0]["note"])}</p>'

        brief=f'''<section class="panel"><div class="panel-title"><h2>Yêu cầu công việc</h2>
<a class="button secondary" href="{url}/download">Tải brief và tài liệu</a></div>
<pre>{esc(job["brief"])}</pre>'''
        if files:
            brief+='<ul>'+''.join(f'<li><a href="/attachment/{item["id"]}">{esc(item["name"])}</a></li>' for item in files)+'</ul>'
        if managed:
            brief+=f'''<form data-upload="{url}/attachments"><label>Thêm tài liệu<input type="file" required></label>
<div class="actions"><button class="secondary">Tải tệp lên</button><span role="status"></span></div></form>'''
        brief+='</section>'

        result='<section class="panel"><h2>Kết quả và nhận xét</h2>'
        if job['revision']:
            result+=f'<p class="muted">Lần nộp {job["revision"]}</p>'+result_markup(job['draft'])
        elif not assigned or not editable:
            result+=result_markup('')
        if reviews:
            result+='<h3>Nhận xét của quản lý</h3><ul class="activity">'+''.join(
                f'<li><strong>{esc(person_label(r["actor"],names))}</strong> · {esc(r["event"])}'
                f'<time>{datetime.fromtimestamp(r["created"],VN):%d/%m/%Y · %H:%M}</time><div class="prose">{esc(r["note"])}</div></li>'
                for r in reviews)+'</ul>'
        if assigned and editable:
            prepared=pipeline.editable_draft(c,job,person['email'])
            result+=f'''<form method="post" action="{url}">
<input type="hidden" name="revision" value="{job['revision']}">
<input type="hidden" name="assignment_version" value="{job['assignment_version']}">
<label>Kết quả hoặc link bàn giao<textarea name="draft" required>{esc(prepared)}</textarea></label>
<button>Nộp kết quả</button></form>'''
        if managed and job['revision']:
            if job['status']=='Chờ duyệt':
                check=pipeline.latest(c,job,'review',person['email'])
                result+=f'<p><a class="button secondary" href="/ai/agents?task={job_id}&amp;mode=review">Kiểm tra bằng agent của tôi</a></p>'
                if check:
                    result+=f'<details><summary>Gợi ý riêng từ agent kiểm tra</summary>{result_markup(check["output"])}</details>'
            result+=f'''<form method="post" action="{url}"><input type="hidden" name="revision" value="{job["revision"]}">
<label>Nhận xét kết quả<textarea name="note" maxlength="800"></textarea></label>'''
            if job['status']=='Chờ duyệt' or (job['status']=='Đã duyệt' and not job['requires_publish'] and not receipt):
                channel=pipeline.personal_channel(c,ROOT,job['assignee']) or {}
                assets=['<option value="">Chỉ văn bản</option>']
                for item in files:
                    try:
                        media_kind(item['prefix'])
                    except ValueError:
                        continue
                    assets.append(f'<option value="{item["id"]}">{esc(item["name"])}</option>')
                opened=' open' if job['requires_publish'] else ''
                toggle='' if job['requires_publish'] or job['status']=='Đã duyệt' else '<label><input type="checkbox" name="requires_publish" value="yes"> Giao nhân viên đăng Facebook</label>'
                result+=f'''<details{opened}><summary>Thiết lập đăng Facebook sau khi duyệt</summary>{toggle}
<label>Page ID được phép đăng<input name="approved_page" value="{esc(channel.get("page_id",""))}" inputmode="numeric"></label>
<label>Tệp đăng kèm được duyệt<select name="approved_asset">{"".join(assets)}</select></label></details>'''
            result+='<div class="actions"><button class="secondary" name="decision" value="comment">Lưu nhận xét</button>'
            if job['status']=='Chờ duyệt':
                result+='<button name="decision" value="approve">Duyệt kết quả</button><button class="secondary" name="decision" value="changes">Yêu cầu sửa</button>'
            elif job['status']=='Đã duyệt' and not job['requires_publish']:
                if not receipt:
                    result+='<button class="secondary" name="decision" value="allow_publish">Giao đăng bản đã duyệt</button>'
                result+='<button name="decision" value="complete">Hoàn thành</button>'
            result+='</div></form>'
        approved=pipeline.approval(c,job) if job['status']=='Đã duyệt' else None
        if assigned and approved:
            channel=pipeline.personal_channel(c,ROOT,person['email'])
            prepared=pipeline.latest(c,job,'publish',person['email'])
            result+=f'''<h3>Đăng bản đã duyệt</h3><p>Facebook Page · {esc(approved["page_id"])}</p>
<div class="actions"><a class="button secondary" href="/ai/channel?task={job_id}">Kết nối Facebook Page</a>
<a class="button secondary" href="/ai/agents?task={job_id}&amp;mode=publish">Chuẩn bị đăng bằng agent</a></div>'''
            if prepared:
                result+=f'<details><summary>Kết quả kiểm tra trước khi đăng</summary>{result_markup(prepared["output"])}</details>'
            if receipt and receipt['status']!='published':
                result+='<p class="notice">Đang chờ Facebook xác nhận. Nếu lượt gửi trước chưa xác định, hệ thống giữ biên nhận để tránh gửi trùng.</p>'
            if channel and channel['page_id']==approved['page_id'] and prepared:
                result+=f'''<form method="post" action="{url}/publish">
<input type="hidden" name="revision" value="{job["revision"]}"><input type="hidden" name="page_id" value="{esc(approved["page_id"])}">
<button>Xác nhận đăng lên {esc(channel["label"])}</button></form>'''
            else:
                result+='<p class="muted">Kết nối đúng Page đã duyệt và chạy bước chuẩn bị để mở nút đăng.</p>'
        if managed and job['status']=='Đã duyệt' and not job['requires_publish'] and access.is_manager(person) and settings_path(ROOT,'facebook').is_file():
            config=load_settings(ROOT,'facebook')
            assets=['<option value="">Chỉ văn bản</option>']
            for item in files:
                try:
                    media_kind(item['prefix'])
                except ValueError:
                    continue
                assets.append(f'<option value="{item["id"]}">{esc(item["name"])}</option>')
            result+=f'''<form method="post" action="{url}/publish"><input type="hidden" name="revision" value="{job["revision"]}">
<input type="hidden" name="page_id" value="{esc(config["page_id"])}">
<label>Tệp đăng kèm<select name="asset">{"".join(assets)}</select></label>
<button class="secondary">Xác nhận đăng lên {esc(config["label"])}</button></form>'''
        if receipt and receipt['permalink']:
            result+=f'<p><a href="{esc(receipt["permalink"])}">Mở bài Facebook đã đăng</a></p>'
        result+='</section>'

        side=''
        if assigned and editable:
            side=f'''<section class="panel"><h2>Thực hiện</h2><div class="actions">
<a class="button secondary" href="/ai/agents?task={job_id}">Mở agent cá nhân</a></div>
<form method="post" action="{url}"><label>Lý do bị chặn<input name="note" maxlength="800"></label><div class="actions">'''
            if job['status']!='Đang làm':
                side+='<button class="secondary" name="decision" value="start">Nhận việc</button>'
            side+='<button class="secondary" name="decision" value="block">Báo bị chặn</button></div></form></section>'
        if managed and editable:
            side+=f'''<section class="panel"><h2>Phân công</h2><form method="post" action="{url}">
<label>Người phụ trách<select name="assignee">{self.assignee_options(c,job["assignee"])}</select></label>
<label>Hạn nộp, giờ Việt Nam<input type="datetime-local" name="due" value="{esc(job["due"])}" required></label>
<button class="secondary" name="decision" value="schedule">Lưu phân công</button></form></section>'''
        _,steps=workflow
        if assigned or managed:
            checklist=''.join(f'<label><input type="checkbox" name="step_{i}" value="yes"'
                              f'{" checked" if i in done else ""}{" disabled" if not editable else ""}> {esc(step)}</label>'
                              for i,step in enumerate(steps))
            side+=f'<details class="panel"><summary>Checklist · {len(done)}/{len(steps)}</summary><form method="post" action="{url}/checklist">{checklist}'
            side+=('<button class="secondary">Lưu checklist</button>' if editable else '')+'</form></details>'
        if managed and access.is_owner(person) and job['native_task_code'] and project and project['native_team_id']:
            side+=f'<section class="panel"><h2>Liên kết GoClaw</h2><a href="/teams/{esc(project["native_team_id"])}">{esc(job["native_task_code"])}</a></section>'
        if history:
            side+='<details class="panel"><summary>Lịch sử công việc</summary><ul class="activity">'+''.join(
                f'<li><strong>{esc(r["event"])}</strong> · {esc(person_label(r["actor"],names))}'
                f'<time>{datetime.fromtimestamp(r["created"],VN):%d/%m/%Y · %H:%M}</time></li>' for r in history)+'</ul></details>'
        content=(result+brief) if managed and job['revision'] else (brief+result)
        body=title+f'<div class="details-layout"><div>{content}</div><div>{side}</div></div><script src="/brand/workspace.js" defer></script>'
        self.send(200,page(job['title'],body,person['role'],'/jobs/board',include_heading=False))

    def gateway_http(self):
        with closing(db()) as c:
            person=self.person(c)
        return gateway_access.http(self,person,ROOT,ORIGIN,db)

    def do_PUT(self):
        return self.gateway_http()

    def do_PATCH(self):
        return self.gateway_http()

    def do_DELETE(self):
        return self.gateway_http()

    def do_POST(self):
        path = urlsplit(self.path).path
        if path.startswith('/v1/'):
            return self.gateway_http()
        if not hmac.compare_digest(self.headers.get('Origin', ''), ORIGIN):
            return self.send(403, page('Không thể gửi biểu mẫu', '<p>Hãy mở lại trang Fada từ email rồi thử lại.</p>'))
        path = urlsplit(self.path).path
        if path.startswith('/job/') and path.endswith('/attachments'):
            return self.upload_attachment(path.split('/')[2])
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 65536:
                return self.send(413)
            form = parse_qs(self.rfile.read(size).decode(), max_num_fields=16)
        except (ValueError, UnicodeError):
            return self.send(400)
        field = lambda k: form.get(k, [''])[0].strip()
        path = urlsplit(self.path).path
        if path == '/join':
            if field('action') == 'password':
                return self.password_login(field('email').lower(),form.get('password',[''])[0],field('next'))
            if field('action') == 'request':
                return self.request_login(field('email').lower(), field('next'))
            key = redeem(field('key'))
            if key:
                return self.redirect(landing(field('next')), headers=[('Set-Cookie', f'{COOKIE}={key}; Path=/; Max-Age=86400; Secure; HttpOnly; SameSite=Strict')])
            return self.send(403, page('Link đã hết hạn hoặc đã dùng', ''))
        if path == '/join/forgot-password':
            return self.request_login(field('email').lower(), '', reset=True)
        if path == '/join/reset-password':
            return self.reset_password(field('key'),form.get('new',[''])[0],form.get('confirm',[''])[0])
        with closing(db()) as c, c:
            person = self.person(c)
            if not person:
                return self.send(403)
            work_run=re.fullmatch(r'/job/([a-f0-9]{32})/run-goclaw',path)
            work_category={'/ai/work/agents':'agents','/ai/work/skills':'skills'}.get(path)
            if work_run or work_category:
                if not goclaw_work.enabled():
                    return self.send(404)
                try:
                    if work_run:
                        goclaw_work.run(c,ROOT,person,self.person,work_run[1],field('mode'),field('agent'),field('skill'),field('request'))
                    else:
                        goclaw_work.catalogue(c,ROOT,person,self.person,work_category,
                            fields={'name':field('name'),'instructions':field('instructions'),'resource':field('resource')})
                except LookupError:
                    return self.send(404)
                except pipeline.StaleRun:
                    c.rollback()
                    return self.send(409,page('Task hoặc quyền truy cập đã thay đổi',''))
                except ModelUnavailable as error:
                    c.rollback()
                    return self.send(409,page(str(error),''))
                except (OSError,ValueError,GatewayError,TenantProvisionError):
                    c.rollback()
                    return self.send(502,page('GoClaw chưa thực hiện được. Kiểm tra Agent, Skill và kết nối model.',''))
                return self.send(204)
            knowledge=re.fullmatch(r'/ai/(memory|vault)(?:/([a-f0-9]{32}))?',path)
            if knowledge:
                kind,item=knowledge.groups()
                c.execute('BEGIN IMMEDIATE')
                person=self.person(c)
                try:
                    saved=company_knowledge.save(c,person,kind,item,field('title'),field('content'),
                                                 field('scope') or 'private',field('project'))
                except LookupError:
                    return self.send(404)
                except PermissionError:
                    return self.send(403)
                except ValueError:
                    return self.send(400,page('Kiểm tra tiêu đề và nội dung',''))
                return self.redirect('/'+kind+'?item='+saved)
            if path=='/ai/chat':
                try:
                    answer=company_chat.send(c,ROOT,person,field('chat'),field('agent'),field('message'),authorize=self.person)
                except PermissionError:
                    return self.send(403)
                except LookupError:
                    return self.send(404)
                except (pipeline.StaleRun,ModelUnavailable) as error:
                    c.rollback()
                    return self.send(409,page(str(error) or 'Phiên hoặc nội dung đã thay đổi',''))
                except (OSError,GatewayError,TenantProvisionError,InvalidToken,KeyError,ValueError):
                    c.rollback()
                    return self.send(502,page('Chưa chạy được model cá nhân',''))
                return self.redirect('/chat/'+answer['id'])
            if path == '/ai/skills' or re.fullmatch(r'/ai/skills/[a-f0-9]{32}',path):
                return self.save_skill(c,person,field,path.rsplit('/',1)[-1] if path!='/ai/skills' else '')
            if path == '/ai/channel':
                return self.update_channel(c,person,field)
            if path == '/ai/agents' or re.fullmatch(r'/ai/agents/[a-f0-9]{32}',path):
                return self.save_agent(c,person,field,path.rsplit('/',1)[-1] if path!='/ai/agents' else '')
            if path == '/account':
                return self.change_account(c, person, field, form)
            if path == '/ai':
                return self.save_ai(c, person, field)
            if path == '/ai/openrouter/callback':
                return self.finish_ai_login(c, person, field)
            if path == '/integrations':
                return self.save_integration(c, person, field)
            if path.startswith('/job/') and path.endswith('/ai'):
                return self.run_ai(c, person, path.split('/')[2], field('profile'), field('engine'), field('skill'))
            if path.startswith('/job/') and path.endswith('/checklist'):
                job_id = path.split('/')[2]
                c.execute('BEGIN IMMEDIATE')
                person=self.person(c)
                if not person:
                    return self.send(403)
                job = c.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
                if not can_read(c, person, job):
                    return self.send(404)
                if job['status'] not in ACTIVE:
                    return self.send(409)
                template = c.execute('SELECT template FROM job_workflows WHERE job_id=?', (job_id,)).fetchone()
                _, steps = WORKFLOWS[template['template'] if template else 'general']
                c.execute('DELETE FROM job_checklist WHERE job_id=?', (job_id,))
                c.executemany('INSERT INTO job_checklist VALUES (?,?)',
                              [(job_id, i) for i in range(len(steps)) if field(f'step_{i}') == 'yes'])
                c.commit()
                return self.redirect('/job/' + job_id)
            if re.fullmatch(r'/job/[a-f0-9]{32}/publish',path):
                job=c.execute('SELECT * FROM jobs WHERE id=?',(path.split('/')[2],)).fetchone()
                if not job or job['status']!='Đã duyệt' or field('revision')!=str(job['revision']):
                    return self.send(403)
                approved=pipeline.approval(c,job)
                try:
                    if job['requires_publish']:
                        if (person['email']!=job['assignee'] or not approved
                                or not pipeline.latest(c,job,'publish',person['email'])):
                            return self.send(403)
                        config=pipeline.personal_channel(c,ROOT,person['email'],with_token=True)
                        asset=approved['asset_id']
                        if not config or config['page_id']!=approved['page_id']:
                            return self.send(409,page('Kênh chưa khớp bản duyệt','<a href="/ai/channel">Kiểm tra Facebook Page</a>',person['role']))
                    else:
                        if not access.is_manager(person) or not manages(c,person,job['project_id']):
                            return self.send(403)
                        config=load_settings(ROOT,'facebook')
                        asset=field('asset')
                    if field('page_id')!=config['page_id']:
                        return self.send(409,page('Trang đích đã đổi','<a href="/job/'+job['id']+'">Kiểm tra công việc</a>',person['role']))
                    attachment=c.execute('SELECT id,data FROM attachments WHERE id=? AND job_id=?',(asset,job['id'])).fetchone() if asset else None
                    if asset and not attachment:
                        return self.send(404)
                    publish(db,job,config,attachment=attachment,actor=person['email'],approval=approved)
                except (OSError,ValueError,KeyError,InvalidToken):
                    return self.send(502,page('Chưa xác nhận xuất bản','<p>Fada giữ biên nhận để tránh đăng trùng.</p><a href="/job/'+job['id']+'">Về công việc</a>',person['role']))
                return self.redirect('/job/'+job['id'])
            if path == '/jobs/projects' and access.is_manager(person):
                return self.save_project(c, field)
            if path == '/team':
                c.execute('BEGIN IMMEDIATE')
                person=self.person(c)
                if not access.is_owner(person):
                    return self.send(403)
                email, role = field('email').lower(), field('role')
                action = field('action')
                if action in ('lock','unlock','promote','demote'):
                    status=access.change_account_access(c,person,email,action)
                    if status!=204:
                        return self.send(status)
                    if action=='lock':
                        ai_lifecycle.disconnect(c,email,actor=person['email'])
                    c.commit()
                    if action=='lock' and not ai_lifecycle.cleanup_company(c,ROOT,email=email):
                        return self.send(409,page('Đã khóa tài khoản. Đang thu hồi khóa AI.',''))
                    return self.redirect('/team')
                if role not in (access.MEMBER,access.LEAD) or not 3 <= len(email) <= 254 or email.count('@') != 1 or any(ch.isspace() for ch in email):
                    return self.send(400, page('Thông tin lời mời không hợp lệ', '<a href="/team">Quay lại</a>'))
                local, domain = email.split('@')
                if not local or '.' not in domain or email == person['email']:
                    return self.send(400, page('Thông tin lời mời không hợp lệ', '<a href="/team">Quay lại</a>'))
                if c.execute('SELECT 1 FROM locked_people WHERE email=?',(email,)).fetchone():
                    return self.send(409, page('Tài khoản đang khóa','<a href="/team">Về thành viên</a>'))
                if c.execute('INSERT INTO people VALUES (?,?) ON CONFLICT(email) DO NOTHING', (email, role)).rowcount:
                    access.audit(c,person['email'],email,'invite_role','',role)
                actual_role = c.execute('SELECT role FROM people WHERE email=?', (email,)).fetchone()['role']
                if actual_role != role:
                    return self.send(409, page('Email đã có vai trò khác', '<a href="/team">Quay lại</a>'))
                c.commit()
                tenant_id=configured_tenant_id()
                if tenant_id:
                    try:
                        enroll(c,TenantDirectory(ROOT,ai_lifecycle.gateway_port()),email,tenant_id)
                    except (OSError,TenantProvisionError,KeyError,ValueError):
                        return self.send(503,page('Chưa cấp quyền vào tenant Fada. Hãy thử lại.',''))
                link = invite(email)
                message='Đã tạo link dùng một lần, có hiệu lực trong 24 giờ.'
                if action=='invite_email':
                    try:
                        send_login(email,link,digest(urlsplit(link).fragment),invitation=True)
                        message='Dịch vụ gửi thư đã tiếp nhận lời mời. Link bên dưới có thể gửi riêng nếu cần.'
                    except (OSError,ValueError):
                        self.log_error('Invitation email delivery unavailable')
                        message='Chưa xác nhận gửi được email. Hãy gửi riêng link bên dưới cho thành viên.'
                if self.headers.get('X-Fada-Client')=='native':
                    return self.send(201,json.dumps({'invite':link,'message':message}),content_type='application/json')
                return self.send(201, page('Link mời đã tạo', f'<p>{esc(message)}</p><p>{esc(email)}</p><pre>{esc(link)}</pre><a href="/team">Về thành viên</a>'))
            if path == '/jobs':
                c.execute('BEGIN IMMEDIATE')
                person=self.person(c)
                if not person:
                    return self.send(403)
                title, brief, assignee, due = [field(k) for k in ('title', 'brief', 'assignee', 'due')]
                project = field('project') or '1'
                priority = field('priority') or 'Bình thường'
                if not c.execute('SELECT 1 FROM projects WHERE id=?',(project,)).fetchone() or not manages(c,person,project):
                    return self.send(403)
                if not title or not brief or len(title)>160 or len(brief)>20000 or not self.active_member(c,assignee) or priority not in ('Bình thường','Cao'):
                    return self.send(400)
                try:
                    due = deadline(due).strftime('%Y-%m-%dT%H:%M')
                except ValueError:
                    return self.send(400, page('Hạn nộp không hợp lệ','<a href="/">Về bảng công việc</a>'))
                template = field('template') or 'general'
                if template not in WORKFLOWS:
                    return self.send(400)
                job_id = secrets.token_hex(16)
                c.execute("INSERT INTO jobs(id,title,brief,assignee,due,status,project_id,priority,requires_publish) VALUES (?,?,?,?,?,'Đã giao',?,?,?)",
                          (job_id,title,brief,assignee,due,project,priority,int(field('requires_publish')=='yes')))
                c.execute('INSERT INTO job_workflows VALUES (?,?)', (job_id, template))
                record(c,job_id,person['email'],'Giao việc',assignee)
                c.commit()
                return self.redirect('/job/' + job_id)
            board_action=path=='/jobs/board-action'
            if board_action or re.fullmatch(r'/job/[a-f0-9]{32}',path):
                c.execute('BEGIN IMMEDIATE')
                person=self.person(c)
                if not person:
                    return self.send(403)
                job = staff_board.visible_task(c,person,field('task')) if board_action else c.execute(
                      'SELECT * FROM jobs WHERE id=?', (path[5:],)).fetchone()
                if not can_read(c, person, job):
                    return self.send(404)
                decision = field('decision')
                if board_action and decision not in ('','start','comment','approve','changes','complete'):
                    return self.send(403)
                assigned, managed = person['email'] == job['assignee'], manages(c,person,job['project_id'])
                active, same_review = job['status'] in ACTIVE, field('revision') == str(job['revision'])
                note = field('note')[:800]
                if decision=='save-draft':
                    if not (assigned and active and same_review and
                            field('assignment_version')==str(job['assignment_version'])):
                        return self.send(409)
                    pipeline.save_draft(c,job,person['email'],field('draft'))
                    c.commit()
                    return self.redirect(path)
                if assigned and active and not decision and field('draft'):
                    if not same_review or field('assignment_version')!=str(job['assignment_version']):
                        return self.send(409,page('Công việc đã thay đổi', '<p>Mở lại công việc trước khi nộp.</p>'))
                    status, note = 'Chờ duyệt', field('draft')
                    c.execute('UPDATE jobs SET draft=?,revision=revision+1 WHERE id=?',(note,job['id']))
                    c.execute('DELETE FROM task_drafts WHERE job_id=? AND email=?',(job['id'],person['email']))
                elif managed and same_review and job['revision']>0 and decision=='comment' and note:
                    record(c,job['id'],person['email'],'Nhận xét',note)
                    c.commit()
                    return self.send(204) if board_action else self.redirect(path)
                elif managed and job['status']=='Chờ duyệt' and same_review and decision in ('approve','changes'):
                    if decision=='changes' and not note:
                        return self.send(400,page('Cần có nhận xét','<p>Nhập nội dung cần sửa để nhân viên biết cách cập nhật kết quả.</p><a href="/job/'+job['id']+'">Về công việc</a>',person['role']))
                    if decision=='approve' and (job['requires_publish'] or field('requires_publish')=='yes'):
                        try:
                            pipeline.save_approval(c,job,field('approved_page'),field('approved_asset'),person['email'])
                        except ValueError:
                            return self.send(400,page('Cần duyệt đúng kênh và tệp đăng','<a href="/job/'+job['id']+'">Quay lại kiểm tra bản duyệt</a>',person['role']))
                        c.execute('UPDATE jobs SET requires_publish=1 WHERE id=?',(job['id'],))
                    status = 'Đã duyệt' if decision=='approve' else 'Cần sửa'
                elif managed and same_review and decision=='allow_publish' and job['status']=='Đã duyệt' and not job['requires_publish']:
                    if c.execute('SELECT 1 FROM facebook_receipts WHERE job_id=? AND revision=?',(job['id'],job['revision'])).fetchone():
                        return self.send(409)
                    try:
                        pipeline.save_approval(c,job,field('approved_page'),field('approved_asset'),person['email'])
                    except ValueError:
                        return self.send(400,page('Cần duyệt đúng kênh và tệp đăng','<a href="/job/'+job['id']+'">Về công việc</a>',person['role']))
                    c.execute('UPDATE jobs SET requires_publish=1 WHERE id=?',(job['id'],))
                    record(c,job['id'],person['email'],'Giao đăng bản đã duyệt',field('approved_page'))
                    c.commit()
                    return self.redirect(path)
                elif managed and job['status']=='Đã duyệt' and same_review and decision=='complete':
                    if job['requires_publish']:
                        return self.send(409,page('Đang chờ đăng bài','<a href="/job/'+job['id']+'">Về công việc</a>',person['role']))
                    status = 'Hoàn thành'
                elif active and assigned and decision in ('start','block') and (decision=='start' or note):
                    status = 'Đang làm' if decision=='start' else 'Bị chặn'
                elif active and managed and decision=='schedule' and self.active_member(c,field('assignee')):
                    try:
                        due = deadline(field('due')).strftime('%Y-%m-%dT%H:%M')
                    except ValueError:
                        return self.send(400)
                    if due != job['due'] or field('assignee') != job['assignee']:
                        c.execute('UPDATE jobs SET assignee=?,due=?,schedule_version=schedule_version+1 WHERE id=?',
                                  (field('assignee'),due,job['id']))
                        if field('assignee') != job['assignee']:
                            c.execute("UPDATE jobs SET assignment_version=assignment_version+1,status='Đã giao' WHERE id=?",(job['id'],))
                        record(c,job['id'],person['email'],'Cập nhật lịch hoặc người phụ trách',field('assignee') + ' · ' + due)
                    c.commit()
                    return self.redirect(path)
                else:
                    return self.send(409)
                c.execute('UPDATE jobs SET status=? WHERE id=?',(status,job['id']))
                record(c,job['id'],person['email'],status,note)
                c.commit()
                return self.send(204) if board_action else self.redirect(path)
            self.send(403)

    def download_job(self,c,job):
        output=io.BytesIO()
        with zipfile.ZipFile(output,'w',zipfile.ZIP_STORED) as archive:
            brief=f"{job['title']}\nHạn: {job['due']}\nPhụ trách: {job['assignee']}\n\n{job['brief']}\n"
            archive.writestr('brief.txt',brief)
            for index,item in enumerate(c.execute('SELECT name,data FROM attachments WHERE job_id=? ORDER BY rowid',(job['id'],)),1):
                safe=re.sub(r'[\x00-\x1f<>:"/\\|?*]','_',item['name']).strip(' .') or 'tai-lieu'
                archive.writestr(f'tai-lieu/{index:02}-{safe}',item['data'])
        return self.send(200,output.getvalue(),[('Content-Disposition',f'attachment; filename="Fada-{job["id"][:8]}.zip"')],'application/zip')

    def skill_page(self,c,person,skill_id='',message='',status=200):
        chosen=pipeline.skill(c,person['email'],skill_id) if skill_id else None
        if skill_id and not chosen:
            return self.send(404)
        body=f'<p role="status">{esc(message)}</p>' if message else ''
        if not chosen:
            items=pipeline.skill_options(c,person['email'])
            links=''.join(f'<li><a href="/ai/skills/{row["id"]}">{esc(row["name"])}</a></li>' for row in items)
            body+=f'<section><h2>Skill của tôi</h2><ul>{links}</ul></section>' if links else ''
        path='/ai/skills'+('/'+skill_id if skill_id else '')
        body+=f'''<section><h2>{'Sửa skill' if chosen else 'Tạo skill'}</h2><form method="post" action="{path}">
<label>Tên skill<input name="name" maxlength="80" value="{esc(chosen['name'] if chosen else '')}" required></label>
<label>Các bước thực hiện hoặc tiêu chí kiểm tra<textarea name="instructions" maxlength="8000" required>{esc(chosen['instructions'] if chosen else '')}</textarea></label>
<button name="action" value="{'save' if chosen else 'create'}">{'Lưu skill' if chosen else 'Tạo skill cá nhân'}</button></form></section>'''
        return self.send(status,page('Skill cá nhân',body,person['role'],'/ai/skills'))

    def save_skill(self,c,person,field,skill_id):
        email=person['email']
        if skill_id and not pipeline.skill(c,email,skill_id):
            return self.send(404)
        name,instructions=field('name'),field('instructions')
        if not (0<len(name)<=80 and 0<len(instructions)<=8000):
            return self.skill_page(c,person,skill_id,'Nhập tên và hướng dẫn hợp lệ.',400)
        if skill_id and field('action')=='save':
            c.execute('UPDATE personal_skills SET name=?,instructions=?,updated=unixepoch() WHERE id=? AND email=?',
                      (name,instructions,skill_id,email))
            c.commit()
        elif not skill_id and field('action')=='create':
            try:
                skill_id=pipeline.create_skill(c,email,name,instructions)
            except ValueError as error:
                c.rollback()
                return self.skill_page(c,person,message=str(error),status=409)
        else:
            return self.send(400)
        return self.redirect('/ai/skills/'+skill_id)

    def channel_page(self,c,person,message='',status=200,*,task_id=''):
        task=pipeline.context(c,person,task_id,'publish') if task_id else None
        hidden=f'<input type="hidden" name="task" value="{task["id"]}">' if task else ''
        back=f'<p><a href="/job/{task["id"]}">Về công việc</a></p>' if task else ''
        saved=pipeline.personal_channel(c,ROOT,person['email']) or {}
        state=esc(saved.get('label','Chưa kết nối'))
        body=back+f'''<section><h2>Facebook Page</h2><p>{state}</p><p role="status">{esc(message)}</p>
<form method="post" action="/ai/channel">{hidden}
<label>Page access token<input name="token" type="password" autocomplete="off" required></label>
<label>Page ID<input name="page" value="{esc(saved.get('page_id',''))}" inputmode="numeric" required></label>
<label>Phiên bản Graph API<input name="version" value="{esc(saved.get('version','v27.0'))}" required></label>
<button name="action" value="connect">Kiểm tra và kết nối Trang</button></form>'''
        if saved:
            body+=f'<form method="post" action="/ai/channel">{hidden}<button class="secondary" name="action" value="disconnect">Ngắt kết nối</button></form>'
        body+='</section>'
        return self.send(status,page('Kênh đăng bài của tôi',body,person['role'],'/account'))

    def update_channel(self,c,person,field):
        email=person['email']
        task=pipeline.context(c,person,field('task'),'publish') if field('task') else None
        if field('action')=='disconnect':
            c.execute('DELETE FROM personal_publication_channels WHERE email=?',(email,))
            c.commit()
        elif field('action')=='connect':
            try:
                config=connect_facebook(field('token'),field('page'),field('version'))
                pipeline.save_channel(c,ROOT,email,config)
            except (OSError,ValueError,KeyError,InvalidToken):
                return self.channel_page(c,person,'Chưa kết nối được Trang. Kiểm tra Page ID và quyền của token.',400,task_id=task['id'] if task else '')
        else:
            return self.send(400)
        return self.redirect('/job/'+task['id'] if task else '/ai/channel')

    def agent_page(self,c,person,agent_id='',message='',status=200,*,task_id='',mode='work'):
        owner=person['email']
        task=pipeline.context(c,person,task_id,mode) if task_id else None
        if task_id and not task:
            return self.send(404,page('Công việc không khả dụng','<a href="/jobs/board">Về Công việc</a>',person['role']))
        items=c.execute('SELECT id,name FROM personal_agents WHERE email=? ORDER BY updated DESC,name',(owner,)).fetchall()
        query='?'+urlencode({'task':task['id'],'mode':mode}) if task else ''
        hidden=f'<input type="hidden" name="task" value="{task["id"]}"><input type="hidden" name="mode" value="{mode}">' if task else ''
        body='<div class="actions"><a class="button secondary" href="/ai">Kết nối tài khoản AI</a><a class="button secondary" href="/ai/skills">Skill cá nhân</a>'
        if task:
            body+=f'<a class="button secondary" href="/job/{task["id"]}">Về công việc: {esc(task["title"])}</a>'
        body+='</div>'
        if task:
            body+=f'<p class="notice">{esc(pipeline.MODES[mode])} · {esc(task["title"])}</p>'
        if message:
            body+=f'<p role="status">{esc(message)}</p>'
        if agent_id:
            agent=personal_agents.find(c,owner,agent_id)
            if not agent:
                return self.send(404,page('Không tìm thấy agent','<a href="/ai/agents">Về Agent cá nhân</a>',person['role']))
            selected=pipeline.latest(c,task,mode,owner,agent_id) if task else None
            skill_options=''.join(f'<option value="{row["id"]}"'+(' selected' if selected and selected['skill_id']==row['id'] else '')+f'>{esc(row["name"])}</option>'
                                  for row in pipeline.skill_options(c,owner))
            body+=f'''<p><a href="/ai/agents{esc(query)}">Tất cả agent</a></p><section><h2>{esc(agent["name"])}</h2>
<form action="/ai/agents/{agent_id}" method="post">{hidden}<label>Tên<input name="name" maxlength="80" value="{esc(agent["name"])}" required></label>
<label>Hướng dẫn<textarea name="instructions" maxlength="6000" required>{esc(agent["instructions"])}</textarea></label>
<button name="action" value="save">Lưu agent</button></form></section>
<section><h2>Chạy agent</h2><form action="/ai/agents/{agent_id}" method="post">{hidden}
<label>Skill của tôi<select name="skill"><option value="">Không dùng skill</option>{skill_options}</select></label>
<label>Yêu cầu cho agent<textarea name="request" maxlength="24000" {'required' if not task else ''}></textarea></label>'''
            if task and mode=='work':
                body+=f'<button type="button" class="secondary" data-insert-brief="{esc(task["brief"])}">Điền brief vào yêu cầu</button> '
            if task and mode=='review':
                body+='<p class="muted">Agent nhận brief và đúng bản đang chờ duyệt. Bạn quyết định nhận xét hoặc duyệt trong công việc.</p>'
            if task and mode=='publish':
                body+='<p class="muted">Agent kiểm tra bản đã duyệt và nơi đăng. Bạn xác nhận đăng trên trang công việc.</p>'
            body+='<button name="action" value="run">Chạy bằng AI của tôi</button></form></section>'
            output=(selected['output'] if selected else '') if task else agent['last_output']
            if output:
                body+=f'<section><div class="panel-title"><h2>Kết quả gần nhất</h2><button type="button" class="secondary" data-copy-output>Sao chép kết quả</button></div><pre id="agent-output">{esc(output)}</pre>'
                if task and mode=='work':
                    body+=f'<form method="post" action="/ai/agents/{agent_id}">{hidden}<button name="action" value="prepare">Đưa vào bản nháp công việc</button></form>'
                elif task:
                    body+=f'<p><a class="button secondary" href="/job/{task["id"]}">Về công việc</a></p>'
                body+='</section>'
        else:
            body+='<section><h2>Agent của tôi</h2><ul>'+''.join(
                f'<li><a href="/ai/agents/{row["id"]}{esc(query)}">{esc(row["name"])}</a></li>' for row in items)+'</ul></section>'
            body+=f'''<section><h2>Tạo agent</h2><form action="/ai/agents" method="post">{hidden}
<label>Tên agent<input name="name" required maxlength="80"></label>
<label>Agent cần làm gì?<textarea name="instructions" maxlength="6000" required></textarea></label>
<button name="action" value="create">Tạo agent cá nhân</button></form></section>'''
        return self.send(status,page('Agent cá nhân',body+'<script src="/brand/workspace.js" defer></script>',person['role'],'/ai/agents'))

    def save_agent(self,c,person,field,agent_id):
        owner,action=person['email'],field('action')
        task_id,mode=field('task'),field('mode') or 'work'
        task=pipeline.context(c,person,task_id,mode) if task_id else None
        if task_id and not task:
            return self.send(404)
        query='?'+urlencode({'task':task_id,'mode':mode}) if task else ''
        return_url='/ai/agents/'+agent_id+query
        def failure(message,status):
            if self.headers.get('X-Fada-Client')=='native':
                return self.send(status,page(message,''))
            return self.agent_page(c,person,agent_id,message,status,task_id=task_id,mode=mode)
        try:
            if action in ('create','save'):
                name,instructions=field('name'),field('instructions')
                if not (0<len(name)<=80 and 0<len(instructions)<=6000):
                    return failure('Nhập tên và hướng dẫn hợp lệ.',400)
                if not agent_id and action=='create':
                    created=personal_agents.create(c,owner,name,instructions)
                    return self.redirect('/ai/agents/'+created+query)
                if action!='save' or not personal_agents.find(c,owner,agent_id):
                    return self.send(404)
                c.execute('UPDATE personal_agents SET name=?,instructions=?,updated=unixepoch() WHERE email=? AND id=?',
                          (name,instructions,owner,agent_id))
                c.commit()
                return self.redirect(return_url)
            agent=pipeline.available_resource(c,owner,'agent',agent_id,task)
            if not agent:
                return self.send(404)
            if action=='prepare' and task and mode=='work':
                c.execute('BEGIN IMMEDIATE')
                current=pipeline.context(c,person,task_id,mode)
                granted=current and pipeline.available_resource(c,owner,'agent',agent_id,current)
                selected=pipeline.latest(c,current,mode,owner,agent_id) if granted else None
                if not selected:
                    return self.send(409)
                pipeline.save_draft(c,current,owner,selected['output'])
                c.commit()
                return self.redirect('/job/'+task_id)
            request=field('request')
            if action=='run' and len(request)<=24000 and (task or request):
                skill_id=field('skill')
                selected_skill=pipeline.available_resource(c,owner,'skill',skill_id,task) if skill_id else None
                if skill_id and not selected_skill:
                    return self.send(404)
                data={'request':request}
                if task:
                    data.update(title=task['title'],brief=task['brief'],stage=pipeline.MODES[mode])
                    if mode=='work':
                        documents=c.execute('SELECT name,data FROM attachments WHERE job_id=? AND length(data)<=12000 LIMIT 5',(task_id,))
                        data['text_files']={r['name']:r['data'].decode('utf8',errors='replace') for r in documents if Path(r['name']).suffix.lower() in ('.txt','.md','.csv')}
                    else:
                        data['submitted_result']=task['draft']
                        data['revision']=task['revision']
                    if mode=='publish':
                        approved=pipeline.approval(c,task)
                        data.update(page_id=approved['page_id'],purpose='Kiểm tra bản đã duyệt trước khi đăng. Không sửa hoặc đăng nội dung.')
                result=personal_agents.execute(c,ROOT,owner,agent,request,job=task,mode=mode,skill=selected_skill,context=data,
                                               authorize=self.person)
                if result is None:
                    return failure('Hãy kết nối tài khoản AI của bạn trước.',409)
                return self.redirect('/job/'+task_id if task and mode=='work' and field('inline')=='yes' else return_url)
            return self.send(400)
        except pipeline.StaleRun:
            c.rollback()
            return self.send(409,page('Công việc hoặc quyền truy cập đã thay đổi','<p>Mở lại công việc trước khi chạy agent.</p>'))
        except ModelUnavailable as error:
            c.rollback()
            return failure(str(error),409)
        except (OSError,ValueError,KeyError,IndexError,StopIteration,InvalidToken,GatewayError,TenantProvisionError):
            c.rollback()
            return failure('Chưa thực hiện được. Kiểm tra kết nối AI, hạn mức hoặc số agent cá nhân.',502)

    def password_login(self, email, password, target):
        retry='<p><a href="/join">Thử lại</a></p><p>'+RECOVERY_LINK+'</p>'
        if len(email)>254 or not re.fullmatch(r'[^@\s]+@[^@\s]+',email):
            return self.send(403,page('Email hoặc mật khẩu chưa đúng',retry))
        with closing(db()) as c,c:
            address=self.headers.get('X-Fada-Client-IP',self.client_address[0])
            if not account_password.permit(c,email,address):
                return self.send(429,page('Thử lại sau','<p>Hãy chờ 15 phút hoặc đặt lại mật khẩu qua email.</p>'+retry))
            row=c.execute("""SELECT pw.salt,pw.hash FROM account_passwords pw JOIN people p USING(email)
                             WHERE pw.email=? AND pw.email NOT IN (SELECT email FROM locked_people)""",(email,)).fetchone()
            try:
                valid=account_password.verify(password,row)
            except RuntimeError:
                return self.send(503,page('Xác minh mật khẩu đang bận',retry))
            except ValueError:
                valid=False
            if not valid:
                return self.send(403,page('Email hoặc mật khẩu chưa đúng',retry))
            c.execute('BEGIN IMMEDIATE')
            fresh=c.execute("""SELECT salt,hash FROM account_passwords WHERE email=?
                               AND email NOT IN (SELECT email FROM locked_people)""",(email,)).fetchone()
            if not fresh or fresh['hash']!=row['hash']:
                return self.send(403)
            key=secrets.token_urlsafe(32)
            c.execute('INSERT INTO sessions VALUES (?,?,?)',(digest(key),email,int(time.time())+86400))
            c.execute('DELETE FROM password_attempts WHERE email=?',(email,))
            c.commit()
        self.redirect(landing(target),headers=[('Set-Cookie',f'{COOKIE}={key}; Path=/; Max-Age=86400; Secure; HttpOnly; SameSite=Strict')])

    def account_page(self,c,person,message='',status=200):
        email=person['email']
        profile=c.execute('SELECT display_name FROM account_profiles WHERE email=?',(email,)).fetchone()
        has_password=c.execute('SELECT 1 FROM account_passwords WHERE email=?',(email,)).fetchone()
        current='<label>Mật khẩu hiện tại<input type="password" name="current" autocomplete="current-password" required></label>' if has_password else ''
        role={'owner':'Owner','lead':'Lead','member':'Thành viên'}[person['role']]
        body=f'''<p role="status">{esc(message)}</p><p><a href="/ai/channel">Kênh đăng bài của tôi</a></p><section><h2>Hồ sơ</h2><p>{esc(email)} · {role}</p>
<form method="post" action="/account"><label>Tên hiển thị<input name="name" value="{esc(profile["display_name"] if profile else "")}" maxlength="100" required></label>
<button name="action" value="profile">Lưu hồ sơ</button></form></section>
<section><h2>{'Đổi mật khẩu' if has_password else 'Tạo mật khẩu'}</h2>
<form method="post" action="/account">{current}
<label>Mật khẩu mới<input type="password" name="new" minlength="12" maxlength="256" autocomplete="new-password" required></label>
<label>Nhập lại mật khẩu mới<input type="password" name="confirm" minlength="12" maxlength="256" autocomplete="new-password" required></label>
<button name="action" value="password">Lưu mật khẩu</button></form></section>
<section><h2>Phiên đăng nhập</h2><form method="post" action="/account">
<button name="action" value="logout">Đăng xuất</button> <button name="action" value="logout_all">Đăng xuất mọi thiết bị</button></form></section>'''
        return self.send(status,page('Tài khoản của tôi',body,person['role'],'/account'))

    def change_account(self,c,person,field,form):
        email,action=person['email'],field('action')
        if action=='profile' and 0<len(field('name'))<=100:
            c.execute('''INSERT INTO account_profiles VALUES (?,?)
                         ON CONFLICT(email) DO UPDATE SET display_name=excluded.display_name''',(email,field('name')))
            c.commit()
            return self.account_page(c,person,'Đã lưu hồ sơ.')
        if action in ('logout','logout_all'):
            if action=='logout_all':
                c.execute('DELETE FROM sessions WHERE email=?',(email,))
            else:
                c.execute('DELETE FROM sessions WHERE digest=?',(self.session_ref(),))
            c.commit()
            return self.redirect('/join',headers=[('Set-Cookie',f'{COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict')])
        if action!='password':
            return self.send(400)
        current,new,confirm=[form.get(name,[''])[0] for name in ('current','new','confirm')]
        if not self.valid_new_password(new,confirm):
            return self.account_page(c,person,'Mật khẩu phải có ít nhất 12 ký tự và hai lần nhập phải giống nhau.',400)
        if not account_password.permit(c,email,self.headers.get('X-Fada-Client-IP',self.client_address[0])):
            return self.account_page(c,person,'Hãy thử lại sau 15 phút.',429)
        row=c.execute('SELECT salt,hash FROM account_passwords WHERE email=?',(email,)).fetchone()
        try:
            if row and not account_password.verify(current,row):
                return self.account_page(c,person,'Mật khẩu hiện tại chưa đúng.',403)
        except (RuntimeError,ValueError):
            return self.account_page(c,person,'Chưa thể xác minh mật khẩu hiện tại.',403)
        c.execute('BEGIN IMMEDIATE')
        fresh=c.execute('SELECT hash FROM account_passwords WHERE email=?',(email,)).fetchone()
        if not self.person(c) or (fresh['hash'] if fresh else None)!=(row['hash'] if row else None):
            return self.account_page(c,person,'Phiên hoặc mật khẩu đã thay đổi. Hãy đăng nhập lại.',409)
        try:
            account_password.set_password(c,email,new)
        except (RuntimeError,ValueError):
            c.rollback()
            return self.account_page(c,person,'Chưa thể lưu mật khẩu. Vui lòng thử lại.',503)
        c.execute('DELETE FROM sessions WHERE email=? AND digest<>?',(email,self.session_ref()))
        c.execute('DELETE FROM password_resets WHERE email=?',(email,))
        c.execute('DELETE FROM password_attempts WHERE email=?',(email,))
        c.commit()
        return self.account_page(c,person,'Đã lưu mật khẩu. Các phiên khác đã được đăng xuất.')

    @staticmethod
    def valid_new_password(new,confirm):
        return 12<=len(new)<=256 and len(new.encode())<=512 and new==confirm

    def reset_page(self,key='',message='',status=200):
        valid_key=key if re.fullmatch(r'[A-Za-z0-9_-]{43}',key) else ''
        field_type='hidden' if valid_key else 'text'
        hidden=' hidden' if valid_key else ''
        body=f'''<p role="alert">{esc(message)}</p>
<p>Đặt mật khẩu từ 12 ký tự trở lên và nhập giống nhau ở cả hai ô.</p>
<form method="post" action="/join/reset-password">
<label id="reset-code"{hidden}>Mã trong email đặt lại mật khẩu
<input type="{field_type}" name="key" value="{valid_key}" spellcheck="false" autocapitalize="off" required></label>
<p id="reset-code-hint"{hidden}>Nếu email chỉ có link, sao chép phần sau dấu # trong link và dán vào ô mã.</p>
<label>Mật khẩu mới<input type="password" name="new" minlength="12" maxlength="256" autocomplete="new-password" required></label>
<label>Nhập lại mật khẩu mới<input type="password" name="confirm" minlength="12" maxlength="256" autocomplete="new-password" required></label>
<button>Đặt lại mật khẩu</button></form><p>{RECOVERY_LINK}</p><p><a href="/join">Về đăng nhập</a></p>'''
        body+='''<script>
const code=document.querySelector('#reset-code input');
const token=location.hash.slice(1);
if(/^[A-Za-z0-9_-]{43}$/.test(token)){
  code.value=token;
  code.type='hidden';
  document.querySelector('#reset-code').hidden=true;
  document.querySelector('#reset-code-hint').hidden=true;
  history.replaceState(null,'',location.pathname);
}
const password=code.form.elements.new;
const confirm=code.form.elements.confirm;
const check=()=>confirm.setCustomValidity(confirm.value&&confirm.value!==password.value?'Hai ô mật khẩu chưa giống nhau.':'');
password.addEventListener('input',check);
confirm.addEventListener('input',check);
</script>'''
        return self.send(status,page('Đặt lại mật khẩu',body))

    def reset_password(self,key,new,confirm):
        expired='Link đã hết hạn hoặc đã được dùng. Hãy yêu cầu link mới.'
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}',key):
            self.log_message('Password reset rejected: missing or invalid code format')
            return self.reset_page(message='Mã đặt lại chưa hợp lệ. Hãy dán mã trong email hoặc phần sau dấu # của link.',status=400)
        if not self.valid_new_password(new,confirm):
            self.log_message('Password reset rejected: password confirmation or length')
            return self.reset_page(key,'Dùng ít nhất 12 ký tự và nhập giống nhau ở cả hai ô.',400)
        with closing(db()) as c,c:
            c.execute('BEGIN IMMEDIATE')
            row=c.execute("""SELECT r.email FROM password_resets r JOIN people p USING(email)
                             WHERE digest=? AND expires>? AND r.email NOT IN (SELECT email FROM locked_people)""",
                          (digest(key),int(time.time()))).fetchone()
            if not row:
                return self.reset_page(message=expired,status=403)
            email=row['email']
            try:
                account_password.set_password(c,email,new)
            except (RuntimeError,ValueError):
                c.rollback()
                return self.reset_page(key,'Chưa thể lưu mật khẩu. Vui lòng thử lại.',503)
            for table in ('password_resets','sessions','invites','password_attempts'):
                c.execute(f'DELETE FROM {table} WHERE email=?',(email,))
            c.commit()
        return self.redirect('/join?password=reset',headers=[('Set-Cookie',f'{COOKIE}=; Path=/; Max-Age=0; Secure; HttpOnly; SameSite=Strict')])

    def request_login(self, email, target, *, reset=False):
        purpose='đặt lại mật khẩu' if reset else 'đăng nhập'
        response = page('Kiểm tra hộp thư',f'<p>Nếu email đã được mời và đang hoạt động, Fada sẽ gửi link {purpose} dùng một lần, có hiệu lực 15 phút.</p><a href="/join">Về đăng nhập</a>')
        if len(email)>254 or not re.fullmatch(r'[^@\s]+@[^@\s]+',email):
            return self.send(200,response)
        now, token = int(time.time()), secrets.token_urlsafe(32)
        token_hash = digest(token)
        with closing(db()) as c,c:
            c.execute('BEGIN IMMEDIATE')
            active = c.execute('SELECT 1 FROM people WHERE email=? AND email NOT IN (SELECT email FROM locked_people)',(email,)).fetchone()
            c.execute('DELETE FROM login_requests WHERE requested<?',(now-3600,))
            recent = c.execute('SELECT 1 FROM login_requests WHERE email=? AND requested>?',(email,now-300)).fetchone()
            if not active or recent or c.execute('SELECT count(*) FROM login_requests').fetchone()[0]>=100:
                return self.send(200,response)
            c.execute('INSERT INTO login_requests VALUES (?,?)',(email,now))
            table='password_resets' if reset else 'invites'
            c.execute(f'DELETE FROM {table} WHERE expires<?',(now,))
            c.execute(f'INSERT INTO {table} VALUES (?,?,?)',(token_hash,email,now+900))
        path='/join/reset-password' if reset else '/join?next='+quote(landing(target),safe='')
        link=ORIGIN + path + '#' + token
        try:
            if reset:
                send_login(email,link,token_hash,reset=True)
            else:
                send_login(email,link,token_hash)
        except (OSError,ValueError):
            self.log_error('Login email delivery unavailable')
        return self.send(200,response)

    def save_integration(self, c, person, field):
        if not access.is_owner(person):
            return self.send(403)
        service = field('service')
        try:
            if service == 'facebook':
                config = connect_facebook(field('token'), field('page'), field('version'))
            elif service == 'native_reminders':
                from native_reminders import eligible_channels
                channel,chat = field('channel'),field('chat')
                if not re.fullmatch(r'-[0-9]{4,20}',chat):
                    raise ValueError('Expected Telegram group')
                _,allowed=eligible_channels(ROOT)
                if not any(ch['name']==channel for ch in allowed):
                    raise ValueError('Telegram channel must belong to fada-manager')
                c.execute('''INSERT INTO native_reminder_target VALUES (1,?,?)
                             ON CONFLICT(id) DO UPDATE SET channel=excluded.channel,chat=excluded.chat''',(channel,chat))
                c.commit()
                return self.redirect('/integrations')
            elif service == 'native_reminders_off':
                c.execute('DELETE FROM native_reminder_target WHERE id=1')
                c.commit()
                return self.redirect('/integrations')
            elif service == 'native_reminder_confirm':
                from native_reminders import confirm
                c.execute('BEGIN IMMEDIATE')
                actor=self.person(c)
                if not actor or not access.is_owner(actor):
                    return self.send(403)
                if not confirm(c,field('reference'),field('message_id'),actor['email']):
                    return self.send(409, page('Không thể xác nhận tin nhắc','<p>Kiểm tra mã đối soát và ID tin nhắn trong nhóm Telegram.</p>'))
                c.commit()
                return self.redirect('/integrations')
            else:
                return self.send(400)
            save_settings(ROOT, service, config)
        except (OSError, ValueError, KeyError):
            return self.send(400, page('Chưa lưu được kết nối', '<p>Kiểm tra token, ID và quyền đã cấp.</p><a href="/integrations">Thử lại</a>'))
        self.redirect('/integrations')

    def finish_ai_login(self, c, person, field):
        email = person['email']
        c.execute('BEGIN IMMEDIATE')
        if not self.person(c):
            return self.send(403)
        expected_epoch=ai_lifecycle.epoch(c,email)
        previous=ai_lifecycle.connection(c,email)
        row = c.execute("""DELETE FROM ai_login_states WHERE state=? AND email=? AND session=? AND expires>?
                           RETURNING verifier,task_id""",
                        (digest(field('state')), email, self.session_ref(), int(time.time()))).fetchone()
        c.commit()
        if not row or not field('code'):
            return self.redirect('/ai?connection=failed')
        try:
            vault = cipher(ROOT)
            key = ai_login.exchange(field('code'), vault.decrypt(row['verifier']).decode())
            if configured_tenant_id():
                ai_login.verify_credential('openrouter',key)
        except (OSError, ValueError, KeyError, InvalidToken):
            return self.redirect('/ai?connection=failed')
        c.execute('BEGIN IMMEDIATE')
        if not self.person(c):
            return self.send(403)
        current=ai_lifecycle.connection(c,email)
        if (expected_epoch!=ai_lifecycle.epoch(c,email) or
                (tuple(previous) if previous else None)!=(tuple(current) if current else None)):
            return self.redirect('/ai?connection=failed')
        ai_lifecycle.rotate(c,email)
        c.execute("""INSERT INTO ai_connections(email,credential,model,notes,provider) VALUES (?,?,?,'','openrouter')
                     ON CONFLICT(email) DO UPDATE SET credential=excluded.credential,
                     provider=excluded.provider,model=excluded.model""",
                  (email, vault.encrypt(key.encode()), ai_login.DEFAULT_MODEL))
        ai_lifecycle.audit_connection(c,email,email,'ai.replace' if previous else 'ai.connect',
                                      previous,ai_lifecycle.connection(c,email))
        c.commit()
        if not ai_lifecycle.cleanup_company(c,ROOT,email=email):
            return self.redirect('/ai?connection=pending')
        if row['task_id'] and pipeline.context(c,person,row['task_id'],'work'):
            return self.redirect('/work/tasks/'+row['task_id'])
        return self.redirect('/ai?connection=ok')

    def save_ai(self, c, person, field):
        email = person['email']
        action = field('action')
        submitted=field('key')
        if action=='save' and configured_tenant_id() and re.fullmatch(r'sk-[a-zA-Z0-9_-]{10,509}',submitted):
            previous_epoch=ai_lifecycle.epoch(c,email)
            try:
                ai_login.verify_credential('openai',submitted)
            except (OSError,ValueError):
                return self.send(400,page('Chưa xác minh được khóa OpenAI',''))
        else:
            previous_epoch=None
        c.execute('BEGIN IMMEDIATE')
        person=self.person(c)
        if not person:
            return self.send(403)
        if previous_epoch is not None and ai_lifecycle.epoch(c,email)!=previous_epoch:
            return self.send(409,page('Kết nối AI đã thay đổi. Mở lại biểu mẫu.',''))
        task_id=field('task')
        task=pipeline.context(c,person,task_id,'work') if task_id else None
        if task_id and task is None:
            return self.send(404)
        previous=ai_lifecycle.connection(c,email)
        display_name=field('display_name') or (previous['display_name'] if previous else 'Model cá nhân')
        if len(display_name)>120 or any(ord(value)<32 for value in display_name):
            return self.send(400,page('Tên hiển thị chưa hợp lệ',''))
        if action == 'openrouter':
            if task and field('save_draft')=='yes':
                if (field('revision')!=str(task['revision']) or
                        field('assignment_version')!=str(task['assignment_version'])):
                    return self.send(409,page('Công việc đã thay đổi', '<p>Mở lại công việc trước khi kết nối.</p>'))
                pipeline.save_draft(c,task,email,field('draft'))
            ai_lifecycle.bump(c,email)
            state = secrets.token_urlsafe(32)
            url, verifier = ai_login.authorize(ORIGIN, state)
            now = int(time.time())
            c.execute('DELETE FROM ai_login_states WHERE expires<=? OR email=?', (now, email))
            c.execute('''INSERT INTO ai_login_states(state,email,session,verifier,expires,task_id)
                         VALUES (?,?,?,?,?,?)''', (
                digest(state), email, self.session_ref(), cipher(ROOT).encrypt(verifier.encode()), now+600,task_id or None))
            c.commit()
            return self.redirect(url)
        if action == 'settings':
            model, notes = field('model'), field('notes')
            if not re.fullmatch(r'[a-zA-Z0-9_.:-]+/[a-zA-Z0-9_.:-]+', model) or len(model)>128 or len(notes)>6000:
                return self.send(400, page('Kiểm tra lại mô hình', '<a href="/ai">Quay lại</a>'))
            if not previous or previous['provider']!='openrouter':
                return self.send(409)
            if display_name!=previous['display_name']:
                ai_lifecycle.rotate(c,email)
            c.execute("UPDATE ai_connections SET model=?,notes=?,display_name=? WHERE email=? AND provider='openrouter'",
                      (model, notes, display_name,email))
            ai_lifecycle.audit_connection(c,email,email,'ai.settings',previous,previous)
            c.commit()
            if not ai_lifecycle.cleanup_company(c,ROOT,email=email):
                return self.send(409,page('Đã lưu cấu hình. Đang thu hồi phiên AI cũ.',''))
            return self.redirect('/ai')
        if action == 'disconnect':
            ai_lifecycle.disconnect(c,email,actor=email)
        elif action == 'save':
            key, model, notes = (field(name) for name in ('key','model','notes'))
            old = c.execute("SELECT credential FROM ai_connections WHERE email=? AND provider='openai'", (email,)).fetchone()
            if not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,100}', model) or len(notes)>6000 or (not key and not old) or (key and not re.fullmatch(r'sk-[a-zA-Z0-9_-]{10,509}', key)):
                return self.send(400, page('Kiểm tra lại kết nối', '<a href="/ai">Quay lại</a>'))
            credential = cipher(ROOT).encrypt(key.encode()) if key else old['credential']
            if key or (previous and display_name!=previous['display_name']):
                ai_lifecycle.rotate(c,email)
                c.execute('DELETE FROM ai_login_states WHERE email=?',(email,))
            c.execute('''INSERT INTO ai_connections(email,credential,model,notes,display_name) VALUES (?,?,?,?,?)
                         ON CONFLICT(email) DO UPDATE SET credential=excluded.credential,model=excluded.model,
                            notes=excluded.notes,display_name=excluded.display_name,provider=excluded.provider''',
                      (email,credential,model,notes,display_name))
            event='ai.replace' if key and previous else 'ai.connect' if key else 'ai.settings'
            ai_lifecycle.audit_connection(c,email,email,event,previous,ai_lifecycle.connection(c,email))
        else:
            return self.send(400)
        c.commit()
        if not ai_lifecycle.cleanup_company(c,ROOT,email=email):
            return self.send(409,page('Đã cập nhật cấu hình. Đang thu hồi khóa AI cũ.',''))
        return self.redirect('/job/'+task_id if task_id else '/ai')

    def run_ai(self, c, person, job_id, profile, engine, skill):
        job = c.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not can_read(c, person, job):
            return self.send(404)
        if profile not in PROFILES or skill not in SKILLS or engine not in ('direct','goclaw'):
            return self.send(400)
        connection = c.execute('SELECT * FROM ai_connections WHERE email=?', (person['email'],)).fetchone()
        if not connection:
            return self.send(409, page('Cần kết nối AI của bạn', '<a href="/ai">Mở Bộ não AI</a>'))
        context = {k:job[k] for k in ('title','brief','draft')}
        docs = c.execute('SELECT name,data FROM attachments WHERE job_id=? AND length(data)<=12000 ORDER BY rowid LIMIT 5', (job_id,))
        context['skill'] = dict(zip(('name', 'instructions'), SKILLS[skill]))
        context['text_files'] = {}
        for doc in docs:
            if Path(doc['name']).suffix.lower() in ('.txt','.md','.csv'):
                context['text_files'][doc['name']] = doc['data'].decode('utf-8', errors='replace')
        try:
            if engine=='direct' and connection['provider']=='openrouter':
                return self.send(400)
            output,tokens,usage=run_goclaw(c,ROOT,person['email'],connection,profile,context,authorize=self.person)
            c.execute('BEGIN IMMEDIATE')
            ai_lifecycle.check_connection(c,person['email'],connection)
            current=c.execute('SELECT * FROM jobs WHERE id=?',(job_id,)).fetchone()
            fresh=self.person(c)
            if not fresh or not can_read(c,fresh,current) or any(
                    current[field]!=job[field] for field in ('revision','status','assignment_version','assignee')):
                raise pipeline.StaleRun()
        except pipeline.StaleRun:
            c.rollback()
            return self.send(409,page('Công việc hoặc kết nối AI đã thay đổi',''))
        except (OSError, ValueError, KeyError, IndexError, StopIteration, InvalidToken,GatewayError,TenantProvisionError):
            c.rollback()
            return self.send(502,page('AI chưa trả kết quả','<p>Kiểm tra kết nối, mô hình và hạn mức của tài khoản AI cá nhân.</p><a href="/ai">Mở Bộ não AI</a>'))
        c.execute('INSERT INTO personal_ai_usage VALUES (?,?,?,?,?,?,?,?)',usage)
        c.execute('INSERT INTO ai_runs VALUES (?,?,?,?,?,?,?,?)', (secrets.token_hex(16),person['email'],job_id,profile,connection['model'],output,tokens,int(time.time())))
        c.commit()
        self.redirect('/job/'+job_id)

    def upload_attachment(self, job_id):
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            return self.send(400)
        name = unquote(self.headers.get('X-Fada-Filename', ''))
        if not name or len(name) > 180 or any(ord(c) < 32 or c in '/\\' for c in name):
            return self.send(400)
        if not 0 < size <= 4 * 1024 * 1024:
            return self.send(413)
        with closing(db()) as c, c:
            person = self.person(c)
            if not person:
                return self.send(403)
            job = c.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not can_read(c, person, job):
                return self.send(404)
            data = self.rfile.read(size)
            if len(data) != size:
                return self.send(400)
            c.execute('BEGIN IMMEDIATE')
            job = c.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            person=self.person(c)
            if not person or not can_read(c, person, job) or (not manages(c, person, job['project_id']) and job['status'] not in ACTIVE):
                return self.send(403)
            if c.execute('SELECT count(*) FROM attachments WHERE job_id=?', (job_id,)).fetchone()[0] >= 10:
                return self.send(409)
            c.execute('INSERT INTO attachments VALUES (?,?,?,?)', (secrets.token_hex(16), job_id, name, data))
            c.commit()
        self.send(201)

def retry_retired_resources():
    errors=(sqlite3.Error,)
    if os.environ.get('FADA_WORK_DATABASE_FILE'):
        import psycopg
        errors+=(psycopg.Error,)
    while True:
        try:
            with closing(db()) as c:
                ai_lifecycle.cleanup(c,ROOT)
        except errors:
            logging.warning('Fada credential cleanup will retry after a database error')
        time.sleep(15)


if __name__ == '__main__':
    os.umask(0o077)
    initialize()
    if len(sys.argv) == 3 and sys.argv[1] == 'invite':
        print(invite(sys.argv[2].lower()))
    else:
        Thread(target=retry_retired_resources,daemon=True).start()
        ThreadingHTTPServer(('127.0.0.1', int(os.environ.get('FADA_PORT', '14620'))), Portal).serve_forever()

