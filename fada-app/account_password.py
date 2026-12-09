import hashlib
import hmac
import secrets
import threading
import time

_LIMIT = threading.BoundedSemaphore(2)
_DUMMY_SALT = bytes.fromhex('8d8bb8b9daf4524d2daa5faf62fedb85')


def derive(password, salt):
    value=password.encode('utf-8')
    if len(value)>512:
        raise ValueError('Password too long')
    if not _LIMIT.acquire(timeout=3):
        raise RuntimeError('Password service busy')
    try:
        return hashlib.scrypt(value,salt=salt,n=2**17,r=8,p=1,dklen=32,maxmem=160*1024**2)
    finally:
        _LIMIT.release()


def verify(password, row):
    salt=row['salt'] if row else _DUMMY_SALT
    expected=row['hash'] if row else bytes(32)
    return hmac.compare_digest(derive(password,salt),expected) and row is not None


def set_password(connection, email, password):
    salt=secrets.token_bytes(16)
    value=derive(password,salt)
    connection.execute("""INSERT INTO account_passwords VALUES (?,?,?) ON CONFLICT(email)
                          DO UPDATE SET salt=excluded.salt,hash=excluded.hash""",(email,salt,value))


def permit(connection, email, address):
    now=int(time.time())
    connection.execute('BEGIN IMMEDIATE')
    connection.execute('DELETE FROM password_attempts WHERE attempted<?',(now-900,))
    per_email=connection.execute('SELECT count(*) FROM password_attempts WHERE email=?',(email,)).fetchone()[0]
    per_address=connection.execute('SELECT count(*) FROM password_attempts WHERE address=?',(address,)).fetchone()[0]
    allowed=per_email<6 and per_address<30
    if allowed:
        connection.execute('INSERT INTO password_attempts VALUES (?,?,?)',(email,address,now))
    connection.commit()
    return allowed
