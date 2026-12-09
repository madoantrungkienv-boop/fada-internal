import re
import time


OWNER = 'owner'
LEAD = 'lead'
MEMBER = 'member'
ROLES = (OWNER, LEAD, MEMBER)


def is_owner(person):
    return person is not None and person['role'] == OWNER


def is_manager(person):
    return person is not None and person['role'] in (OWNER, LEAD)


def session_person(c, digest):
    return c.execute("""SELECT p.* FROM sessions s JOIN people p USING(email)
                        WHERE s.digest=? AND s.expires>? AND p.role IN ('owner','lead','member')
                        AND p.email NOT IN (SELECT email FROM locked_people)""",
                     (digest, int(time.time()))).fetchone()


def audit(c, actor, subject, action, before, after):
    c.execute("""INSERT INTO access_audit(actor,subject,action,before_value,after_value,created)
                 VALUES (?,?,?,?,?,unixepoch())""", (actor,subject,action,before,after))


def bootstrap(c, config):
    for email,role in [(config['lead'], LEAD), *((email,MEMBER) for email in config.get('admins',[]))]:
        c.execute('INSERT INTO people VALUES (?,?) ON CONFLICT(email) DO NOTHING',(email.strip().lower(),role))
    c.execute("UPDATE people SET role='member' WHERE role='admin'")
    if not c.execute("SELECT 1 FROM people WHERE role='owner'").fetchone():
        owners=config.get('owners',[config['lead']])
        if not isinstance(owners,list) or not owners:
            raise ValueError('Configure at least one bootstrap Owner')
        for address in owners:
            email=address.strip().lower()
            if not re.fullmatch(r'[^@\s]+@[^@\s]+',email):
                raise ValueError('Invalid bootstrap Owner address')
            row=c.execute('SELECT role FROM people WHERE email=?',(email,)).fetchone()
            c.execute("""INSERT INTO people VALUES (?,'owner')
                         ON CONFLICT(email) DO UPDATE SET role='owner'""",(email,))
            revoke_sessions(c,email)
            audit(c,'bootstrap',email,'owner_bootstrap',row['role'] if row else '',OWNER)
    if not active_owners(c):
        raise ValueError('Configure an active Owner before starting Fada')


def active_owners(c):
    return c.execute("""SELECT count(*) FROM people WHERE role='owner'
                         AND email NOT IN (SELECT email FROM locked_people)""").fetchone()[0]


def revoke_sessions(c,email):
    for table in ('sessions','invites','password_resets','ai_login_states'):
        c.execute(f'DELETE FROM {table} WHERE email=?',(email,))


def change_account_access(c, actor, subject, action):
    if not is_owner(actor):
        return 403
    row=c.execute("""SELECT role,email IN (SELECT email FROM locked_people) AS locked
                     FROM people WHERE email=?""",(subject,)).fetchone()
    if not row:
        return 404
    if action in ('lock','unlock'):
        locked=action=='lock'
        if subject==actor['email'] and locked or (locked and row['role']==OWNER and active_owners(c)<=1):
            return 409
        if bool(row['locked'])==locked:
            return 204
        if locked:
            c.execute('INSERT INTO locked_people VALUES (?)',(subject,))
        else:
            c.execute('DELETE FROM locked_people WHERE email=?',(subject,))
        before,after=('active','locked') if locked else ('locked','active')
    elif action in ('promote','demote'):
        if row['role']==OWNER:
            return 409
        before,after=row['role'],LEAD if action=='promote' else MEMBER
        if before==after:
            return 204
        c.execute('UPDATE people SET role=? WHERE email=?',(after,subject))
    else:
        return 400
    revoke_sessions(c,subject)
    audit(c,actor['email'],subject,action,before,after)
    return 204
