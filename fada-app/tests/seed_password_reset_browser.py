"""Seed a throwaway Owner for the browser regression against a fresh test directory."""

from contextlib import closing
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import portal

email = 'reset-owner@example.invalid'
assert not (portal.ROOT/'portal.sqlite3').exists()
(portal.ROOT/'bootstrap-roles.json').write_text(json.dumps({'lead':email,'owners':[email]}))
portal.initialize()
with closing(portal.db()) as c, c:
    portal.account_password.set_password(c,email,'Fada browser fixture old password')
    c.execute('INSERT INTO password_resets VALUES (?,?,?)',(portal.digest('A'*43),email,int(time.time())+900))
