import unittest, urllib.request, urllib.error, http.cookiejar, json, io, wave, sys
from pathlib import Path
from test_api import Tests as Base
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import crm_v7
class Voice(unittest.TestCase):
 setUpClass=classmethod(Base.setUpClass.__func__)
 tearDownClass=classmethod(Base.tearDownClass.__func__)
 session=Base.session
 admin=Base.admin
 def new(self,a,tag,phone='',outcome='answered'):
  status,d=a('/calls','POST',{'external_id':tag,'phone':phone,'outcome':outcome});self.assertEqual(status,201,d);return '/calls/'+str(d['id']),d
 def analyze(self,a,p,t):
  self.assertEqual(a(p+'/transcript','POST',{'transcript':t})[0],200);s,d=a(p+'/analyze','POST',{});self.assertEqual(s,200,d);return d
 def test_full_cycle(self):
  a=self.admin();p,x=self.new(a,'voice-full','+79990001001');d=self.analyze(a,p,'Организация: Демо голос\nГород: Казань\nКлиент: Пришлите КП на R5\nСледующее действие: Подготовить КП\nСрок: 2030-01-02\nvoice@example.invalid');self.assertEqual(d['proposal']['kind'],'Сделка');self.assertEqual(d['proposal']['models'],['R5']);self.assertEqual(a(p+'/approve','POST',{'revision':0})[0],409);s,r=a(p+'/approve','POST',{'revision':d['revision'],'create_client':True});self.assertEqual(s,200,r);ids=r['result'];self.assertIn('deal_id',ids);self.assertEqual(len(r['drafts']),2);self.assertEqual(a(p+'/approve','POST',{})[1]['result'],ids);cl=a('/clients/'+str(r['client_id'])+'/360')[1];self.assertEqual(cl['client']['city'],'Казань');self.assertEqual(len(cl['interactions']),1);self.assertEqual(len(cl['tasks']),1);self.assertEqual(len(a('/calls?client_id='+str(r['client_id']))[1]),1);self.assertEqual(a(p+'/drafts','POST',{'channel':'email','subject':'Тема','body':'Проверенный текст'})[0],200);self.assertEqual(a(p+'/transcript','POST',{'transcript':'new'})[0],409)
 def test_dedup_and_permissions(self):
  a=self.admin();p,x=self.new(a,'voice-dedup','+79990001002');s,r=a('/calls','POST',{'external_id':'voice-dedup','phone':'89990001002'});self.assertEqual(s,200);self.assertEqual(r['id'],x['id']);self.assertEqual(a('/calls','POST',{'external_id':'voice-dedup','phone':'+79990001003'})[0],409);m=self.session('manager','DemoManager!2026');v=self.session('viewer','DemoViewer!2026');self.assertEqual(m(p)[0],404);self.assertEqual(v('/calls')[0],403);self.assertEqual(a(p+'/analyze','POST',{},False)[0],403)
 def test_existing_deal_and_missing_ai(self):
  a=self.admin();cl=a('/clients','POST',{'name':'Voice existing','phone':'+79990001004'})[1];deal=a('/sales/deals','POST',{'client_id':cl['id'],'title':'Existing','next_action':'First','next_due':'2030-01-01'})[1];p,x=self.new(a,'voice-existing','89990001004');self.assertEqual(x['client_id'],cl['id']);d=self.analyze(a,p,'Пришлите КП R1');self.assertEqual(a(p+'/analyze-ai','POST',{})[0],503);self.assertEqual(a(p+'/approve','POST',{'revision':d['revision']})[0],409);s,r=a(p+'/approve','POST',{'revision':d['revision'],'deal_id':deal['id']});self.assertEqual(s,200,r);self.assertEqual(r['result']['deal_id'],deal['id']);self.assertEqual(len(a('/sales/deals?client_id='+str(cl['id']))[1]),1)
 def test_missed_and_support(self):
  a=self.admin();cl=a('/clients','POST',{'name':'Voice support','phone':'+79990001005'})[1];p,x=self.new(a,'voice-missed','+79990001005','missed');d=a(p+'/analyze','POST',{})[1];s,r=a(p+'/approve','POST',{'revision':d['revision']});self.assertEqual(s,200,r);self.assertEqual(r['result']['kind'],'Пропущенный');self.assertNotIn('deal_id',r['result']);self.assertEqual(r['drafts'],[]);p,x=self.new(a,'voice-support','+79990001005');d=self.analyze(a,p,'Контроллер R1 не работает');s,r=a(p+'/approve','POST',{'revision':d['revision']});self.assertEqual(s,200,r);self.assertEqual(r['result']['kind'],'Поддержка');self.assertNotIn('lead_id',r['result'])
 def test_audio(self):
  op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()));login=urllib.request.Request(self.base+'/auth/login',data=json.dumps({'login':'admin','password':'DemoAdmin!2026'}).encode(),headers={'Content-Type':'application/json'});csrf=json.load(op.open(login))['csrf'];a=self.admin();p,x=self.new(a,'voice-audio');buf=io.BytesIO();w=wave.open(buf,'wb');w.setnchannels(1);w.setsampwidth(2);w.setframerate(8000);w.writeframes(b'\x00\x00'*800);w.close();b=buf.getvalue()
  def upload(data):
   req=urllib.request.Request(self.base+p+'/audio',data=data,headers={'X-CSRF-Token':csrf,'Content-Type':'application/octet-stream'},method='POST')
   try:return op.open(req).status
   except urllib.error.HTTPError as e:return e.code
  self.assertEqual(upload(b'bad'),400);self.assertEqual(upload(b),200);self.assertEqual(upload(b),200);self.assertEqual(op.open(self.base+p+'/audio').read(),b);self.assertEqual(a(p+'/speech','POST',{})[0],503);self.assertEqual(a(p)[1]['audio']['size'],len(b))
 def test_rules(self):
  d=crm_v7.rules({'transcript':'Здравствуйте, интересует R1','outcome':'answered'});self.assertEqual(d['kind'],'Лид');self.assertEqual(d['email'],'');self.assertIn('Предложенный',d['due_source'])
 def test_contextual_drafts_and_timestamps(self):
  d=crm_v7.rules({'transcript':'[0.0–1.2] Организация: Демо покупатель\n[1.2–3.0] Город: Казань\nПришлите КП на R5','outcome':'answered'});self.assertEqual(d['client_name'],'Демо покупатель');self.assertEqual(d['city'],'Казань');self.assertIn('предложение',d['message']);self.assertIn('комплектацию',d['email_body']);d=crm_v7.rules({'transcript':'Контроллер не работает','outcome':'answered'});self.assertIn('серийный номер',d['message']);self.assertEqual(crm_v7.rules({'transcript':'','outcome':'missed'})['message'],'')
 def test_installation(self):
  a=self.admin();cl=a('/clients','POST',{'name':'Voice install','phone':'+79990001006'})[1];p,x=self.new(a,'voice-install','+79990001006');d=self.analyze(a,p,'Нужен монтаж R1');s,r=a(p+'/approve','POST',{'revision':d['revision'],'address':'Демо адрес'});self.assertEqual(s,200,r);self.assertEqual(a('/dispatch/requests/'+str(r['result']['request_id']))[1]['address'],'Демо адрес')
