import io, base64, tempfile, sqlite3, sys, unittest, subprocess
from pathlib import Path
from test_api import Tests as BaseTests, ROOT

class V2(BaseTests):
 def test_360(self):
  a=self.admin();r=a('/clients','POST',{'name':'Контакт тест','country':'Казахстан','region':'Костанайская'})[1];p='/clients/'+str(r['id']);self.assertEqual(a(p+'/contacts','POST',{'name':'Демо Иван','position':'Инженер'})[0],201);self.assertEqual(a(p+'/interactions','POST',{'kind':'Письмо','subject':'Запрос КП'})[0],201);d=a(p+'/360')[1];self.assertEqual(d['client']['country'],'Казахстан');self.assertEqual(d['contacts'][0]['position'],'Инженер');self.assertEqual(d['interactions'][0]['subject'],'Запрос КП');v=self.session('viewer','DemoViewer!2026');self.assertEqual(v(p+'/contacts','POST',{'name':'Нет'})[0],403)
 def test_import_atomic(self):
  a=self.admin();n=a('/dashboard')[1]['clients'];data={'kind':'dealers','csv':'Наименование;Город;Вид работ;Скидка;Добавлен на сайт;Email\nТест импорт;Москва;Монтаж;3 колонка;Да;imp@example.invalid'};preview=a('/clients/import','POST',dict(data,mode='preview'))[1];self.assertEqual(len(preview['valid']),1);self.assertEqual(a('/dashboard')[1]['clients'],n);self.assertEqual(a('/clients/import','POST',dict(data,mode='commit'))[1]['count'],1);self.assertEqual(a('/dealers?q=imp%40example.invalid')[1][0]['on_site'],1);n=a('/dashboard')[1]['clients'];bad={'kind':'clients','mode':'commit','csv':'name;email\nGood;newgood@example.invalid\nDuplicate;imp@example.invalid'};self.assertEqual(a('/clients/import','POST',bad)[0],409);self.assertEqual(a('/dashboard')[1]['clients'],n)
 def test_merge(self):
  a=self.admin();s=a('/clients','POST',{'name':'Старый тест','email':'merge@example.invalid'})[1];t=a('/clients','POST',{'name':'Основной тест'})[1];p='/clients/'+str(s['id']);a(p+'/contacts','POST',{'name':'Контакт'});a('/tasks','POST',{'title':'Перенос','client_id':s['id']});a('/dealers','POST',{'client_id':s['id']});self.assertEqual(a('/clients/merge','POST',{'source_id':s['id'],'target_id':t['id']})[0],200);d=a('/clients/'+str(t['id'])+'/360')[1];self.assertEqual(d['client']['email'],'merge@example.invalid');self.assertEqual(len(d['contacts']),1);self.assertEqual(len(d['tasks']),1);self.assertTrue(d['dealer']);self.assertTrue(d['merge_history']);self.assertEqual(a(p)[0],404);self.assertEqual(a(p,'PATCH',{'city':'x'})[0],409);self.assertEqual(a('/clients?q='+str(s['id'])+'&page=1')[0],200)
 def test_merge_conflicts(self):
  a=self.admin();s=a('/clients','POST',{'name':'Разный ИНН 1','inn':'1234567890'})[1];t=a('/clients','POST',{'name':'Разный ИНН 2','inn':'1234567891'})[1];self.assertEqual(a('/clients/merge','POST',{'source_id':s['id'],'target_id':t['id']})[0],409)
 def test_users(self):
  a=self.admin();u=a('/users','POST',{'login':'new_manager','name':'Новый менеджер','role':'manager','password':'StrongPassword123'})[1];m=self.session('new_manager','StrongPassword123');self.assertEqual(m('/users','POST',{'name':'x'})[0],403);self.assertEqual(a('/users/'+str(u['id']),'PATCH',{'active':0})[0],200);self.assertEqual(m('/clients')[0],401);self.assertEqual(a('/users/1','PATCH',{'role':'viewer'})[0],409)
 def test_pagination(self):
  a=self.admin();d=a('/clients?page=1&size=10&sort=name')[1];self.assertEqual(len(d['items']),10);self.assertGreaterEqual(d['total'],80);self.assertEqual(len(a('/clients?page=2&size=10')[1]['items']),10)
 def test_xlsx(self):
  try:import openpyxl
  except ImportError:self.skipTest('openpyxl unavailable')
  w=openpyxl.Workbook();w.active.append(['name','email']);w.active.append(['Excel demo','xlsx@example.invalid']);b=io.BytesIO();w.save(b);a=self.admin();d=a('/clients/import','POST',{'kind':'clients','mode':'commit','xlsx':base64.b64encode(b.getvalue()).decode()});self.assertEqual(d[0],200);self.assertEqual(d[1]['count'],1)

class Migration(unittest.TestCase):
 def test_old_schema(self):
  sys.path.insert(0,str(ROOT));import server
  with tempfile.TemporaryDirectory() as td:
   old=server.DB;server.DB=Path(td)/'old.sqlite3'
   try:
    with server.connect() as c:
     c.executescript(server.SCHEMA);c.execute('INSERT INTO meta VALUES (?,?)',('mode','demo'));c.execute("INSERT INTO clients(name,kind,created,updated) VALUES('Старая карточка','Организация','old','old')")
    server.init(True);server.init(True)
    with server.connect() as c:
     r=server.row(c,'SELECT * FROM clients');self.assertEqual(r['name'],'Старая карточка');self.assertEqual(r['country'],'Россия');self.assertIsNone(r['merged_into']);self.assertEqual(c.execute('PRAGMA integrity_check').fetchone()[0],'ok')
   finally:server.DB=old
# Avoid re-running inherited v1 tests in this test module.
for name in list(vars(BaseTests)):
 if name.startswith('test_'):setattr(V2,name,None)
del BaseTests
