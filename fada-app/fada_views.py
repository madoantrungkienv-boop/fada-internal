from datetime import datetime, timedelta
from html import escape

from workspace import ACTIVE, VN, deadline

STATUS_STYLE = {
    'Đã giao':'new','Đang làm':'work','Bị chặn':'danger','Cần sửa':'warning',
    'Chờ duyệt':'review','Đã duyệt':'done','Hoàn thành':'done',
}


def esc(value):
    return escape(str(value),quote=True)


def badge(status):
    return f'<span class="status {STATUS_STYLE.get(status,"new")}">{esc(status)}</span>'


def date_label(value):
    try:
        return deadline(value).strftime('%d/%m/%Y · %H:%M')
    except (ValueError,TypeError):
        return str(value or 'Chưa đặt hạn')


def due_state(job,now=None):
    if job['status'] not in ACTIVE:
        return ''
    try:
        expires=deadline(job['due'])
    except (ValueError,TypeError):
        return ''
    now=now or datetime.now(VN)
    if expires<now:
        return 'overdue'
    if expires<=now+timedelta(days=1):
        return 'today'
    return ''


def display_names(connection):
    return {r['email']:r['display_name'] for r in
            connection.execute("SELECT email,display_name FROM account_profiles WHERE display_name<>''")}


def person_label(email,names):
    return names.get(email,email)


def heading(title,action=''):
    return f'<header class="page-heading"><h1>{esc(title)}</h1>{action}</header>'


def result_markup(value):
    if not value:
        return '<p class="muted">Chưa có kết quả được nộp.</p>'
    # Keep submitted text intact. Linkify only lines that consist of an HTTP(S) URL.
    from urllib.parse import urlsplit
    lines=[]
    for line in value.splitlines():
        candidate=line.strip()
        if candidate.startswith(('https://','http://')) and not any(ch.isspace() for ch in candidate):
            try:
                target=urlsplit(candidate)
                if target.hostname and not target.username and not target.password:
                    lines.append(f'<a href="{esc(candidate)}" target="_blank" rel="noopener noreferrer">{esc(candidate)}</a>')
                    continue
            except ValueError:
                pass
        lines.append(esc(line))
    return '<div class="prose result-content">'+'<br>'.join(lines)+'</div>'
