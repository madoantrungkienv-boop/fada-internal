import json
import os
import re
import tempfile
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from personal_ai import cipher
from facebook_publish import graph

def settings_path(root, name):
    return root / (name + '-sealed.bin')

def load_settings(root, name):
    return json.loads(cipher(root).decrypt(settings_path(root, name).read_bytes()))

def save_settings(root, name, values):
    fd, temporary = tempfile.mkstemp(dir=root)
    try:
        with os.fdopen(fd, 'wb') as file:
            file.write(cipher(root).encrypt(json.dumps(values).encode()))
        os.replace(temporary, settings_path(root, name))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

def connect_facebook(token, page, version):
    if not re.fullmatch(r'\d{3,30}', page) or not re.fullmatch(r'v\d{1,3}\.\d{1,2}', version):
        raise ValueError('Invalid Page or Graph version')
    if not re.fullmatch(r'[A-Za-z0-9._-]{20,2048}', token):
        raise ValueError('Invalid Page token')
    config = {'token':token,'page_id':page,'version':version}
    identity = graph(config, 'me?fields=id,name')
    if identity.get('id') != page:
        raise ValueError('Page token mismatch')
    return {**config,'label':str(identity.get('name', page))}

def telegram(token, method, params):
    req = Request('https://api.telegram.org/bot'+token+'/'+method,
                  data=urlencode(params).encode())
    with urlopen(req, timeout=10) as res:
        payload = json.load(res)
    if not payload.get('ok'):
        raise ValueError('Telegram rejected connection')
    return payload['result']

def connect_telegram(token, chat, members):
    if not re.fullmatch(r'\d{4,20}:[A-Za-z0-9_-]{20,100}', token) or not re.fullmatch(r'-\d{4,20}', chat):
        raise ValueError('Invalid bot token or group ID')
    identity = telegram(token, 'getMe', {})
    group = telegram(token, 'getChat', {'chat_id':chat})
    if group.get('type') not in ('group','supergroup'):
        raise ValueError('Telegram group required')
    bot = telegram(token,'getChatMember',{'chat_id':chat,'user_id':identity['id']})
    if bot.get('status') not in ('member','administrator','creator'):
        raise ValueError('Bot is not in the group')
    if bot.get('status') == 'administrator':
        for user in members.values():
            member = telegram(token,'getChatMember',{'chat_id':chat,'user_id':user})
            if member.get('status') in ('left','kicked') or member.get('user',{}).get('is_bot'):
                raise ValueError('Invalid group member')
    return {'token':token,'chat_id':chat,'members':members,
            'label':str(group.get('title',chat)), 'bot':str(identity.get('username',''))}
