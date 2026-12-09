"""Create a multi-revision fixture and exercise old URLs after restoring it."""

from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
import sys
from threading import Thread
from urllib.parse import urlencode

from check_access import A, B, LEAD, PASSWORD, portal, seed


def request(port, path, expected, *, cookie='', form=None, upload=None):
    headers = {'Origin': portal.ORIGIN, 'Cookie': cookie}
    body = None
    if form is not None:
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
        body = urlencode(form)
    if upload is not None:
        headers['X-Fada-Filename'] = 'du-lieu.bin'
        body = upload
    with closing(HTTPConnection('127.0.0.1', port, timeout=5)) as connection:
        connection.request('GET' if body is None else 'POST', path, body, headers)
        response = connection.getresponse()
        content = response.read()
        assert response.status == expected, (path, expected, response.status)
        return response.headers, content


def login(port, email):
    headers, _ = request(port, '/join', 303, form={'action':'password', 'email':email, 'password':PASSWORD})
    return headers['Set-Cookie'].split(';', 1)[0]


def create(port, lead):
    headers, _ = request(port, '/jobs', 303, cookie=lead, form={
        'title':'Đối soát migration', 'brief':'Brief thử có tiếng Việt', 'assignee':A, 'due':'2030-08-01T11:00',
    })
    return headers['Location']


def fixture(port, lead, member, links='trial-links.txt'):
    task = create(port, lead)
    request(port, task + '/attachments', 201, cookie=lead, upload=b'\x00\xff\x80\n')
    request(port, task, 303, cookie=member, form={'decision':'start'})
    request(port, task, 303, cookie=member, form={'draft':'Bản nộp số 1', 'revision':0, 'assignment_version':0})
    request(port, task, 303, cookie=lead, form={'decision':'changes', 'revision':1, 'note':'Sửa tiêu đề'})
    request(port, task, 303, cookie=member, form={'draft':'Bản nộp số 2', 'revision':1, 'assignment_version':0})
    with closing(portal.db()) as c:
        attachment = c.execute('SELECT id FROM attachments WHERE job_id=?',(task[5:],)).fetchone()[0]
    (portal.ROOT/links).write_text(f'{task}\n/attachment/{attachment}\n')


def seed_auxiliary_records():
    job = 'e' * 32
    with closing(portal.db()) as c, c:
        c.execute('INSERT INTO job_checklist VALUES (?,0)', (job,))
        c.execute('INSERT INTO task_drafts (job_id,email,content) VALUES (?,?,?)', (job, A, 'Nháp riêng'))
        c.execute('INSERT INTO publication_approvals VALUES (?,1,?,?,?,unixepoch())',
                  (job, 'test-page', '', LEAD))
        c.execute('''INSERT INTO facebook_receipts (job_id,revision,page_id,status,post_id,permalink)
                     VALUES (?,1,'test-page','published','test-post','https://example.invalid/post')''', (job,))
        c.execute("INSERT INTO native_reminder_events (name,job_id,state) VALUES ('test-reminder',?,'unconfirmed')", (job,))


def verify(port, lead, member, source, links='trial-links.txt'):
    task, attachment = (source/links).read_text().splitlines()
    other = login(port, B)
    request(port, '/jobs/board', 200, cookie=member)
    request(port, task, 404, cookie=other)
    request(port, attachment, 404, cookie=other)
    request(port, task, 200, cookie=member)
    _, binary = request(port, attachment, 200, cookie=member)
    assert binary == b'\x00\xff\x80\n'
    request(port, task, 409, cookie=lead, form={'decision':'approve','revision':1})
    request(port, task, 303, cookie=lead, form={'decision':'approve','revision':2})
    request(port, task, 303, cookie=lead, form={'decision':'complete','revision':2})
    with closing(portal.db()) as c:
        job = c.execute('SELECT draft,status,revision FROM jobs WHERE id=?',(task[5:],)).fetchone()
        assert tuple(job) == ('Bản nộp số 2', 'Hoàn thành', 2)
        notes = c.execute("SELECT note FROM job_history WHERE job_id=? AND event IN ('Chờ duyệt','Cần sửa') ORDER BY id",
                          (task[5:],)).fetchall()
        assert [note[0] for note in notes] == ['Bản nộp số 1', 'Sửa tiêu đề', 'Bản nộp số 2']
    fixture(port, lead, member, 'rollback-links.txt')
    print('PASS Portal: legacy task/file URLs, role scope, two submissions, review, stale approval rejection and new task')
    reassigned = create(port, lead)
    request(port, reassigned, 303, cookie=lead,
            form={'decision':'schedule','assignee':B,'due':'2030-08-02T10:00'})
    request(port, reassigned, 404, cookie=member)
    request(port, reassigned, 303, cookie=other, form={'decision':'start'})
    print('PASS Portal: reassign, change deadline and revoke former assignee access')


if __name__ == '__main__':
    action = sys.argv[1]
    if action == 'seed':
        seed()
    with portal.ThreadingHTTPServer(('127.0.0.1', 0), portal.Portal) as server:
        port = server.server_port
        portal.ORIGIN = f'http://localhost:{port}'
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            lead, member = login(port, LEAD), login(port, A)
            if action == 'seed':
                fixture(port, lead, member)
                seed_auxiliary_records()
            elif action == 'verify':
                verify(port, lead, member, Path(sys.argv[2]))
            elif action == 'verify-rollback':
                verify(port, lead, member, Path(sys.argv[2]), 'rollback-links.txt')
            else:
                raise ValueError(action)
        finally:
            server.shutdown()
            thread.join()
