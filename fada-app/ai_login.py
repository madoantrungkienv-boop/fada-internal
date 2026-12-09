import base64
import hashlib
import json
import secrets
from urllib.parse import urlencode
from urllib.request import Request, urlopen

HOST = 'https://openrouter.ai'
API = HOST + '/api/v1'
DEFAULT_MODEL = 'openai/gpt-4.1-mini'


def authorize(origin, state):
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    callback = origin + '/ai/openrouter/callback?' + urlencode({'state': state})
    query = urlencode({'callback_url': callback, 'code_challenge': challenge, 'code_challenge_method': 'S256'})
    return HOST + '/auth?' + query, verifier


def exchange(code, verifier):
    request = Request(API + '/auth/keys', data=json.dumps({
        'code': code, 'code_verifier': verifier, 'code_challenge_method': 'S256',
    }).encode(), headers={'Content-Type': 'application/json'})
    with urlopen(request, timeout=12) as response:
        key = json.load(response)['key']
    if not isinstance(key, str) or not key.startswith('sk-or-'):
        raise ValueError('Unexpected credential')
    return key
