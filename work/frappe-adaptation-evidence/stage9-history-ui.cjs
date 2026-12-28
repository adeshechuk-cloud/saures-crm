// node stage9-history-ui.cjs with Playwright and Chrome. No site, accounts or network.
const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const path = require('node:path')
const fs = require('node:fs')
const root = path.resolve(__dirname, '../../SAURES-CRM-frappe/app/saures_crm/saures_crm')
const html = fs.readFileSync(path.join(root, 'www/saures.html'), 'utf8')
  .replace(/{%.*?%}/g, '').replace(/{{.*?}}/g, '1')
const fields = 'legal_name inn kpp ogrn city phone email category responsible website legal_address actual_address source description primary_contact'
const cp = { name: 'CP+1', display_name: 'Тест MAX', kind: 'ИП', modified: '2026-12-28',
  ...Object.fromEntries(fields.split(' ').map(field => [field, null])) }
const card = { counterparty: cp, limit: 50, contacts: [], leads: [], deals: [], tasks: [], comments: [],
  users: [], categories: [], sources: [], history: [] }
const max = { name: 'm', id: 'message:m', channel: 'MAX', dialog: 'd', event_type: 'message',
  stamp: '2026-12-28 12:03:00', employee: 'test@example.invalid', direction: 'in',
  summary: '<img src=x onerror=alert(1)>', deal: 'D+1' }
const call = { name: 'c', id: 'call:c', channel: 'call', event_type: 'call',
  stamp: '2026-12-28 12:02:00', audio: true, transcript: true, status: 'missed' }
const task = { name: '2', id: 'task:2', channel: 'crm', event_type: 'task', summary: 'Перезвонить',
  stamp: '2026-12-28 12:01:00', due_date: '2026-12-29 12:00:00' }

async function run() {
  const browser = await chromium.launch({ channel: 'chrome', headless: true })
  try {
    const page = await browser.newPage({ serviceWorkers: 'block', viewport: { width: 390, height: 844 } })
    page.setDefaultTimeout(8000)
    const errors = [], requests = []
    page.on('pageerror', error => errors.push(error.message))
    await page.route('**/*', async route => {
      const req = route.request(), url = new URL(req.url()), p = url.pathname
      if (url.origin !== 'http://127.0.0.1') return route.abort()
      if (p === '/saures') return route.fulfill({ body: html, contentType: 'text/html; charset=utf-8' })
      if (/^\/assets\/saures_crm\/(js\/(timeline|pipelines|messengers|counterparties)\.js|css\/(timeline|counterparties)\.css)$/.test(p))
        return route.fulfill({ path: root + '/public/' + p.slice('/assets/saures_crm/'.length) })
      if (!p.startsWith('/api/method/')) return route.abort()
      const rpc = p.split('.').at(-1)
      requests.push(rpc)
      const reply = message => route.fulfill({ json: { message } })
      if (rpc === 'dialogs') return reply([{ name: 'd', channel: 'MAX', account: 'a', cp: cp.name, title: 'Диалог MAX' }])
      if (rpc === 'accounts') return reply([{ name: 'a', channel: 'MAX' }])
      if (rpc === 'profiles') return reply([])
      if (rpc === 'thread') return reply([{...max, body: 'Текст MAX'}])
      if (rpc === 'get_counterparty' && url.searchParams.get('name') === cp.name) return reply(card)
      if (rpc === 'detail') return reply({ call: { saures_transcript: 'Текст разговора' } })
      if (rpc === 'interactions' && req.method() === 'POST') {
        const args = req.postDataJSON()
        if (args.name !== cp.name || args.doctype !== 'Saures Counterparty') errors.push('scope')
        if (args.search === 'denied') return route.fulfill({status: 403})
        if (args.cursor === 'older') return reply({events: [task], last_contact: max, next_task: task})
        if (args.channel === 'MAX' && args.search === 'test' && args.employee === max.employee &&
            args.event_type === 'message' && args.from_date === '2026-12-27' && args.to_date === '2026-12-29')
          return reply({events: [max], last_contact: max, next_task: task})
        return reply({events: [max, call], last_contact: max, next_task: task, next_cursor: 'older'})
      }
      errors.push(rpc)
      return route.abort()
    })
    await page.goto('http://127.0.0.1/saures?tab=messengers&dialog=d')
    await page.getByText('Текст MAX').waitFor()
    await page.getByRole('link', {name: cp.display_name}).click()
    await page.locator('[data-event="message:m"]').waitFor()
    assert.equal(new URL(page.url()).searchParams.get('counterparty'), cp.name)
    assert.equal(await page.locator('article img').count(), 0)
    assert.equal(await page.locator('article p').first().innerText(), max.summary)
    assert.equal(await page.locator('article a').last().getAttribute('href'), '/crm/call-logs/view/list?open=c')
    assert.equal(await page.getByText('Сделка D+1').getAttribute('href'), '/crm/deals/D%2B1')
    assert.equal(await page.locator('audio').getAttribute('preload'), 'none')
    assert.ok(!requests.includes('detail') && !requests.includes('audio'))
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    await page.getByText('Расшифровка', {exact: true}).click()
    await page.getByText('Текст разговора').waitFor()
    await page.locator('.sc-pagination:visible button').last().click()
    await page.locator('[data-event="task:2"]').waitFor()
    await page.locator('.sc-pagination:visible button').first().click()
    await page.locator('[data-event="call:c"]').waitFor()
    const form = page.locator('#sc-card form')
    await form.locator('[name=channel]').selectOption('MAX')
    await form.locator('[name=event_type]').selectOption('message')
    for (const [name,value] of Object.entries({search:'test',employee:max.employee,from_date:'2026-12-27',to_date:'2026-12-29'}))
      await form.locator('[name='+name+']').fill(value)
    await form.getByText('Найти').click()
    await page.locator('[data-event="message:m"]').waitFor()
    assert.equal(await page.locator('article').count(), 1)
    await form.locator('[name=search]').fill('denied')
    await form.getByText('Найти').click()
    await page.getByText('История недоступна.',{exact:false}).waitFor()
    assert.equal(await page.locator('article, #sc-card .sc-fields dd a, #sc-card .sc-pagination button').count(), 0)
    assert.deepEqual(errors, [])
    console.log('PASS synthetic UI: MAX → card, mobile, safe text, lazy media, links, pagination, filters, denied')
  } finally { await browser.close() }
}
run().catch(error => { console.error(error); process.exitCode = 1 })
