"""Check upstream connection reuse via the real Frappe entrypoint in a networkless container."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
import time

if (not __debug__ or os.getuid() == 0 or len(Path('/proc/net/route').read_text().splitlines()) != 1
        or any(int(p.read_text(), 16) & 1 for p in Path('/sys/class/net').glob('*/flags') if p.parent.name != 'lo')):
    raise RuntimeError('Use the non-root, networkless test container')

seen = []
class Probe(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_GET(self):
        seen.append((self.client_address[1], self.headers.get("Connection", "")))
        self.send_response(200)
        self.send_header('Content-Length', '2')
        self.end_headers()
        self.wfile.write(b'OK')


with ThreadingHTTPServer(('127.0.0.1', 0), Probe) as server:
    Thread(target=server.serve_forever, daemon=True).start()
    upstream = '127.0.0.1:%d' % server.server_port
    env = dict(os.environ, BACKEND=upstream, SOCKETIO=upstream,
               FRAPPE_SITE_NAME_HEADER='saures-test.localhost', NGINX_LISTEN_PORT='8080')
    proc = subprocess.Popen(['nginx-entrypoint.sh'], env=env, stdout=subprocess.DEVNULL)
    try:
        for attempt in range(60):
            conn = HTTPConnection('127.0.0.1', 8080, timeout=5)
            try:
                conn.connect()
                break
            except ConnectionRefusedError:
                assert proc.poll() is None
                time.sleep(.1)
        for delay in (0, .1, .2, 2.05):
            time.sleep(delay)
            conn.request("GET", "/api/method/ping")
            reply = conn.getresponse()
            assert reply.status == 200 and reply.read() == b'OK'
        conn.close()
        text = Path('/etc/nginx/conf.d/frappe.conf').read_text()
        assert 'proxy_set_header Connection "upgrade";' in text
        summary = dict(requests=len(seen), upstream_connections=len(set(p for p, _ in seen)),
                       connection=[header for _, header in seen], websocket_upgrade=True)
        print(json.dumps(summary))
        if sys.argv[1:] != ['--baseline']:
            assert len(seen) == summary['upstream_connections'] == 4
            assert all(header.lower() == 'close' for _, header in seen)
    finally:
        proc.terminate()
        proc.wait(timeout=15)
        server.shutdown()
