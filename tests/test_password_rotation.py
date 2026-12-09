import http.cookiejar,json,tempfile,unittest,urllib.request,urllib.error,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from desktop_core import local_server
import server,crm_v13

class PasswordRotation(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.ctx=local_server(Path(self.tmp.name),'demo');self.url=self.ctx.__enter__();self.addCleanup(self.ctx.__exit__,None,None,None)
    def session(self):
        op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));csrf=''
        def call(path,method='GET',data=None,with_csrf=True):
            nonlocal csrf
            req=urllib.request.Request(self.url+'api/v1/'+path,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json','X-CSRF-Token':csrf if with_csrf else ''},method=method)
            try:
                with op.open(req,timeout=10) as r:
                    d=json.load(r)
                    if isinstance(d,dict) and 'csrf' in d:csrf=d['csrf']
                    return r.status,d
            except urllib.error.HTTPError as e:
                with e:return e.code,json.load(e)
        return call
    def test_rate_limit_and_independent_login(self):
        a=self.session()
        for _ in range(8):self.assertEqual(a('auth/login','POST',{'login':'viewer','password':'wrong'})[0],401)
        self.assertEqual(a('auth/login','POST',{'login':'viewer','password':'DemoViewer!2026'})[0],429)
        self.assertEqual(a('auth/login','POST',{'login':'manager','password':'DemoManager!2026'})[0],200)
        self.assertEqual(a('auth/login','POST',{'login':'nonexistent','password':'wrong'})[0],401)
    def test_rate_limit_bounds_and_expiry(self):
        from unittest.mock import patch
        gate=crm_v13.LoginGate()
        with patch.object(crm_v13.time,'monotonic',return_value=100):
            keys=[gate.begin('local','user') for _ in range(4)]
            self.assertTrue(all(keys));self.assertIsNone(gate.begin('local','user'))
            for k in keys:gate.finish(k,True)
            for _ in range(4):gate.finish(gate.begin('local','user'),True)
            self.assertIsNone(gate.begin('local','USER'))
        with patch.object(crm_v13.time,'monotonic',return_value=161):
            k=gate.begin('local','user');self.assertIsNotNone(k);gate.finish(k,False)
            self.assertEqual(gate.inflight,0)
    def test_self_service_and_revocation(self):
        a,b,anon=self.session(),self.session(),self.session();old='DemoViewer!2026';new='NewViewer!2026-rotated';login={'login':'viewer','password':old};data={'password':old,'new_password':new}
        self.assertEqual(anon('security/password','POST',data)[0],401)
        for c in (a,b):self.assertEqual(c('auth/login','POST',login)[0],200)
        self.assertEqual(a('security/password','POST',data,False)[0],403)
        self.assertEqual(a('security/password','POST',dict(data,password='wrong'))[0],401)
        self.assertEqual(a('security/password','POST',dict(data,new_password='short'))[0],400)
        self.assertEqual(a('security/password','POST',dict(data,new_password=old))[0],400)
        self.assertEqual(a('security/password','POST',data)[0],200)
        for c in (a,b):self.assertEqual(c('auth/me')[0],401)
        self.assertEqual(anon('auth/login','POST',login)[0],401)
        self.assertEqual(anon('auth/login','POST',dict(login,password=new))[0],200)
        with server.connect() as db:
            audit=db.execute("SELECT detail FROM audit WHERE action='password_changed'").fetchone()[0]
            self.assertEqual(json.loads(audit),{});self.assertNotIn(new,audit)
    def test_mfa_required_and_recovery_consumed(self):
        a=self.session();old='DemoManager!2026';new='NewManager!2026-rotated';login={'login':'manager','password':old}
        self.assertEqual(a('auth/login','POST',login)[0],200)
        st,setup=a('security/mfa','POST',{'action':'begin','password':old});self.assertEqual(st,200)
        otp=crm_v13.totp(setup['secret'],int(time.time())//30)
        st,enabled=a('security/mfa','POST',{'action':'confirm','password':old,'otp':otp});self.assertEqual(st,200)
        codes=enabled['recovery_codes'];data={'password':old,'new_password':new}
        self.assertEqual(a('security/password','POST',data)[0],401)
        self.assertEqual(a('security/password','POST',dict(data,otp=codes[0]))[0],200)
        self.assertEqual(a('auth/login','POST',dict(login,password=new,otp=codes[0]))[0],401)
        self.assertEqual(a('auth/login','POST',dict(login,password=new,otp=codes[1]))[0],200)
        self.assertEqual(a('security/mfa')[1],{'enabled':True,'recovery_remaining':6})
if __name__=='__main__':unittest.main(verbosity=2)
