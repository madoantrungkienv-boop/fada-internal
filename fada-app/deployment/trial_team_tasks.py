"""Rehearse importing Portal work data into a disposable GoClaw database."""

import argparse
import base64
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
from uuid import UUID, uuid5


TABLES = {
    'projects': ('id',),
    'project_managers': ('project_id', 'email'),
    'jobs': ('id',),
    'job_workflows': ('job_id',),
    'job_checklist': ('job_id', 'step'),
    'attachments': ('id',),
    'job_history': ('id',),
    'task_drafts': ('job_id', 'email'),
    'ai_runs': ('id',),
    'task_ai_results': ('job_id', 'revision', 'mode', 'email', 'agent_id'),
    'task_ai_assignment_versions': ('job_id', 'revision', 'mode', 'email', 'agent_id'),
    'publication_approvals': ('job_id', 'revision'),
    'facebook_receipts': ('job_id', 'revision'),
    'native_reminder_target': ('id',),
    'native_reminder_events': ('name',),
    'telegram_receipts': ('event_key',),
}
STATUSES = {
    'Đã giao': 'pending', 'Đang làm': 'in_progress', 'Bị chặn': 'blocked',
    'Chờ duyệt': 'in_review', 'Cần sửa': 'in_progress',
    'Đã duyệt': 'completed', 'Hoàn thành': 'completed',
}
GUARD = """
DO $$ BEGIN
    IF current_database() !~ '^fada_task_trial_[a-z0-9]+$' THEN
        RAISE EXCEPTION 'A disposable fada_task_trial_* database is required';
    END IF;
END $$;
"""


def encode(value):
    if isinstance(value, bytes):
        return {'base64': base64.b64encode(value).decode('ascii')}
    return value


def snapshot(conn):
    if conn.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
        raise ValueError('Invalid Portal snapshot')
    names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    result = []
    for table, keys in TABLES.items():
        if table not in names and table == 'telegram_receipts':
            continue
        # Keep original attachment order for the legacy download ZIP.
        order = 'rowid' if table == 'attachments' else ','.join(keys)
        for position, row in enumerate(conn.execute(f'SELECT * FROM {table} ORDER BY {order}')):
            result.append({'relation': table, 'position': position,
                           'payload': {name: encode(row[name]) for name in row.keys()}})
    return result


def sql_json(value):
    # Hex quoting avoids SQL interpolation of data and psql directives.
    encoding = json.dumps(value, ensure_ascii=False, allow_nan=False).encode().hex()
    return f"convert_from(decode('{encoding}', 'hex'), 'UTF8')::jsonb"


def run_psql(command, sql):
    result = subprocess.run([*command, '-X', '-qAt', '-v', 'ON_ERROR_STOP=1'],
                            input=sql.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        # psql details can contain private content from the snapshot.
        raise RuntimeError('PostgreSQL trial failed. Inspect database diagnostics privately.')
    return result


def prepare(rows, tenant):
    for row in rows:
        if row['relation'] == 'projects':
            project = row['payload']['id']
            row['team'] = str(uuid5(tenant, f'fada-portal-project:{project}'))
        elif row['relation'] == 'jobs':
            job = row['payload']
            row['team'] = str(uuid5(tenant, f'fada-portal-project:{job["project_id"]}'))
            row['task'] = str(uuid5(tenant, f'fada-portal-job:{job["id"]}'))
            row['native_status'] = STATUSES[job['status']]
            row['user'] = 'fada-' + hashlib.sha256(job['assignee'].encode()).hexdigest()[:24]
    return rows


def imported_rows(command):
    result = run_psql(command, GUARD + """
        SELECT jsonb_build_object('relation', relation, 'position', position, 'payload', payload)
        FROM fada_task_trial.source_rows ORDER BY relation COLLATE "C", position;
    """)
    return [json.loads(line) for line in result.stdout.splitlines()]


def apply(command, rows, tenant):
    ddl = Path(__file__).with_name('trial_team_tasks.sql').read_text(encoding='utf-8')
    # Send one row at a time to stay within PostgreSQL's per-value limits.
    dataset = '\n'.join(f'INSERT INTO incoming VALUES ({sql_json(row)});' for row in rows)
    run_psql(command, 'BEGIN;\n' + GUARD + f"\nSET LOCAL fada.trial_tenant = '{tenant}';\n" +
             'CREATE TEMP TABLE incoming (row_data jsonb);\n' + dataset + '\n' + ddl + '\nCOMMIT;')
    expected = sorted((dict(relation=r['relation'], position=r['position'], payload=r['payload'])
                       for r in rows), key=lambda r: (r['relation'], r['position']))
    if imported_rows(command) != expected:
        raise RuntimeError('The PostgreSQL copy differs from the Portal snapshot')


def restore_trial(command, template, target):
    """Restore business data into a new SQLite file for the rollback rehearsal."""
    rows = imported_rows(command)
    target.touch(exist_ok=False, mode=0o600)
    with closing(sqlite3.connect(template.resolve().as_uri() + '?mode=ro', uri=True)) as source, \
            closing(sqlite3.connect(target)) as restore:
        source.backup(restore)
        with restore:
            for table in reversed(TABLES):
                if restore.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                                   (table,)).fetchone():
                    restore.execute(f'DELETE FROM {table}')
            for row in sorted(rows, key=lambda r: (list(TABLES).index(r['relation']), r['position'])):
                values = row['payload']
                columns = {column[1] for column in restore.execute('PRAGMA table_info(' + row['relation'] + ')')}
                if not values.keys() <= columns:
                    raise ValueError('Restore template does not match the source schema')
                fields = ','.join('"' + name.replace('"', '""') + '"' for name in values)
                placeholders = ','.join('?' for _ in values)
                restore.execute(f'INSERT INTO {row["relation"]}({fields}) VALUES ({placeholders})',
                                tuple(base64.b64decode(v['base64'], validate=True) if isinstance(v, dict)
                                      else v for v in values.values()))
        restore.row_factory = sqlite3.Row
        if sorted(snapshot(restore), key=lambda r: (r['relation'], r['position'])) != rows:
            raise RuntimeError('Restored SQLite rows differ from the PostgreSQL copy')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path, help='A consistent SQLite backup')
    parser.add_argument('--tenant', required=True, type=UUID)
    parser.add_argument('--restore', type=Path)
    parser.add_argument('psql', nargs=argparse.REMAINDER, help='-- followed by the psql command')
    args = parser.parse_args()
    command = args.psql[1:] if args.psql[:1] == ['--'] else args.psql
    if not command:
        parser.error('Pass a psql command for the disposable database')
    with closing(sqlite3.connect(args.source.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN')
        rows = prepare(snapshot(conn), args.tenant)
    apply(command, rows, args.tenant)
    if args.restore:
        restore_trial(command, args.source, args.restore)
    print(json.dumps({table: sum(r['relation'] == table for r in rows) for table in TABLES}))


if __name__ == '__main__':
    main()
