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
    portal=14633 if stage else 14620
    current='    location ^~ /fada-ui/ {'
    start=source.index(current) if current in source else source.index('    location ~ ^/(teams|overview|chat|agents|sessions|assets|locales|')
    end=source.index('    location / {',start)
    source=source[:start]+f'''    location ^~ /fada-ui/ {{
        alias {static}/;
        limit_except GET {{ deny all; }}
    }}
    location ^~ /v1/fada/ {{
        limit_except GET {{ deny all; }}
        proxy_pass http://127.0.0.1:{portal};
    }}
    location ~ ^/(work|teams|overview|chat|agents|skills|channels|sessions|login|select-tenant|setup)(/|$) {{
        auth_request /_fada-auth;
        error_page 403 =302 /join;
        root {static};
        add_header Cache-Control "no-store";
        try_files /index.html =503;
    }}
    location ~ ^/(admin|cron|hooks|config|traces|events|usage|contacts|approvals|nodes|logs|providers|builtin-tools|cli-credentials|mcp|tts|storage|pending-messages|memory|vault|knowledge-graph|activity|api-keys|packages|backup-restore|import-export|webhooks|workstations)(/|$) {{
        auth_request /_lead-auth;
        root {static};
        add_header Cache-Control "no-store";
        try_files /index.html =503;
    }}
'''+source[end:]
    source=re.sub(r'^        sub_filter[^\n]*\n','',source,flags=re.M)
    if 'proxy_set_header X-Fada-UI-Release' not in source:
        source=source.replace('        proxy_set_header X-Fada-Client-IP $remote_addr;',
                              '        proxy_set_header X-Fada-Client-IP $remote_addr;\n'
                              '        proxy_set_header X-Fada-UI-Release native;')
    if stage:
        source=('worker_processes 1;\npid nginx.pid;\nerror_log staging-error.log;\n'
                'events {worker_connections 256;}\nhttp {include /etc/nginx/mime.types; access_log off;\n'
                +source+'\n}')
    return source


if __name__=='__main__':
    source,destination,static,mode=sys.argv[1:]
    Path(destination).write_text(render(Path(source).read_text(),static,mode=='stage'))
