// Optional "usability" scenario in pre-stage11-qa.cjs. Test isolated B01 only, never save the form.
const assert = require('node:assert/strict')
const axe = require('axe-core')

async function jsonPing(page) {
  const submissions = ['{"note":"Склад 🐱"}','{"note":"\\ud83d\\udc31"}','{"note":"\\ud800"}',
    '{"amount":1e309}','{"amount":NaN}','{','{}']
  const codes = await page.evaluate(async bodies => {
    const statuses = []
    for(const body of bodies) {
      const response = await fetch('/api/method/ping', {method:'POST',credentials:'omit',
        headers:{'Content-Type':'application/json'},body})
      if(response.ok && (await response.json()).message !== 'pong') throw Error('Invalid ping')
      statuses.push(response.status)
    }
    return statuses
  }, submissions)
  assert.deepEqual(codes,[200,200,417,417,417,417,200])
  console.log('JSON POST',codes.join(','))
}

async function measure(page, section) {
  const box = await page.evaluate(async section => {
    await document.fonts.ready
    const root = document.documentElement
    const panel = document.querySelector(section)
    const controls = Array.from(panel.querySelectorAll('input,select,textarea,button'))
      .filter(el => el.getClientRects().length && !el.closest('.sc-table-wrap'))
    const clipped = controls.filter(el => {
      const r = el.getBoundingClientRect()
      return r.left < -1 || r.right > root.clientWidth + 1
    })
    const overflow = root.scrollWidth <= root.clientWidth + 1 ? [] :
      [...document.body.querySelectorAll('*')].filter(el =>
        el.getBoundingClientRect().right > root.clientWidth + 1 && !el.closest('.sc-table-wrap'))
      .slice(0,12).map(el => [el.tagName, [...el.classList].filter(c=>/^[a-z-]+$/.test(c)),
        Math.ceil(el.getBoundingClientRect().right)])
    return {width:innerWidth, view:root.clientWidth, document:root.scrollWidth, overflow,
            controls:controls.length, clipped:clipped.map(el => el.id || el.name || el.tagName)}
  }, section)
  console.log('Layout', section, JSON.stringify(box))
  return box.document <= box.view + 1 && box.controls > 0 && !box.clipped.length
}

async function scan(page, label) {
  if (!await page.evaluate(() => !!window.axe)) await page.addScriptTag({content:axe.source})
  const res = await page.evaluate(async () => {
    const result = await window.axe.run(document, {runOnly: {type:'tag', values:[
      'wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']}})
    return {version:window.axe.version,passed:result.passes.length,manual:result.incomplete.length,
      failures:result.violations.map(r => [r.id,r.impact,r.nodes.length]),
      contrast:result.violations.filter(r => r.id === 'color-contrast').flatMap(r => r.nodes.map(n => {
        const {fgColor,bgColor,contrastRatio,expectedContrastRatio} = n.any[0]?.data || {}
        const target = n.target.map(sel => /^[a-zA-Z .:>_#-]+$/.test(sel) ? sel : '[omitted]')
        return {target,fgColor,bgColor,contrastRatio,expectedContrastRatio}
      }))}
  })
  console.log('Scan', label, JSON.stringify(res))
  return res.version === axe.version && res.passed > 0 &&
    !res.failures.some(r => ['critical','serious'].includes(r[1]))
}

async function tabTo(page, selector) {
  for(let i=0;i<=40;i++){
    if(await page.evaluate(sel => document.activeElement?.matches(sel),selector)) return i
    await page.keyboard.press('Tab')
  }
  throw Error('Tab did not reach '+selector)
}

async function states(page, tag) {
  const search = page.locator('#sc-q')
  const status = page.locator('#sc-list-status')
  await search.fill(tag+'-not-a-customer')
  await search.press('Enter')
  await status.filter({hasText:'Нет доступных записей'}).waitFor()
  assert.equal(await page.locator('#sc-rows tr').count(),0)
  assert.equal(await status.getAttribute('aria-live'),'polite')
  console.log('Empty result, zero rows, live region')
  const list = '**/api/method/saures_crm.counterparty.api.list_counterparties?*'
  const retry = status.getByRole('button',{name:'Повторить загрузку'})
  // Hold the previous GET until after the reset. Its late 401 must not redirect the new view.
  let resume
  const blocked = new Promise(resolve => {resume=resolve})
  let complete
  const late = new Promise(resolve => {complete=resolve})
  await page.route(list, async route => {
    await blocked
    await route.fulfill({status:401,json:{}})
    complete()
  },{times:1})
  try {
    await search.press('Enter')
    await page.locator('#sc-list-status.sc-loading').waitFor()
    const [reset] = await Promise.all([page.waitForResponse(list),page.locator('#sc-reset').click()])
    assert.equal(new URL(reset.url()).searchParams.get('page'),'1')
    await page.locator('#sc-rows tr').first().waitFor()
  } finally {
    resume()
  }
  await late
  await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))))
  assert.equal(new URL(page.url()).pathname,'/saures')
  assert.ok(await page.locator('#sc-rows tr').count())
  console.log('Reset page 1, delayed 401 from prior GET discarded')
  for (const code of [503,0,403,401]) {
    await page.route(list, route => {
      assert.equal(route.request().method(),'GET')
      return code ? route.fulfill({status:code,headers:{'X-Request-ID':'qa-e1-synthetic'},json:{}})
                  : route.abort('internetdisconnected')
    },{times:1})
    if (code === 401) {
      // Do not follow the fake loss of authentication into a real login.
      await page.route('**/login?*', route => route.fulfill({contentType:'text/html',body:'<title>QA</title>'}), {times:1})
      await search.press('Enter')
      await page.waitForURL('**/login?*',{timeout:6000})
      assert.equal(new URL(page.url()).search,'?redirect-to=%2Fsaures')
      console.log('Simulated GET 401, login with clean return route')
      break
    }
    await search.press('Enter')
    await page.locator('#sc-list-status.sc-error').waitFor()
    assert.ok(await page.getByRole('navigation',{name:'Разделы CRM'}).isVisible())
    const message = await status.innerText()
    if (code) assert.ok(message.includes('qa-e1-synthetic'))
    if (code === 403) {
      assert.match(message,/Недостаточно прав/)
    } else {
      if (code) assert.match(message,/503/)
      await retry.click()
      await page.locator('#sc-rows tr').first().waitFor()
    }
    console.log('Simulated GET',code || 'disconnected','navigation and message, retried', code !== 403)
  }
}

async function draft(page, tag) {
  await page.context().setOffline(true)
  try {
    await page.locator('#sc-offline').waitFor({timeout:5000})
  } finally {
    await page.context().setOffline(false)
  }
  await page.locator('#sc-offline').waitFor({state:'hidden'})
  let release
  const ready = new Promise(resolve => {release=resolve})
  await page.route('**/api/method/saures_crm.fields.list_fields?*', async route => {
    await ready
    return route.fulfill({status:401,json:{}})
  },{times:1})
  const field = page.locator('#sc-card input[name=display_name]')
  try {
    await page.locator('#sc-new').click()
    await field.fill(tag)
  } finally {
    release()
  }
  const login = page.locator('#sc-session a')
  await login.waitFor({timeout:6000})
  assert.equal(await login.getAttribute('target'),'_blank')
  assert.equal(new URL(await login.getAttribute('href'),page.url()).pathname,'/login')
  assert.equal(new URL(page.url()).pathname,'/saures')
  assert.equal(await field.inputValue(),tag)
  console.log('Offline state recovered, dirty form retained on simulated GET 401')
}

async function dialogFocus(page, users) {
  const modal = await users(page)
  assert.ok(await modal.evaluate(el => el.contains(document.activeElement)))
  await page.keyboard.press('Escape')
  await modal.waitFor({state:'hidden',timeout:8000})
  const restored = await page.getByText(/^(Настройки|Settings)$/i).first().evaluate(el =>
    document.activeElement !== document.body && document.activeElement.contains(el))
  console.log('Settings dialog, focused search, Escape closed, focus restored', restored)
  return restored
}

module.exports = async function usability(page, base, tag, users) {
  const failures = []
  if (users) {
    await jsonPing(page)
    try {
      if (!await dialogFocus(page, users)) failures.push('settings focus')
    } catch (error) {
      failures.push('settings keyboard '+error.name)
    }
  }
  for (const [width,height] of [[1440,960],[768,1024],[360,800]]) {
    await page.setViewportSize({width,height})
    await page.goto(base+'/saures')
    await page.locator('#sc-rows tr').first().waitFor()
    if (width === 1440) {
      await states(page, tag)
      await page.goto(base+'/saures')
      await page.locator('#sc-rows tr').first().waitFor()
    }
    if (!await measure(page,'#sc-list')) failures.push('list width '+width)
    if (!await scan(page,'list '+width)) failures.push('list axe '+width)
    const tabs = await tabTo(page,'#sc-new')
    await page.keyboard.press('Enter')
    const field = page.locator('#sc-card input[name=display_name]')
    await field.waitFor()
    await page.locator('#sc-card button[type=submit]:enabled').waitFor()
    const toName = await tabTo(page,'#sc-card input[name=display_name]')
    console.log('Keyboard',width,'tab count to Create, name',tabs,toName)
    if (!await measure(page,'#sc-card form')) failures.push('form width '+width)
    if (!await scan(page,'form '+width)) failures.push('form axe '+width)
    if (width === 360) {
      await page.locator('#sc-back').click()
      await page.locator('#sc-rows tr').first().waitFor()
      await draft(page, tag)
      const [dialog] = await Promise.all([
        page.waitForEvent('dialog'), page.locator('#sc-back').click()
      ])
      assert.equal(dialog.type(),'confirm')
      assert.equal(await field.inputValue(),tag)
      console.log('Dirty form warning, draft preserved after dismissal')
    }
  }
  assert.deepEqual(failures,[])
}

// Offline development check. The template and assets are real, the shell and endpoint responses are fixtures.
async function offline() {
  const fs = require('node:fs')
  const path = require('node:path')
  const root = path.resolve(__dirname,'../../SAURES-CRM-frappe/app/saures_crm/saures_crm')
  const source = fs.readFileSync(path.join(root,'www','saures.html'),'utf8')
  const template = source.replaceAll(/{%.+?%}/g,'').replaceAll(/{{.+?}}/g,'1')
  const html = '<!doctype html><html lang="ru"><head><title>QA</title></head><body><main>'+
    template+'</main></body></html>'
  const row = {name:'test',display_name:'Test',kind:'ИП',modified:'test'}
  for(const key of ['legal_name','inn','kpp','ogrn','city','phone','email','category','responsible',
    'website','legal_address','actual_address','source','description','primary_contact']) row[key]=null
  const base = 'https://qa.invalid'
  const browser = await require('playwright').chromium.launch({channel:'chrome',headless:true})
  try {
    const page = await browser.newPage({locale:'ru-RU',serviceWorkers:'block'})
    page.setDefaultTimeout(9000)
    page.on('dialog',dialog => dialog.dismiss())
    await page.context().routeWebSocket(/.*/, ws => ws.close())
    await page.context().route('**/*',route => {
      const url = new URL(route.request().url())
      const name = url.pathname
      if (url.origin !== base || route.request().method() !== 'GET') return route.abort()
      if (name === '/saures') return route.fulfill({contentType:'text/html; charset=utf-8',body:html})
      if (name.endsWith('.list_counterparties')) return route.fulfill({json:{message:{
        rows:url.searchParams.get('q')?[]:[row],categories:[],users:[],sources:[],next_page:null}}})
      if (name.endsWith('.list_fields')) return route.fulfill({json:{message:[]}})
      const asset = name.match(/^\/assets\/saures_crm\/((?:css|js|images)\/[a-z0-9-]+\.(?:js|css|svg))$/)
      return asset ? route.fulfill({path:path.join(root,'public',asset[1])}) : route.abort()
    })
    await module.exports(page,base,'test-customer')
  } finally {
    await browser.close()
  }
}
if (require.main === module) offline().catch(error => {
  console.error(error.stack.slice(0,750))
  process.exitCode=1
})
