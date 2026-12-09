from pathlib import Path
import re
import sys


def render(source, static, stage=False):
    if stage:
        source=source.replace('127.0.0.1:14620','127.0.0.1:14633').replace('127.0.0.1:14621','127.0.0.1:14631')
        source=source.replace('"https://fada.mkstudio.io.vn"','"http://localhost:14632"')
        source=source[source.index('server {',source.index('server {')+1):]
        source=source.replace('listen 443 ssl;','listen 127.0.0.1:14632;')
        source=re.sub(r'^    ssl_certificate.*\n','',source,flags=re.M)
    if 'proxy_pass http://127.0.0.1:14620/staff-ws;' not in source and not stage:
        raise ValueError('Use the checked-in Fada session gateway template')
    if '$fada_port' in source or '127.0.0.1:14621' in source or '127.0.0.1:14631' in source:
        raise ValueError('Browser traffic must not route directly to GoClaw')
    source,n=re.subn(r'/var/www/fada-native\.[A-Za-z0-9]+',lambda _:static,source)
    if n!=3:
        raise ValueError('Unexpected SPA root configuration')
    if stage:
        source=('worker_processes 1;\npid nginx.pid;\nerror_log staging-error.log;\n'
                'events {worker_connections 256;}\nhttp {include /etc/nginx/mime.types; access_log off;\n'
                +source+'\n}')
    return source


if __name__=='__main__':
    source,destination,static,mode=sys.argv[1:]
    Path(destination).write_text(render(Path(source).read_text(),static,mode=='stage'))
