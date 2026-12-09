"""Exercise the new pages in Chromium with the existing HTTP test bridge."""
import os, unittest
import test_final_demo as base

class ProjectUI(unittest.TestCase):
    setUpClass=classmethod(base.FinalDemo.setUpClass.__func__)
    tearDownClass=classmethod(base.FinalDemo.tearDownClass.__func__)
    login=base.FinalDemo.login
    def test_projects_report_and_batch(self):
        page=self.login();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        ids=page.evaluate('''async()=>{
            const c=await api('/clients','POST',{name:'Демо ЖКХ проект UI'});
            const d=await api('/sales/deals','POST',{client_id:c.id,title:'Демо сделка проекта UI',pipeline:'ЖКХ',next_action:'Подготовить КП',next_due:'2030-01-01'});
            return {cid:c.id,did:d.id};
        }''')
        page.locator('#nav').get_by_role('button',name='Проекты',exact=False).click()
        page.get_by_role('button',name='Новый проект',exact=True).click()
        page.locator('#modal [name=client_id]').select_option(str(ids['cid']))
        page.locator('#modal [name=title]').fill('Демо диспетчеризация ЖКХ')
        page.locator('#modal [name=direction]').select_option('ЖКХ')
        page.locator('#modal [name=sites]').fill('12');page.locator('#modal [name=target_date]').fill('2030-02-01');page.locator('#save').click()
        page.locator('#modal [name=deal_id]').wait_for();page.locator('#modal [name=deal_id]').select_option(str(ids['did']));page.get_by_role('button',name='Связать',exact=True).click();page.locator('#modal').get_by_role('button',name='Демо сделка проекта UI').wait_for()
        if os.environ.get('SAURES_PROJECT_SCREENSHOT'):page.screenshot(path=os.environ['SAURES_PROJECT_SCREENSHOT'],full_page=True)
        page.locator('#close-modal').click();page.locator('#nav').get_by_role('button',name='Отчёт по продажам').click();page.get_by_role('heading',name='Отчёт по продажам',exact=True).wait_for();page.get_by_role('heading',name='Сделки по направлениям и стадиям').wait_for()
        self.assertEqual(page.get_by_role('button',name='CSV',exact=True).count(),3)
        if os.environ.get('SAURES_REPORT_SCREENSHOT'):page.screenshot(path=os.environ['SAURES_REPORT_SCREENSHOT'],full_page=True)
        # Seed one due deal with no task in this isolated test DB.
        import sqlite3, contextlib
        from pathlib import Path
        with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'demo.sqlite3')) as c,c:
            did=c.execute("INSERT INTO deals(client_id,owner_id,title,pipeline,stage,need,next_action,next_due,created,updated) VALUES(?,1,'Контроль пакет UI','B2B','Переговоры','','Уточнить проект','2018-01-01','2018-01-01','2018-01-01')",(ids['cid'],)).lastrowid
        page.locator('#nav').get_by_role('button',name='Контроль сроков').click();page.locator('.card').filter(has_text='Контрольные даты сделок').get_by_role('button',name='Открыть').click();row=page.locator('tr').filter(has_text='Контроль пакет UI');row.wait_for();page.get_by_role('button',name='Создать задачи по первым',exact=False).click();row.get_by_text('Задача №',exact=False).wait_for();self.assertEqual(errors,[]);page.close()
        with contextlib.closing(sqlite3.connect(Path(self.temp.name)/'demo.sqlite3')) as c:self.assertEqual(c.execute('SELECT count(*) FROM deal_tasks WHERE deal_id=?',(did,)).fetchone()[0],1)

if __name__=='__main__':unittest.main(verbosity=2)
