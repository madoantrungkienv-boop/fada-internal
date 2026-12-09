import json
import re
import secrets
from contextlib import closing
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

def media_kind(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'photo', 'image/png', 'photo.png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'photo', 'image/jpeg', 'photo.jpg'
    if len(data) >= 12 and data[4:8] == b'ftyp':
        return 'video', 'video/mp4', 'video.mp4'
    raise ValueError('Unsupported file format')

def graph(config, path, form=None):
    if not re.fullmatch(r'v\d+\.\d+', config['version']):
        raise ValueError('Invalid Graph version')
    host = 'graph-video.facebook.com' if path.endswith('/videos') else 'graph.facebook.com'
    headers = {'Authorization':'Bearer '+config['token']}
    data = None
    if form is not None:
        form = dict(form)
        source = form.pop('source', None)
        if source is None:
            data = urlencode(form).encode()
        else:
            _, content_type, filename = media_kind(source)
            boundary = secrets.token_hex(24)
            parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
                     for name, value in form.items()]
            parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="source"; filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n'.encode(),
                      source, f'\r\n--{boundary}--\r\n'.encode()]
            headers['Content-Type'] = 'multipart/form-data; boundary=' + boundary
            data = b''.join(parts)
    req = Request('https://' + host + '/' + config['version'] + '/' + path, data=data, headers=headers)
    with urlopen(req, timeout=35) as response:
        return json.load(response)

def publish(database, job, config, request=graph, attachment=None, *, actor=None, approval=None):
    page = config['page_id']
    asset = attachment['id'] if attachment else ''
    kind = media_kind(attachment['data'])[0] if attachment else 'text'
    if not re.fullmatch(r'\d+', page):
        raise ValueError('Invalid Page ID')
    if 'requires_publish' in job.keys() and job['requires_publish']:
        if not approval or page!=approval['page_id'] or asset!=approval['asset_id'] or actor!=job['assignee']:
            raise ValueError('Publication differs from approval')
    if request(config, 'me?fields=id').get('id') != page:
        raise ValueError('Page token is not for the selected Page')
    with closing(database()) as c, c:
        required=job['requires_publish'] if 'requires_publish' in job.keys() else None
        guard=' AND requires_publish=?' if required is not None else ''
        params=(page,asset,kind,job['id'],job['revision'],job['draft'])
        if required is not None:
            params+=(required,)
        claimed = c.execute("""
          INSERT INTO facebook_receipts(job_id,revision,page_id,status,asset_id,kind)
          SELECT id,revision,?,'sending',?,? FROM jobs
          WHERE id=? AND revision=? AND status='Đã duyệt' AND draft=?
        """+guard+' ON CONFLICT(job_id,revision) DO NOTHING',params).rowcount
        prior = c.execute('SELECT * FROM facebook_receipts WHERE job_id=? AND revision=?',
                          (job['id'],job['revision'])).fetchone()
    if not prior or prior['page_id'] != page or prior['asset_id'] != asset:
        raise ValueError('Approval or selected Page has changed')
    post_id = prior['post_id']
    if claimed:
        # An ambiguous result leaves the claim in place to prevent duplicate publishing.
        route, form = {
            'text': ('feed', {'message':job['draft']}),
            'photo': ('photos', {'caption':job['draft'],'published':'true'}),
            'video': ('videos', {'description':job['draft'],'published':'true'}),
        }[kind]
        if attachment:
            form['source'] = attachment['data']
        accepted = request(config,page+'/'+route,form)
        post_id = accepted.get('post_id') or accepted.get('id') or accepted.get('video_id') or ''
        if not re.fullmatch(r'\d+(?:_\d+)?', post_id):
            raise ValueError('No confirmed post ID')
        with closing(database()) as c,c:
            c.execute("UPDATE facebook_receipts SET post_id=?,status='verifying' WHERE job_id=? AND revision=?",
                      (post_id,job['id'],job['revision']))
    if not post_id:
        raise ValueError('Previous publish result must be checked before retry')
    if kind == 'video':
        info = request(config,post_id+'?fields=permalink_url,status')
        status = info.get('status',{})
        confirmed = status.get('publishing_phase',{}).get('status') == 'complete'
    else:
        info = request(config,post_id+'?fields=permalink_url,is_published')
        confirmed = info.get('is_published') is True
    link = info.get('permalink_url','')
    if link.startswith('/') and not link.startswith('//'):
        link = 'https://www.facebook.com' + link
    url = urlsplit(link)
    if not confirmed or url.scheme != 'https' or url.hostname not in ('www.facebook.com','facebook.com'):
        raise ValueError('Publication has not been confirmed')
    with closing(database()) as c,c:
        c.execute("UPDATE facebook_receipts SET permalink=?,status='published' WHERE job_id=? AND revision=?",
                  (link,job['id'],job['revision']))
        changed=c.execute("UPDATE jobs SET status='Hoàn thành' WHERE id=? AND revision=? AND status='Đã duyệt'",
                          (job['id'],job['revision'])).rowcount
        if changed and actor:
            from workspace import record
            record(c,job['id'],actor,'Đã đăng Facebook',link)
    return link
