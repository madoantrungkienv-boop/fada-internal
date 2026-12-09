from datetime import datetime, timedelta, timezone
from access_policy import is_owner

VN = timezone(timedelta(hours=7))
ACTIVE = ('Đã giao', 'Đang làm', 'Cần sửa', 'Bị chặn')


def deadline(value):
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=VN) if parsed.tzinfo is None else parsed.astimezone(VN)


def migrate(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS projects (
          id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, topic INTEGER
        );
        INSERT OR IGNORE INTO projects (id,name) VALUES(1,'Fada');
        CREATE TABLE IF NOT EXISTS project_managers (
          project_id INTEGER NOT NULL, email TEXT NOT NULL, PRIMARY KEY(project_id,email)
        );
        CREATE TABLE IF NOT EXISTS locked_people (email TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS access_audit (
          id INTEGER PRIMARY KEY, actor TEXT NOT NULL, subject TEXT NOT NULL, action TEXT NOT NULL,
          before_value TEXT NOT NULL, after_value TEXT NOT NULL, created INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS job_history (
          id INTEGER PRIMARY KEY, job_id TEXT NOT NULL, actor TEXT NOT NULL,
          event TEXT NOT NULL, note TEXT NOT NULL, created INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS native_reminder_target (
          id INTEGER PRIMARY KEY CHECK(id=1), channel TEXT NOT NULL, chat TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS native_reminder_events (
          name TEXT PRIMARY KEY, state TEXT NOT NULL, cron_id TEXT
        );
        CREATE TABLE IF NOT EXISTS account_profiles (email TEXT PRIMARY KEY, display_name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS personal_ai_tenants (
          email TEXT PRIMARY KEY, gateway_user TEXT UNIQUE NOT NULL,
          tenant_id TEXT UNIQUE NOT NULL, slug TEXT UNIQUE NOT NULL,
          created INTEGER NOT NULL DEFAULT (unixepoch())
        );
        CREATE TABLE IF NOT EXISTS personal_ai_resources (
          email TEXT NOT NULL, tenant_id TEXT NOT NULL, provider TEXT NOT NULL,
          retired INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(email,provider)
        );
        CREATE TABLE IF NOT EXISTS personal_ai_credential_epochs (
          email TEXT PRIMARY KEY, epoch INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS company_provider_revocations (
          tenant_id TEXT NOT NULL, email TEXT NOT NULL, generation INTEGER NOT NULL,
          PRIMARY KEY(tenant_id,email)
        );
        CREATE TABLE IF NOT EXISTS company_chats (
          tenant_id TEXT NOT NULL, owner TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL,
          agent_id TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL,
          PRIMARY KEY(tenant_id,owner,id)
        );
        CREATE TABLE IF NOT EXISTS company_chat_turns (
          tenant_id TEXT NOT NULL, owner TEXT NOT NULL, chat_id TEXT NOT NULL, version INTEGER NOT NULL,
          message TEXT NOT NULL, answer TEXT NOT NULL, PRIMARY KEY(tenant_id,owner,chat_id,version)
        );
        CREATE TABLE IF NOT EXISTS company_knowledge (
          tenant_id TEXT NOT NULL, id TEXT NOT NULL, owner TEXT NOT NULL,
          kind TEXT NOT NULL CHECK(kind IN ('memory','vault')),
          scope TEXT NOT NULL CHECK(scope IN ('private','company','project')),
          project_id INTEGER, title TEXT NOT NULL, content TEXT NOT NULL, updated INTEGER NOT NULL,
          PRIMARY KEY(tenant_id,id),
          CHECK((scope='project')=(project_id IS NOT NULL)),
          CHECK(kind!='memory' OR scope='private')
        );
        CREATE INDEX IF NOT EXISTS company_knowledge_lookup ON company_knowledge(tenant_id,kind,scope,owner,project_id);
        CREATE TABLE IF NOT EXISTS personal_ai_usage (
          run_id TEXT PRIMARY KEY, email TEXT NOT NULL, tenant_id TEXT NOT NULL, provider TEXT NOT NULL,
          model TEXT NOT NULL, started INTEGER NOT NULL, finished INTEGER NOT NULL, tokens INTEGER
        );
        CREATE TABLE IF NOT EXISTS account_passwords (email TEXT PRIMARY KEY, salt BLOB NOT NULL, hash BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS password_attempts (email TEXT NOT NULL, address TEXT NOT NULL, attempted INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS task_drafts (
          job_id TEXT NOT NULL, email TEXT NOT NULL, content TEXT NOT NULL, PRIMARY KEY(job_id,email)
        );
        CREATE TABLE IF NOT EXISTS personal_agents (
          id TEXT PRIMARY KEY, email TEXT NOT NULL, name TEXT NOT NULL, instructions TEXT NOT NULL,
          last_output TEXT NOT NULL DEFAULT '', updated INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS personal_agents_email ON personal_agents(email,updated);
        CREATE TABLE IF NOT EXISTS personal_skills (
          id TEXT PRIMARY KEY, email TEXT NOT NULL, name TEXT NOT NULL, instructions TEXT NOT NULL, updated INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS project_ai_grants (
          project_id INTEGER NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('agent','skill')),
          item_id TEXT NOT NULL, owner_email TEXT NOT NULL,
          PRIMARY KEY(project_id,kind,item_id)
        );
        CREATE TABLE IF NOT EXISTS task_ai_results (
          job_id TEXT NOT NULL, revision INTEGER NOT NULL, mode TEXT NOT NULL, email TEXT NOT NULL,
          agent_id TEXT NOT NULL, skill_id TEXT, output TEXT NOT NULL, tokens INTEGER, updated INTEGER NOT NULL,
          PRIMARY KEY(job_id,revision,mode,email,agent_id)
        );
        CREATE TABLE IF NOT EXISTS task_ai_assignment_versions (
          job_id TEXT NOT NULL, revision INTEGER NOT NULL, mode TEXT NOT NULL, email TEXT NOT NULL,
          agent_id TEXT NOT NULL, assignment_version INTEGER NOT NULL,
          PRIMARY KEY(job_id,revision,mode,email,agent_id)
        );
        CREATE TABLE IF NOT EXISTS publication_approvals (
          job_id TEXT NOT NULL, revision INTEGER NOT NULL, page_id TEXT NOT NULL, asset_id TEXT NOT NULL,
          reviewed_by TEXT NOT NULL, approved_at INTEGER NOT NULL, PRIMARY KEY(job_id,revision)
        );
        CREATE TABLE IF NOT EXISTS personal_publication_channels (
          email TEXT PRIMARY KEY, page_id TEXT NOT NULL, label TEXT NOT NULL, version TEXT NOT NULL, credential BLOB NOT NULL
        );

        CREATE TABLE IF NOT EXISTS login_requests (email TEXT NOT NULL, requested INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS password_resets (
          digest TEXT PRIMARY KEY, email TEXT NOT NULL, expires INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ai_login_states (
          state TEXT PRIMARY KEY, email TEXT NOT NULL, session TEXT NOT NULL,
          verifier BLOB NOT NULL, expires INTEGER NOT NULL
        );
    """)
    db.execute('BEGIN IMMEDIATE')
    for table, columns in {
        'jobs': {'project_id':'INTEGER NOT NULL DEFAULT 1', 'priority':"TEXT NOT NULL DEFAULT 'Bình thường'",
                 'assignment_version':'INTEGER NOT NULL DEFAULT 0',
                 'schedule_version':'INTEGER NOT NULL DEFAULT 0', 'native_task_id':'TEXT', 'native_task_code':'TEXT', 'requires_publish':'INTEGER NOT NULL DEFAULT 0'},
        'projects': {'native_team_id':'TEXT'},
        'ai_connections': {'provider':"TEXT NOT NULL DEFAULT 'openai'",
                           'display_name':"TEXT NOT NULL DEFAULT 'Model cá nhân'"},
        'task_drafts': {'assignment_version':'INTEGER NOT NULL DEFAULT 0'},
        'ai_login_states': {'task_id':'TEXT'},
        'native_reminder_events': {'reference':'TEXT', 'job_id':'TEXT', 'channel':'TEXT',
                                   'chat':'TEXT', 'topic':'INTEGER', 'created':'INTEGER',
                                   'message_id':'INTEGER', 'confirmed_by':'TEXT', 'confirmed_at':'INTEGER'},
    }.items():
        existing = {row['name'] for row in db.execute(f'PRAGMA table_info({table})')}
        for column, definition in columns.items():
            if column not in existing:
                db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS native_reminder_reference ON native_reminder_events(reference)')
    db.commit()


def manages(db, person, project_id):
    return is_owner(person) or db.execute(
        'SELECT 1 FROM project_managers WHERE email=? AND project_id=?',
        (person['email'], project_id)).fetchone() is not None


def can_read(db, person, job):
    return job and (person['email'] == job['assignee'] or manages(db, person, job['project_id']))


def record(db, job_id, email, event, note=''):
    db.execute("INSERT INTO job_history(job_id,actor,event,note,created) VALUES(?,?,?,?,unixepoch())",
               (job_id, email, event, note))
