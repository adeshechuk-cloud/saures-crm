"""Private staging backend behind a trusted loopback TLS reverse proxy."""
import argparse, os, re, socket, time, threading
from pathlib import Path
from urllib.parse import urlsplit
from http.server import ThreadingHTTPServer
import server

def canonical_host(host):
    if not isinstance(host,str) or not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::[0-9]{1,5})?',host):raise ValueError('Укажите DNS-имя в нижнем регистре и необязательный порт')
    p=urlsplit('https://'+host)
    if not p.hostname or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',x) for x in p.hostname.split('.')) or (p.port is not None and not 1<=p.port<=65535):raise ValueError('Некорректный адрес')
    return host

class OnlineHandler(server.Handler):
    def setup(self):
        super().setup();self.connection.settimeout(30)
    def dispatch(self):
        host=self.server.public_host
        server.require(self.client_address[0]=='127.0.0.1' and self.headers.get('Host')==host and self.headers.get('X-Forwarded-Proto')=='https',403,'Требуется защищённый прокси')
        if self.command!='GET':server.require(self.headers.get('Origin')=='https://'+host,403,'Недопустимый Origin')
        server.require(not self.headers.get('Transfer-Encoding'),400,'Некорректный способ передачи')
        if self.command!='GET':
            try:n=int(self.headers.get('Content-Length','0'))
            except ValueError:raise server.APIError(400,'Некорректный размер запроса')
            server.require(0<=n<=24*1024*1024,413,'Запрос слишком большой')
        return super().dispatch()
    def send(self,status,data,ctype='application/json; charset=utf-8',cookie=None):
        if cookie:cookie+='; Secure'
        return super().send(status,data,ctype,cookie)
    def log_message(self,fmt,*args):
        # Do not log paths, query strings, cookies or payloads.
        if server.sys.stderr is not None:print('online request',file=server.sys.stderr)

class OnlineServer(ThreadingHTTPServer):
    daemon_threads=True
    request_queue_size=32
    def __init__(self,address,host):
        self.public_host=canonical_host(host);self.slots=threading.BoundedSemaphore(32);super().__init__(address,OnlineHandler)
    def process_request(self,request,client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request);return
        try:super().process_request(request,client_address)
        except BaseException:self.slots.release();raise
    def process_request_thread(self,request,client_address):
        try:super().process_request_thread(request,client_address)
        finally:self.slots.release()

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--host',required=True);p.add_argument('--db',type=Path,required=True);p.add_argument('--port',type=int,default=8765);p.add_argument('--demo',action='store_true',help='Only for an isolated test network');a=p.parse_args()
    host=canonical_host(a.host);server.DB=a.db.resolve();pw=os.environ.get('SAURES_ADMIN_PASSWORD')
    if os.environ.get('SAURES_ADMIN_PASSWORD_FILE'):
        pw=Path(os.environ['SAURES_ADMIN_PASSWORD_FILE']).read_text(encoding='utf-8').rstrip('\r\n')
    if pw is not None and not 12<=len(pw)<=250:p.error('Пароль должен содержать 12–250 символов')
    server.init(a.demo,pw)
    with OnlineServer(('127.0.0.1',a.port),host) as httpd:
        print(f'Private staging backend: {httpd.server_port}; public origin https://{host}',flush=True);httpd.serve_forever()
if __name__=='__main__':main()
