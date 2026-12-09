import json
import os
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlsplit


def send_login(email, link, request_id, *, reset=False, invitation=False):
    key = os.environ.get('FADA_RESEND_KEY')
    if not key:
        config = Path.home() / 'mkstudio-website-staging/.env'
        key = next((line.partition('=')[2].strip().strip('"').strip("'")
                    for line in config.read_text().splitlines() if line.startswith('RESEND_API_KEY=')), '')
    if not key:
        raise ValueError('Missing email configuration')
    action = 'đặt lại mật khẩu Fada' if reset else 'đăng nhập Fada'
    subject = 'Lời mời vào hệ thống nội bộ Fada' if invitation else action.capitalize().replace('fada','Fada')
    expiry = '24 giờ' if invitation else '15 phút'
    code = urlsplit(link).fragment
    body = {'from':'Fada <hi@mkstudio.io.vn>', 'to':[email], 'subject':subject,
            'text':f'Mở link này để {action}. Link dùng một lần và hết hạn sau {expiry}.\n\n{link}'
                   f'\n\nNếu trang hỏi mã, dán mã sau vào ô mã:\n{code}\n\nFada'}
    request = Request('https://api.resend.com/emails', data=json.dumps(body).encode(),
                      headers={'Authorization':'Bearer '+key, 'Content-Type':'application/json',
                               'User-Agent':'FadaPortal/1.0', 'Idempotency-Key':('fada-reset-' if reset else 'fada-login-')+request_id})
    with urlopen(request, timeout=12) as response:
        response.read()
