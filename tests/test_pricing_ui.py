"""Chromium exercises actual JS against real SQLite server using the test-only bridge."""
import os, unittest
import test_final_demo as base

class PricingUI(unittest.TestCase):
    setUpClass=classmethod(base.FinalDemo.setUpClass.__func__)
    tearDownClass=classmethod(base.FinalDemo.tearDownClass.__func__)
    login=base.FinalDemo.login
    def test_price_agreement_ui(self):
        page=self.login();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        ids=page.evaluate('''async()=>{
            const cl=await api('/clients','POST',{name:'Демо дилер ценовых колонок'});
            await api('/dealers','POST',{client_id:cl.id,status:'Активный'});
            const pr=await api('/products','POST',{name:'Демо контроллер для КП',sku:'DEMO-PRICING-UI',retail:100000,dealer:80000});
            const d=await api('/sales/deals','POST',{client_id:cl.id,title:'Демо договорные цены',next_action:'КП',next_due:'2030-01-01'});
            return {cid:cl.id,pid:pr.id,deal:d};
        }''')
        page.evaluate('(id)=>priceColumnsForm(id)',ids['pid']);page.locator('#modal [name=col2]').fill('750');page.locator('#save').click();page.locator('#modal [name=col2]').wait_for();page.wait_for_function("document.querySelector('#modal [name=col2]').value === '750' && !document.querySelector('#save').disabled")
        page.evaluate('(id)=>dealerPricing(id)',ids['cid']);page.locator('#modal [name=column_no]').select_option('2');page.locator('#save').click();page.get_by_text('Колонка 2',exact=True).last.wait_for();page.locator('#modal tr').filter(has_text='Демо контроллер для КП').wait_for()
        page.locator('#modal [name=override_product]').select_option(str(ids['pid']));page.get_by_role('button',name='Настроить индивидуальную цену').click();page.locator('#modal [name=price]').fill('650');page.locator('#save').click();page.locator('#modal tr').filter(has_text='Демо контроллер для КП').get_by_text('Индивидуальная',exact=True).wait_for()
        if os.environ.get('SAURES_PRICING_SCREENSHOT'):page.screenshot(path=os.environ['SAURES_PRICING_SCREENSHOT'],full_page=True)
        page.evaluate('(d)=>quoteForm(d)',ids['deal']);page.locator('#modal [name=tier]').select_option('contract');page.locator('#modal .record-section select').select_option(str(ids['pid']));self.assertTrue(page.locator('#modal .discount').is_disabled());page.locator('#modal .qty').fill('2');page.locator('#modal [name=valid_until]').fill('2030-01-01');page.locator('#save').click();page.get_by_text('Итого 1\u00a0300,00\u00a0₽',exact=True).wait_for();self.assertEqual(errors,[]);page.close()

if __name__=='__main__':unittest.main(verbosity=2)
