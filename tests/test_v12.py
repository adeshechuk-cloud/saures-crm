"""Online staging tests. Actual nginx TLS check when nginx and openssl are installed."""
import contextlib, http.client, json, os, shutil, socket, ssl, subprocess, sys, tempfile, time, unittest, urllib.request, urllib.error, http.cookiejar
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import online, server, maintenance
from deploy.render_nginx import render
from deploy.scheduled_backup import run as scheduled_backup

def free_port():
    with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]

def wait_for(port):
    for _ in range(100):
        try:
            with socket.create_connection(('127.0.0.1',port),timeout=.2):return
        except OSError:time.sleep(.1)
    raise RuntimeError(f'Port {port} did not start')

class Online(unittest.TestCase):
    def test_customer_portal_local_and_revocation(self):
        from desktop_core import local_server
        with tempfile.TemporaryDirectory() as td, local_server(Path(td),'demo') as url:
            def session():
                op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
                def call(path,method='GET',data=None,csrf=''):
                    req=urllib.request.Request(url+'api/v1/'+path,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json','X-CSRF-Token':csrf},method=method)
                    try:
                        with op.open(req,timeout=5) as r:return r.status,json.load(r)
                    except urllib.error.HTTPError as e:
                        with e:return e.code,json.load(e)
                return call
            a=session();s,adm=a('auth/login','POST',{'login':'admin','password':'DemoAdmin!2026'});self.assertEqual(s,200);csrf=adm['csrf']
            c1=session();c2=session()
            self.assertEqual(c1('customer/orders')[0],401)
            for i,c in enumerate((c1,c2),1):self.assertEqual(c('customer/login','POST',{'login':f'customer{i}','password':'DemoClient!2026'})[0],200)
            s,orders1=c1('customer/orders');self.assertEqual(s,200);self.assertTrue(orders1)
            s,orders2=c2('customer/orders');self.assertEqual(s,200);self.assertTrue(orders2);self.assertFalse({x['id'] for x in orders1}&{x['id'] for x in orders2});self.assertTrue(all('notes' not in x and 'owner_id' not in x for x in orders1))
            self.assertEqual(c1('clients')[0],401);self.assertEqual(c1('partner/requests')[0],401)
            self.assertEqual(c1('customer/orders?client_id=999')[1],orders1);self.assertEqual(c1('customer/orders','POST',{})[0],403)
            self.assertEqual(a('customer/orders')[0],401)
            accounts=a('admin/client-accounts')[1];self.assertEqual(len(accounts),2);self.assertTrue(all('password' not in x for x in accounts));aid=accounts[0]['id'];self.assertEqual(a('admin/client-accounts','POST',{'action':'disable','id':aid},csrf)[0],200);self.assertEqual(c1('customer/orders')[0],401)
            cid=accounts[0]['client_id'];s,new=a('admin/client-accounts','POST',{'action':'create','client_id':cid,'login':'custom-new','password':'LongTestPassword!2026'},csrf);self.assertEqual(s,200);self.assertEqual(c1('customer/login','POST',{'login':'custom-new','password':'LongTestPassword!2026'})[0],200)
            c1csrf=c1('customer/me')[1]['csrf'];self.assertEqual(c1('customer/logout','POST',{},c1csrf)[0],200);self.assertEqual(c1('customer/orders')[0],401)
            # Restore revokes all three kinds of sessions.
            arc=scheduled_backup(server.DB,Path(td)/'backups');target=Path(td)/'restored.sqlite3';maintenance.restore(arc,target,'demo')
            import sqlite3
            with contextlib.closing(sqlite3.connect(target)) as db:
                for name in ('sessions','partner_sessions','client_sessions'):self.assertEqual(db.execute('SELECT count(*) FROM '+name).fetchone()[0],0)

    def test_origin_host_validation(self):
        for host in ('bad host','bad/path','test:99999','-test','a..b','user@host'):
            with self.assertRaises(ValueError):online.canonical_host(host)
        self.assertEqual(online.canonical_host('crm.example.invalid:8443'),'crm.example.invalid:8443')
        with self.assertRaises(ValueError):render('8.8.8.8','localhost',8443,8765,'missing','missing')

    @unittest.skipUnless(os.name != 'nt' and shutil.which('nginx') and shutil.which('openssl'),'POSIX nginx/openssl unavailable')
    def test_real_https_proxy_multiuser(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);root.chmod(0o755);cert=root/'cert.pem';key=root/'key.pem';port=free_port();backend=free_port()
            while port==backend:backend=free_port()
            host=f'localhost:{port}';conf=root/'nginx.conf'
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=localhost','-addext','subjectAltName=DNS:localhost','-keyout',str(key),'-out',str(cert)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            conf.write_text(render('127.0.0.1','localhost',port,backend,cert,key));subprocess.run(['nginx','-t','-p',str(root)+'/', '-c',str(conf)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            backend_proc=subprocess.Popen([sys.executable,str(ROOT/'online.py'),'--host',host,'--port',str(backend),'--demo','--db',str(root/'staging.sqlite3')],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            n=None
            try:
                wait_for(backend);n=subprocess.Popen(['nginx','-p',str(root)+'/', '-c',str(conf),'-g','daemon off;'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);wait_for(port)
                ctx=ssl.create_default_context(cafile=str(cert));origin='https://'+host
                def raw(path,method='GET',data=None,headers=None):
                    con=http.client.HTTPSConnection('localhost',port,context=ctx,timeout=5);h={'Host':host,**(headers or {})}
                    if data is not None:h['Content-Type']='application/json'
                    try:
                        con.request(method,path,body=None if data is None else json.dumps(data),headers=h);r=con.getresponse();return r.status,dict(r.getheaders()),r.read()
                    finally:con.close()
                def login(route,login,pw):
                    s,h,b=raw('/api/v1/'+route+'/login','POST',{'login':login,'password':pw},{'Origin':origin});self.assertEqual(s,200,b);self.assertIn('Secure',h['Set-Cookie']);self.assertIn('HttpOnly',h['Set-Cookie']);self.assertIn('SameSite=Strict',h['Set-Cookie']);return h['Set-Cookie'].split(';')[0],json.loads(b)
                for p in ('/','/partner','/client','/manifest.webmanifest','/sw.js','/icon-192.png','/icon-512.png'):
                    s,h,b=raw(p);self.assertEqual(s,200,(p,b));self.assertEqual(h['Cache-Control'],'no-store')
                # Backend cannot be used directly without proxy headers.
                c=http.client.HTTPConnection('127.0.0.1',backend);c.request('GET','/api/v1/health');self.assertEqual(c.getresponse().status,403);c.close()
                self.assertEqual(raw('/api/v1/health',headers={'Host':'evil.invalid'})[0],403)
                self.assertEqual(raw('/api/v1/auth/login','POST',{'login':'admin','password':'DemoAdmin!2026'},{'Origin':'https://evil.invalid'})[0],403)
                admin,ad=login('auth','admin','DemoAdmin!2026');manager,md=login('auth','manager','DemoManager!2026');partner,_=login('partner','partner1','DemoPartner!2026');customer,_=login('customer','customer1','DemoClient!2026')
                h={'Cookie':admin,'Origin':origin,'X-CSRF-Token':ad['csrf']};s,_,body=raw('/api/v1/clients','POST',{'name':'Shared staging test'},h);self.assertEqual(s,201,body);cid=json.loads(body)['id']
                with ThreadPoolExecutor(max_workers=3) as pool:
                    results=list(pool.map(lambda x:raw('/api/v1/clients/'+str(cid),headers={'Cookie':x}),[admin,manager,manager]))
                self.assertEqual([s for s,_,_ in results],[200,404,404]);self.assertEqual(json.loads(results[0][2])['name'],'Shared staging test')
                self.assertEqual(raw('/api/v1/partner/requests',headers={'Cookie':partner})[0],200);self.assertEqual(raw('/api/v1/customer/orders',headers={'Cookie':customer})[0],200);self.assertEqual(raw('/api/v1/clients',headers={'Cookie':customer})[0],401);self.assertEqual(raw('/api/v1/auth/me',headers={'Cookie':manager})[0],200)
                self.assertEqual(raw('/api/v1/clients','POST',{'name':'Forbidden'}, {'Cookie':admin,'Origin':origin})[0],403)
                self.assertEqual(raw('/api/v1/auth/logout','POST',{},h)[0],200);self.assertEqual(raw('/api/v1/clients',headers={'Cookie':admin})[0],401)
                # Login throttling: proxy returns 429, not a backend credential response.
                statuses=[raw('/api/v1/auth/login','POST',{'login':'no-user','password':'wrong'},{'Origin':origin})[0] for _ in range(8)]
                self.assertIn(429,statuses)
            finally:
                if n is not None:n.terminate();n.wait(timeout=10)
                backend_proc.terminate();backend_proc.wait(timeout=10)

if __name__=='__main__':unittest.main(verbosity=2)
