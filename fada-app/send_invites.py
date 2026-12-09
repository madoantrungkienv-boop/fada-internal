import json
import os
import secrets
import time
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import portal

def main():
    os.umask(0o077)
    config = Path.home() / 'mkstudio-website-staging/.env'
    key = next(line.partition('=')[2].strip().strip('"').strip("'") for line in config.read_text().splitlines()
               if line.startswith('RESEND_API_KEY='))
    if not key:
        raise SystemExit('Missing Resend key')
    portal.initialize()
    roles = json.loads((portal.ROOT / 'bootstrap-roles.json').read_text())
    for role, email in [('Lead', roles['lead']), *(('Admin', e) for e in roles['admins'])]:
        token = secrets.token_urlsafe(32)
        with closing(portal.db()) as c, c:
            if not c.execute('SELECT 1 FROM people WHERE email=? AND role=?', (email, role.lower())).fetchone():
                raise SystemExit('Role configuration mismatch')
            c.execute('INSERT INTO invites VALUES (?,?,?)', (portal.digest(token), email, int(time.time()) + 86400))
        link = portal.ORIGIN + '/join#' + token
        message = {
            'from': 'Fada <hi@mkstudio.io.vn>',
            'to': [email],
            'subject': 'Lời mời vào Fada — ' + role,
            'text': f'Bạn được mời vào bản thử nghiệm Fada với vai trò {role}.\n\n'
                    f'Mở link dưới đây và bấm Tiếp tục để đăng nhập. Link có hiệu lực 24 giờ và dùng một lần.\n\n{link}\n\nFada',
        }
        req = Request('https://api.resend.com/emails', data=json.dumps(message).encode(), headers={
            'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json', 'User-Agent': 'FadaPortal/1.0',
            'Idempotency-Key': 'fada-invite-' + portal.digest(token),
        })
        try:
            with urlopen(req, timeout=15) as res:
                receipt = json.load(res)
            print(role + ' accepted by Resend: ' + receipt['id'], flush=True)
        except HTTPError as error:
            try:
                detail = json.load(error)
                reason = detail.get('name', 'unknown') + ' ' + detail.get('message', '').replace(link, '[link]').replace(email, '[email]')
            except ValueError:
                reason = 'unknown'
            print(f'{role} rejected by Resend: HTTP {error.code} ({reason})', flush=True)
            raise SystemExit(1) from None
        except Exception as error:
            print(role + ' delivery could not be confirmed: ' + type(error).__name__, flush=True)
            raise SystemExit(1) from None

if __name__ == '__main__':
    main()


