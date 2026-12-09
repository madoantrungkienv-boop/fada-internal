import json
import os
import time
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from urllib.error import HTTPError

from portal import ROOT, ORIGIN, db, esc, initialize
from integrations import load_settings, settings_path, telegram
from workspace import ACTIVE, VN, deadline
from work_database import Database


def events(job, now):
    try:
        due = deadline(job['due'])
    except (TypeError, ValueError):
        return []
    if job['status'] == 'Hoàn thành':
        return [('completed', str(job['revision']))]
    if job['status'] == 'Chờ duyệt':
        return [('review', str(job['revision']))]
    if job['status'] not in ACTIVE or due <= now:
        return []
    version = str(job['schedule_version'])
    result = [('assigned', job['due'] if version == '0' else version)]
    if due - now <= timedelta(hours=2):
        result.append(('reminder_2h', version))
    elif due - now <= timedelta(hours=24):
        result.append(('reminder_24h', version))
    return result


def job_message(job, kind, user):
    link = f'<a href="{ORIGIN}/job/{job["id"]}">Mở task</a>'
    name = esc(job['assignee'].split('@')[0])
    person = f'<a href="tg://user?id={user}">{name}</a>' if user else name
    labels = {'assigned':'Người phụ trách hoặc hạn nộp đã được cập nhật',
              'reminder_2h':'Còn tối đa 2 giờ', 'reminder_24h':'Còn tối đa 24 giờ',
              'review':'Chờ duyệt', 'completed':'Đã hoàn thành'}
    return f'{labels[kind]} · <b>{esc(job["title"])}</b>\nPhụ trách: {person}\nHạn: {esc(job["due"].replace("T"," "))} (giờ Việt Nam)\n{link}'


def send_telegram(token, chat, topic, message):
    params = {'chat_id':chat, 'text':message, 'parse_mode':'HTML', 'disable_web_page_preview':'true'}
    if topic:
        params['message_thread_id'] = topic
    return telegram(token, 'sendMessage', params)['message_id']


def deliver(conn, config, key, topic, message, send):
    now = int(time.time())
    claimed = conn.execute("""INSERT INTO telegram_receipts(event_key,status,updated) VALUES (?,'sending',?)
                              ON CONFLICT(event_key) DO UPDATE SET status='sending',updated=excluded.updated
                              WHERE telegram_receipts.status='retry' AND telegram_receipts.updated<=excluded.updated""",
                           (key, now)).rowcount
    conn.commit()
    if not claimed:
        return
    status, updated, message_id = 'sent', now, None
    try:
        message_id = send(config['token'],config['chat_id'],topic,message)
    except HTTPError as error:
        if error.code == 429:
            try:
                seconds = int(json.load(error).get('parameters',{}).get('retry_after',60))
            except (ValueError, TypeError):
                seconds = 60
            status, updated = 'retry', now + max(60,seconds)
        else:
            status = 'failed' if error.code in (400,401,403,404) else 'delivery_unconfirmed'
    except (OSError, ValueError, KeyError):
        status = 'delivery_unconfirmed'
    conn.execute('UPDATE telegram_receipts SET status=?,updated=?,message_id=? WHERE event_key=?',
                 (status,updated,message_id,key))
    conn.commit()


def run(now, config, send=send_telegram):
    chat = int(config['chat_id'])
    if chat >= 0:
        raise ValueError('Expected a Telegram group ID')
    with closing(db()) as conn, conn:
        if not isinstance(conn, Database):
            conn.execute("""CREATE TABLE IF NOT EXISTS telegram_receipts (
              event_key TEXT PRIMARY KEY, status TEXT NOT NULL, updated INTEGER NOT NULL, message_id INTEGER
            )""")
            if 'message_id' not in {r['name'] for r in conn.execute('PRAGMA table_info(telegram_receipts)')}:
                conn.execute('ALTER TABLE telegram_receipts ADD COLUMN message_id INTEGER')
        conn.execute("UPDATE telegram_receipts SET status='delivery_unconfirmed' WHERE status='sending' AND updated<?",
                     (int(time.time())-300,))
        conn.commit()
        jobs = conn.execute("""SELECT j.*,p.topic FROM jobs j LEFT JOIN projects p ON p.id=j.project_id
                               WHERE j.assignee NOT IN (SELECT email FROM locked_people) ORDER BY j.due,j.id""").fetchall()
        overdue = defaultdict(list)
        for job in jobs:
            topic = job['topic'] or 0
            user = config['members'].get(job['assignee'])
            for kind, version in events(job, now):
                if kind == 'reminder_2h' and not job['schedule_version'] and not topic:
                    old_key = json.dumps([job['id'],'reminder',job['assignee'],job['due'],chat])
                    if conn.execute('SELECT 1 FROM telegram_receipts WHERE event_key=?',(old_key,)).fetchone():
                        continue
                parts = [job['id'],kind,job['assignee'],version,chat]
                key = json.dumps(parts + [topic] if topic else parts)
                deliver(conn,config,key,topic,job_message(job,kind,user),send)
            if now.weekday()<5 and now.hour>=9 and job['status'] in ACTIVE:
                try:
                    if deadline(job['due']) <= now:
                        overdue[topic].append(job)
                except ValueError:
                    continue
        for topic, late in overdue.items():
            key = json.dumps(['overdue',now.date().isoformat(),chat,topic])
            links = '\n'.join(f'• <a href="{ORIGIN}/job/{j["id"]}">{esc(j["title"][:65])}</a>' for j in late[:12])
            deliver(conn,config,key,topic,f'<b>Task quá hạn hôm nay · {len(late)}</b>\n{links}\n<a href="{ORIGIN}">Mở bảng công việc</a>',send)


if __name__ == '__main__':
    os.umask(0o077)
    config_file = settings_path(ROOT, 'telegram')
    if config_file.is_file():
        initialize()
        run(datetime.now(VN), load_settings(ROOT, 'telegram'))
