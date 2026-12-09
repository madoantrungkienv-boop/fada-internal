import base64
import hashlib
import json
import os
import socket
import struct
import urllib.request
from contextlib import contextmanager
from pathlib import Path


def access(root):
    return next(line.partition('=')[2] for line in (root / '.env').read_text().splitlines()
                if line.startswith('FADA_GATEWAY_TOKEN='))


class Gateway:
    def __init__(self, port, token, user, tenant=None):
        self.port, self.token, self.user = port, token, user
        self.tenant=tenant
        self.sequence = 0

    @contextmanager
    def session(self):
        with socket.create_connection(('127.0.0.1', self.port), timeout=12) as sock:
            with sock.makefile('rb') as reader:
                self.sock, self.reader = sock, reader
                nonce = base64.b64encode(os.urandom(16)).decode()
                sock.sendall((f'GET /ws HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n'
                              f'Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n'
                              f'Sec-WebSocket-Key: {nonce}\r\n\r\n').encode())
                status = reader.readline(4096)
                if b' 101 ' not in status:
                    raise GatewayError('Handshake failed')
                while reader.readline(4096) not in (b'\r\n', b''):
                    pass
                params={'token':self.token, 'user_id':self.user, 'protocol':3}
                if self.tenant:
                    params['tenant_id']=self.tenant
                self.call('connect',params)
                yield self

    def write_frame(self, opcode, payload):
        size = len(payload)
        length = bytes([128+size]) if size<126 else b'\xfe'+struct.pack('!H',size) if size<=65535 else b'\xff'+struct.pack('!Q',size)
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[i%4] for i, byte in enumerate(payload))
        self.sock.sendall(bytes([128+opcode])+length+mask+masked)

    def receive(self):
        while True:
            header = self.reader.read(2)
            if len(header)!=2:
                raise GatewayError('Connection ended')
            opcode, size = header[0]&15, header[1]&127
            if size==126:
                size = struct.unpack('!H',self.reader.read(2))[0]
            elif size==127:
                size = struct.unpack('!Q',self.reader.read(8))[0]
            if size>4*1024*1024:
                raise GatewayError('Response too large')
            payload = self.reader.read(size)
            if opcode==9:
                self.write_frame(10,payload)
            elif opcode==1:
                return json.loads(payload)
            elif opcode==8:
                raise GatewayError('Gateway closed the connection')

    def call(self, method, params):
        self.sequence += 1
        request = {'type':'req','id':str(self.sequence),'method':method,'params':params}
        self.write_frame(1,json.dumps(request).encode())
        for _ in range(100):
            frame = self.receive()
            if frame.get('id') != request['id']:
                continue
            if not frame.get('ok'):
                error = frame.get('error') or {}
                raise GatewayError(f'{method}: {error.get("message","GoClaw rejected the action")}')
            return frame.get('payload') or {}
        raise GatewayError('No matching response')


def master(root, port=14621, tenant=None):
    return Gateway(port, access(root), 'system',tenant).session()


class GatewayError(RuntimeError):
    pass


def http(port, token, path, body=None, content_type='application/json', *, tenant=None):
    if body is not None and not isinstance(body, bytes):
        body = json.dumps(body).encode()
    headers={'Authorization':'Bearer '+token,'X-GoClaw-User-Id':'system','Content-Type':content_type}
    if tenant:
        headers['X-GoClaw-Tenant-Id']=tenant
    request = urllib.request.Request(f'http://127.0.0.1:{port}'+path,data=body,headers=headers)
    with urllib.request.urlopen(request,timeout=15) as result:
        return json.load(result)


def identity(email):
    return 'fada-' + hashlib.sha256(email.encode()).hexdigest()[:24]
