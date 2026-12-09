import hashlib
import json
import os
import re
from contextlib import closing
from datetime import datetime

from install_manager import AGENT_KEY
from company_workspace import configured_tenant_id
from native_gateway import Gateway, GatewayError, access, http
from portal import ORIGIN, ROOT, db
from telegram_worker import events
from workspace import ACTIVE, VN, deadline

PORT = int(os.environ.get('FADA_GOCLAW_PORT','14621'))
LABELS = {'assigned': 'Giao việc hoặc cập nhật hạn',
          'reminder_2h': 'Còn tối đa 2 giờ', 'reminder_24h': 'Còn tối đa 24 giờ',
          'overdue': 'Đã quá hạn'}


def eligible_channels(root, port=PORT):
    token=access(root)
    tenant=configured_tenant_id()
    agents=http(port,token,'/v1/agents',tenant=tenant)['agents'] or []
    agent=next((a for a in agents if a.get('agent_key')==AGENT_KEY and
                (not tenant or a.get('tenant_id')==tenant)),None)
    if not agent:
        return None,[]
    channels=http(port,token,'/v1/channels/instances',tenant=tenant)['instances'] or []
    return agent,[ch for ch in channels if ch.get('channel_type')=='telegram' and ch.get('agent_id')==agent['id']
                  and ch.get('enabled') and (not tenant or ch.get('tenant_id')==tenant)]


def reminder_items(conn, now, chat):
    for row in conn.execute("""SELECT j.*,p.topic FROM jobs j JOIN projects p ON p.id=j.project_id
                              WHERE j.assignee NOT IN (SELECT email FROM locked_people)
                              ORDER BY j.due,j.id"""):
        variants = [(kind,version) for kind,version in events(row,now) if kind not in ('review','completed')]
        if now.weekday()<5 and now.hour>=9 and row['status'] in ACTIVE:
            try:
                if deadline(row['due']) <= now:
                    variants.append(('overdue',now.date().isoformat()))
            except ValueError:
                pass
        for kind,version in variants:
            name=hashlib.sha256(json.dumps((row['id'],kind,version,row['assignee'],chat)).encode()).hexdigest()
            yield name, row, kind


def plain(value, limit):
    # Keep task data on one line and prevent Markdown links or mentions.
    return re.sub(r'[][<>`*_~@\\]', '', ' '.join(value.split()))[:limit]


def message(row, kind, reference):
    return '\n'.join((
        f'Fada · {LABELS[kind]}',
        f'Công việc · {plain(row["title"], 130)}',
        f'Phụ trách · {plain(row["assignee"].split("@")[0], 64)}',
        f'Hạn nộp · {deadline(row["due"]):%d/%m/%Y %H:%M} (giờ Việt Nam)',
        f'{ORIGIN}/work/tasks/{row["id"]}',
        f'Mã đối soát · {reference}',
    ))


def pending_receipts(conn):
    return [dict(row) for row in conn.execute("""
        SELECT reference,job_id,channel,chat,topic,created FROM native_reminder_events
        WHERE state IN ('submitting','unconfirmed') AND reference IS NOT NULL
        ORDER BY created DESC,reference LIMIT 50
    """)]


def confirm(conn, reference, message_id, actor):
    if not re.fullmatch(r'[a-f0-9]{16}',reference) or not re.fullmatch(r'[1-9][0-9]{0,15}',message_id):
        return False
    return bool(conn.execute("""
        UPDATE native_reminder_events SET state='confirmed', message_id=?,
               confirmed_by=?, confirmed_at=unixepoch()
        WHERE reference=? AND state='unconfirmed'
          AND NOT EXISTS (SELECT 1 FROM native_reminder_events other
                          WHERE other.chat=native_reminder_events.chat AND other.message_id=?)
    """, (message_id,actor,reference,message_id)).rowcount)


def send_pending(conn, binding, now, gateway):
    # Gateway send acknowledges dispatch to its bus. Only a human checking Telegram
    # can confirm the delivered message. A committed claim survives any interruption.
    conn.execute("""UPDATE native_reminder_events SET state='unconfirmed'
                    WHERE state='submitting' AND created<=?""", (int(now.timestamp())-300,))
    conn.commit()
    chat,channel=binding['chat'],binding['channel']
    items=list(reminder_items(conn,now,chat))
    submitted=0
    for name,row,kind in items:
        reference,topic=name[:16],row['topic'] or 0
        text=message(row,kind,reference)
        recipient=f'{chat}:topic:{topic}' if topic else chat
        claimed=conn.execute("""
            INSERT INTO native_reminder_events
                (name,state,reference,job_id,channel,chat,topic,created)
            SELECT ?,'submitting',?,?,?,?,?,?
            WHERE EXISTS (
                SELECT 1 FROM jobs j JOIN projects p ON p.id=j.project_id
                JOIN native_reminder_target t ON t.id=1
                WHERE j.id=? AND j.status=? AND j.assignee=? AND j.due=?
                  AND j.schedule_version=? AND coalesce(p.topic,0)=?
                  AND t.channel=? AND t.chat=?
                  AND j.assignee NOT IN (SELECT email FROM locked_people)
            )
            ON CONFLICT DO NOTHING
        """,(name,reference,row['id'],channel,chat,topic,int(now.timestamp()),
             row['id'],row['status'],row['assignee'],row['due'],row['schedule_version'],topic,channel,chat))
        conn.commit()
        if not claimed.rowcount:
            continue
        try:
            gateway.call('send',{'channel':channel,'to':recipient,'message':text})
        except (OSError,GatewayError,ValueError):
            # The bus may already have accepted the message. Stop this batch for review.
            return
        finally:
            conn.execute("UPDATE native_reminder_events SET state='unconfirmed' WHERE name=?",(name,))
            conn.commit()
        submitted+=1
        if submitted>=15:
            break


def run(now):
    with closing(db()) as conn, conn:
        binding=conn.execute('SELECT channel,chat FROM native_reminder_target WHERE id=1').fetchone()
        if not binding:
            return
        agent,channels=eligible_channels(ROOT)
        if not agent or not any(ch['name']==binding['channel'] for ch in channels):
            return
        with Gateway(PORT,access(ROOT),'system',configured_tenant_id()).session() as master:
            send_pending(conn,binding,now,master)


if __name__=='__main__':
    import logging
    from native_tasks import sync
    try:
        sync(PORT)
    except (GatewayError,OSError,KeyError,ValueError):
        logging.warning('GoClaw task mirror unavailable; continuing Portal reminders')
    run(datetime.now(VN))
