import contextlib, http.cookiejar, json, tempfile, time, unittest, urllib.request, urllib.error, sys, hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import crm_v13, server, security_tools
from desktop_core import local_server
try:import cryptography
except ImportError:cryptography=None

class Security(unittest.TestCase):
    def test_totp_vector(self):
        self.assertEqual(crm_v13.totp('GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ',1),'287082')
        self.assertIsNone(crm_v13.match_step('GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ','287082',last=1,at=59))

    def test_mfa_sessions(self):
        with tempfile.TemporaryDirectory() as td,local_server(Path(td),'demo') as url:
            def session():
                op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));csrf=''
                def call(path,method='GET',data=None):
                    nonlocal csrf
                    req=urllib.request.Request(url+'api/v1/'+path,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json','X-CSRF-Token':csrf},method=method)
                    try:
                        with op.open(req,timeout=10) as r:
                            d=json.load(r)
                            if isinstance(d,dict) and 'csrf' in d:csrf=d['csrf']
                            return r.status,d
                    except urllib.error.HTTPError as e:
                        with e:return e.code,json.load(e)
                return call
            a,b,c=session(),session(),session();pw='DemoManager!2026';login={'login':'manager','password':pw}
            self.assertEqual(a('auth/login','POST',login)[0],200);self.assertEqual(b('auth/login','POST',login)[0],200)
            self.assertEqual(len(a('security/sessions')[1]),2)
            self.assertEqual(a('security/admin')[0],403)
            self.assertEqual(a('security/mfa','POST',{'action':'begin','password':'wrong'})[0],401)
            st,d=a('security/mfa','POST',{'action':'begin','password':pw});self.assertEqual(st,200);otp=crm_v13.totp(d['secret'],int(time.time())//30)
            st,d=a('security/mfa','POST',{'action':'confirm','password':pw,'otp':otp});self.assertEqual(st,200);codes=d['recovery_codes'];self.assertEqual(len(codes),8)
            self.assertEqual(b('auth/me')[0],401);self.assertEqual(c('auth/login','POST',login)[0],401);self.assertEqual(c('auth/login','POST',{**login,'otp':otp})[0],401)
            self.assertEqual(c('auth/login','POST',{**login,'otp':codes[0]})[0],200)
            self.assertEqual(b('auth/login','POST',{**login,'otp':codes[0]})[0],401)
            self.assertEqual(a('security/mfa')[1]['recovery_remaining'],7)
            # Five wrong factor attempts trigger persistent lockout.
            for i in range(4):self.assertEqual(b('auth/login','POST',{**login,'otp':'invalid'})[0],401)
            self.assertEqual(b('auth/login','POST',{**login,'otp':codes[2]})[0],429)
            with server.connect() as db:db.execute('UPDATE employee_mfa SET locked_until=? WHERE user_id=(SELECT id FROM users WHERE login=?)',(int(time.time())-1,'manager'))
            with server.connect() as db:secret=db.execute('SELECT secret FROM employee_mfa WHERE user_id=(SELECT id FROM users WHERE login=?)',('manager',)).fetchone()[0]
            fresh=crm_v13.totp(secret,int(time.time())//30+1)
            self.assertEqual(b('auth/login','POST',{**login,'otp':fresh})[0],200)
            self.assertEqual(c('auth/login','POST',{**login,'otp':fresh})[0],401)
            self.assertEqual(a('security/sessions','POST',{'action':'revoke_others'})[0],200);self.assertEqual(c('auth/me')[0],401)
            self.assertEqual(a('security/mfa','POST',{'action':'disable','password':pw,'otp':codes[1]})[0],200)
            self.assertEqual(b('auth/login','POST',login)[0],200)
            admin=session();self.assertEqual(admin('auth/login','POST',{'login':'admin','password':'DemoAdmin!2026'})[0],200)
            uid=next(x['id'] for x in admin('security/admin')[1] if x['login']=='manager')
            self.assertEqual(admin('security/admin','POST',{'user_id':uid})[0],200);self.assertEqual(b('auth/me')[0],401)

    @unittest.skipUnless(cryptography,'optional crypto dependency missing')
    def test_encrypted_backup(self):
        with tempfile.TemporaryDirectory() as td,local_server(Path(td),'demo'):
            p=Path(td);a=p/'backup.scrm';pw='long test password 2026';security_tools.encrypt_backup(server.DB,a,pw)
            self.assertTrue(a.read_bytes().startswith(security_tools.MAGIC));self.assertEqual(security_tools.encrypted_verify(a,pw)['mode'],'demo')
            with self.assertRaises(ValueError):security_tools.encrypted_verify(a,'incorrect password 2026')
            bad=p/'bad';bad.write_bytes(a.read_bytes()[:-1]+bytes([a.read_bytes()[-1]^1]));
            with self.assertRaises(ValueError):security_tools.encrypted_verify(bad,pw)
            out=p/'restored.sqlite3';security_tools.encrypted_restore(a,out,'demo',pw);self.assertTrue(out.exists())
            with self.assertRaises(FileExistsError):security_tools.encrypted_restore(a,out,'demo',pw)

    @unittest.skipUnless(cryptography,'optional crypto dependency missing')
    def test_signed_release(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
        with tempfile.TemporaryDirectory() as td:
            p=Path(td);artifact=p/'release.zip';artifact.write_bytes(b'demo');m=p/'manifest.json';sig=p/'sig';pub=p/'public.pem';k=Ed25519PrivateKey.generate();pub.write_bytes(k.public_key().public_bytes(Encoding.PEM,PublicFormat.SubjectPublicKeyInfo));m.write_text(json.dumps({'product':'SAURES CRM','version':'0.14.0','filename':artifact.name,'bytes':4,'sha256':hashlib.sha256(b'demo').hexdigest()}));sig.write_bytes(k.sign(m.read_bytes()));self.assertTrue(security_tools.verify_release(m,sig,pub,artifact,'0.13.0')['verified'])
            with self.assertRaises(ValueError):security_tools.verify_release(m,sig,pub,artifact,'0.14.0')
            artifact.write_bytes(b'evil');
            with self.assertRaises(ValueError):security_tools.verify_release(m,sig,pub,artifact,'0.13.0')
            sig.write_bytes(b'x'*64)
            with self.assertRaises(ValueError):security_tools.verify_release(m,sig,pub,artifact,'0.13.0')
