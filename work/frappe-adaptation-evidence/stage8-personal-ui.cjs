const assert = require('node:assert/strict')
const {chromium} = require('playwright')
const fs = require('node:fs')
const base = 'http://127.0.0.1:18821'
async function run() {
  const browser = await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking']})
  try {
    const ctx = await browser.newContext({baseURL:base,locale:'ru-RU',serviceWorkers:'block'})
    ctx.setDefaultTimeout(125000)
    await ctx.route('**/*',route=>new URL(route.request().url()).origin===base?route.continue():route.abort())
    await ctx.routeWebSocket(/^(?!ws:\/\/127\.0\.0\.1:18821\/)/,socket=>socket.close())
    const page = await ctx.newPage()
    const errors=[]
    page.on('pageerror',e=>errors.push(e.name))
    page.on('response',r=>{
      const path=new URL(r.url()).pathname
      if(r.status()>=400)errors.push([path,r.status()])
      if(path.includes('saures_crm.'))console.log(path.split('.').pop(),r.status())
    })
    const password=JSON.parse(fs.readFileSync(process.argv[2],'utf8')).password
    const login=await ctx.request.post('/api/method/login',{form:{usr:'Administrator',pwd:password},maxRedirects:0})
    assert(login.ok(),String(login.status()))
    await page.goto('/saures?tab=messengers',{waitUntil:'domcontentloaded'})
    const summary=page.getByText('Личный Telegram · имитатор',{exact:true})
    const button=s=>page.getByRole('button',{name:s,exact:true}).first()
    const show=async()=>{await summary.waitFor();if(!await page.locator('select[name=profile]').isVisible())await summary.click()}
    const reload=async action=>{
      await Promise.all([page.waitForEvent('domcontentloaded'),action()])
      await show()
    }
    const proof=async(value,label)=>{
      await page.locator('select[name=proof]').selectOption(value)
      await button(label).click()
    }
    await show()
    if(await button('Отозвать сессию').isVisible()){
      await reload(()=>button('Отозвать сессию').click())
    }
    if(await button('Отменить вход').isVisible())await button('Отменить вход').click()
    await button('Начать тестовый вход').click()
    await proof('11111','Подтвердить код')
    await page.getByText('Неверное подтверждение',{exact:true}).first().waitFor()
    await proof('00000','Подтвердить код')
    await button('Подтвердить 2FA').waitFor()
    await reload(()=>proof('demo-ok','Подтвердить 2FA'))
    await button('Выбрать рабочий диалог').click()
    const peer=page.locator('select[name=peer]')
    await peer.waitFor()
    assert.equal(await peer.locator('option').count(),3)
    await peer.selectOption('81')
    await page.locator('select[name=days]').selectOption('7')
    await button('Загрузить выбранную историю').click()
    await peer.waitFor({state:'detached'})
    await page.getByRole('link',{name:/Отдел закупок.*Тест 1/}).first().click()
    await page.getByText('Тест 81/5 <b>текст</b>',{exact:true}).first().waitFor()
    assert.equal(await page.locator('.sc-thread b').count(),0)
    if(process.argv.includes('--files')){
      const received=page.locator('.sc-thread article').filter({hasText:'in.txt'})
      const old=await received.count()
      const start='Включить автосинхронизацию новых сообщений'
      const stop='Остановить автосинхронизацию'
      await button(start).click()
      await button(stop).waitFor()
      console.log('Waiting for unattended delivery')
      await received.nth(old).waitFor({timeout:240000})
      const incoming=received.last()
      const downloadStarted=page.waitForEvent('download')
      await incoming.getByRole('button',{name:'Скачать'}).click()
      const download=await downloadStarted
      const bytes=fs.readFileSync(await download.path())
      assert.equal(download.suggestedFilename(),'in.txt')
      assert.equal(bytes.toString('base64'),JSON.parse(fs.readFileSync(process.argv[3],'utf8')).txt)
      await button(stop).click()
      await button(start).waitFor()
      await incoming.getByRole('button',{name:'Ответить'}).click()
      const name='personal-'+Date.now()+'.txt'
      await page.locator('.sc-messengers input[type=file]').setInputFiles({name,mimeType:'text/plain',buffer:bytes})
      await button('Отправить').click()
      const outgoing=page.locator('.sc-thread article').filter({hasText:name})
      await outgoing.getByText('Принято провайдером',{exact:false}).first().waitFor()
      const next=page.waitForEvent('download')
      await outgoing.getByRole('button',{name:'Скачать'}).click()
      assert.deepEqual(fs.readFileSync(await (await next).path()),bytes)
      console.log('PASS live update, TXT download, stop, reply attachment, private copy')
      await page.waitForTimeout(1100)
    }
    await button('Ответить').click()
    const body=page.getByLabel('Текст сообщения')
    const reply='Ответ имитатору '+Date.now()
    await body.fill(reply)
    await button('Отправить').click()
    await page.getByText(reply,{exact:true}).first().waitFor()
    await show()
    await reload(()=>button('Отозвать сессию').click())
    await button('Начать тестовый вход').waitFor()
    await page.getByRole('link',{name:/Отдел закупок.*Тест 1/}).first().click()
    await page.getByText(reply,{exact:true}).first().waitFor()
    assert(!await body.isVisible())
    assert.deepEqual(errors,[])
    console.log('PASS',browser.version(),'2FA, history, escaped text, reply, logout, retained thread')
  } finally {await browser.close()}
}
run().catch(e=>{console.error(e.message);process.exitCode=1})
