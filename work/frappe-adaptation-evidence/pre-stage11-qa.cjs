// Run on a disposable b01-<iid> only. Requires Node, Playwright, Chrome and Docker Desktop.
// node pre-stage11-qa.cjs <B01 directory> <expected image ID> <private run file> [test...]
const { chromium } = require('playwright')
const fs = require('node:fs')
const { randomBytes, createHash, X509Certificate } = require('node:crypto')
const { spawnSync } = require('node:child_process')
const assert = require('node:assert/strict')
const https = require('node:https')
const [folder, image, runFile, ...tests] = process.argv.slice(2)
const base = 'https://127.0.0.1:18811'
const read = name => fs.readFileSync(folder + '/' + name, 'utf8').trim()
const owner = JSON.parse(read('owner.json'))
assert.match(image, /^sha256:[a-f0-9]{64}$/)
assert.match(owner.project, /^saures-frappe-[a-f0-9]{12}$/)
assert.equal(owner.kind, 'b01')
assert.equal(owner.image_id, image)
const cert = read('server.crt')
const key = new X509Certificate(cert).publicKey.export({type: 'spki', format: 'der'})
const fingerprint = createHash('sha256').update(key).digest('base64')
const role = 'System Manager'
const history = 'saures_crm.counterparty.api.interactions'
const admin = 'Administrator'
const docker = (args, input) => {
  const result = spawnSync('docker', args, {input, encoding:'utf8', timeout:180000})
  if (result.status !== 0) {
    console.error(result.stderr.split('\n').filter(x => x.startsWith('  File ')).slice(-14))
    throw Error('B01 Docker operation failed ' + result.status)
  }
  return result.stdout
}
function seed() {
  const backend = owner.project + '-backend-1'
  assert.equal(docker(['inspect', backend, '--format', '{{.Image}}']).trim(), image)
  assert.equal(docker(['port', owner.project + '-frontend-1', '8080']).trim(), '127.0.0.1:18811')
  if (fs.existsSync(runFile)) {
    assert.equal(fs.statSync(runFile).mode & 0o077, 0)
    const stored = JSON.parse(fs.readFileSync(runFile, 'utf8'))
    assert.equal(stored.project, owner.project)
    return stored
  }
  assert.ok(!tests.some(t=>['restart','invitePending','restoredFiles','cursorAccess'].includes(t)),
            'Use the original private run file')
  const tag = 'qa11' + randomBytes(4).toString('hex'), password = randomBytes(24).toString('hex')
  const script = 'tag="' + tag + '"\npassword="' + password + '"\n' +
    fs.readFileSync(__dirname + '/pre-stage11-fixtures.py', 'utf8')
  const out = docker(['exec','-i','-w','/home/frappe/frappe-bench',backend,'env/bin/python','-B','-'],script)
  const data = JSON.parse(out.split('\n').find(line => line.startsWith('QA11 ')).slice(5))
  const state = {...data, password, project:owner.project}
  fs.writeFileSync(runFile, JSON.stringify(state), {flag:'wx', mode:0o600})
  return state
}

function probe() {
  return new Promise((resolve,reject) => {
    https.get(base + '/api/method/ping',{ca:cert, timeout:90000}, res => {
      let s=''
      res.on('data', x => {s+=x})
      res.on('end', () => res.statusCode === 200 && JSON.parse(s).message === 'pong' ? resolve() : reject(Error('B01 ping')))
    }).on('error',reject).on('timeout',function(){this.destroy()})
  })
}

let browser, data
const cpScope = () => ({doctype: 'Saures Counterparty', name:data.cp})
async function signIn(employee=false, revoked=false) {
  const context = await browser.newContext({locale:'ru-RU', viewport:{width:1460,height:960},
                                             serviceWorkers:'block'})
  await context.route('**/*', r => new URL(r.request().url()).origin === base ? r.continue() : r.abort())
  await context.routeWebSocket(/^wss?:\/\/(?!127\.0\.0\.1:18811\/)/, socket => socket.close())
  const page = await context.newPage()
  page.setDefaultTimeout(65000)
  page.setDefaultNavigationTimeout(90000)
  page.on('pageerror', x => console.log('pageerror', x.name))
  page.on('response', r => {
    if (r.status() >= 400) console.log('HTTP', r.status(), new URL(r.url()).pathname)
  })
  page.on('dialog', d => /^Подтвердить связь/.test(d.message()) ? d.accept() : d.dismiss())
  await page.goto(base + '/api/method/ping')
  const ok = await page.evaluate(async ([usr,pwd]) => {
    const r = await fetch('/api/method/login', {method:'POST',body:new URLSearchParams({usr,pwd})})
    return r.ok && (await r.json()).message
  },employee ? [data.employee, data.password] : [admin, read('admin')])
  assert.equal(ok, revoked ? 'No App' : 'Logged In', 'login')
  const entry = await page.goto(base + '/saures', {waitUntil:'domcontentloaded'})
  if (revoked) {
    assert.equal(entry.status(),403,'Registry after CRM role removal')
    const identity = await page.evaluate(async () =>
      (await (await fetch('/api/method/frappe.auth.get_logged_user')).json()).message)
    assert.equal(identity,data.employee)
  }
  return page
}

async function rpc(page, method, args={}) {
  return page.evaluate(async ([method,args]) => {
    let csrf = document.querySelector('[data-csrf]')?.dataset.csrf
    if(!csrf){
      const html=await (await fetch('/saures')).text()
      csrf=new DOMParser().parseFromString(html,'text/html').querySelector('[data-csrf]')?.dataset.csrf
    }
    const r = await fetch('/api/method/'+method,{method:'POST',headers:{
      'X-Frappe-CSRF-Token':csrf || '', 'Content-Type':'application/json'
    },body:JSON.stringify(args)})
    return {status:r.status,message:r.ok ? (await r.json()).message : null}
  },[method,args])
}
async function call(page, method, args) {
  const response = await rpc(page,method,args)
  assert.equal(response.status,200, method+' HTTP '+response.status)
  return response.message
}
const feed = (page, filters={}) => call(page,history,{...cpScope(),...filters})
const text = (page, name) => page.getByText(name,{exact:true}).first()
const button = (page, name) => page.getByRole('button',{name, exact:true}).first()

// Mixed timestamp precision means a newly added event can sort onto page two.
async function locateEvent(page, target) {
  const card = page.locator('#sc-card .sc-timeline')
  await text(card,'Страница 1').waitFor()
  if (!await target.count()) {
    await button(card,'Далее').click()
    await text(card,'Страница 2').waitFor()
  }
  await target.waitFor()
}

function verifyHistory(all) {
  assert.equal(all.length,37)
  assert.equal(new Set(all.map(e=>e.id)).size,all.length)
  assert.ok(all.every((e,i)=>e.counterparty===data.cp && (i===0 ||
    e.stamp+'|'+e.id < all[i-1].stamp+'|'+all[i-1].id)))
}

async function max(page) {
  await page.goto(base + '/saures?tab=messengers')
  const panel = page.locator('.sc-messengers')
  const matches = panel.locator('a[href*="dialog="]')
  await panel.locator('input[name=search]').first().fill(data.tag)
  await panel.locator('select[name=channel]').selectOption('MAX')
  assert.equal(await matches.count(),1)
  await matches.first().click()
  await text(page.locator('.sc-thread'),'QA-MAX').waitFor()
  const link = page.getByRole('link',{name:data.tag,exact:true})
  if (!await link.count()) {
    const lookup = () => page.waitForResponse(r => r.url().includes('/api/method/saures_crm.mail.lookup'))
    await Promise.all([lookup(),button(panel,'Выбрать контрагента').click()])
    await panel.locator('input[name=search]').last().fill(data.tag)
    await Promise.all([lookup(),button(panel,'Найти').click()])
    const [bind] = await Promise.all([page.waitForResponse(r => r.url().includes('/api/method/saures_crm.messenger.bind')),button(panel, data.tag + ' · ' + data.cp).click()])
    assert.equal(bind.status(),200)
  }
  await link.click()
  const row = page.locator('article[data-event]').filter({hasText:'QA-MAX'})
  await locateEvent(page,row)
  assert.equal(new URL(page.url()).searchParams.get('counterparty'),data.cp)
  assert.equal(await row.count(),1)
  const form = page.locator('#sc-card form').filter({has:page.locator('[name=channel]')})
  await form.locator('[name=channel]').selectOption('MAX')
  await form.locator('[name=search]').fill('qa-max')
  await button(form,'Найти').click()
  await row.waitFor()
  assert.equal(await page.locator('article[data-event]').count(),1)
  await text(row,'Открыть сообщение').click()
  await text(page.locator('.sc-thread'),'QA-MAX').waitFor()
  assert.ok(new URL(page.url()).searchParams.has('message'))
  await text(page,'Открыть весь диалог').click()
  await text(page.locator('.sc-thread'),'QA-MAX').waitFor()
  assert.equal(new URL(page.url()).searchParams.get('dialog'),data.dialog)
}
async function records(page) {
  const pages = [], times = []
  do {
    const start=Date.now()
    const result = await feed(page,{cursor:pages.at(-1)?.next_cursor || ''})
    times.push(Date.now()-start)
    assert.ok(!JSON.stringify(result).includes('QA-PRIVATE'))
    assert.equal(String(result.next_task.task),String(data.task))
    assert.ok(result.last_contact && result.last_contact.channel !== 'crm')
    pages.push(result)
    assert.ok(pages.length<6)
  } while (pages.at(-1).next_cursor)
  const all = pages.flatMap(p=>p.events)
  console.log('rows, pages, ms (including CSRF lookup)', all.length, pages.length, times)
  assert.equal(pages.length,2)
  verifyHistory(all)
  assert.equal(all.filter(e=>e.summary.startsWith('page-check-')).length,27)
  assert.ok(all.some(e=>e.summary==='page-check-00'))
  assert.deepEqual(new Set(all.map(e=>e.channel)), new Set(['crm','MAX','Telegram Bot','call','mail']))
  assert.ok(!JSON.stringify(all).match(/other-person|QA text synthetic/))
  assert.ok(all.some(e=>e.audio&&e.transcript))
  assert.ok(all.some(e=>e.event_type==='conversion'))
  assert.ok(data.moved && all.some(e=>e.event_type==='change' && e.deal===data.deal))
  for (const filter of [{search:'qa-private'},{channel:'Telegram Personal'}, {employee:data.employee}]) {
    const result = await feed(page, filter)
    assert.equal(result.events.length,0)
    assert.equal(result.next_cursor,null)
  }
  assert.equal((await rpc(page,'saures_crm.messenger.thread',{name:data.private})).status,403)
  for(const dialog of [data.dialog,data.private]){
    const result = await rpc(page,'saures_crm.timeline.message',{dialog,name:data.hidden})
    assert.equal(result.status,403)
  }
  const original = await call(page,'saures_crm.timeline.history',cpScope())
  assert.deepEqual(original.items.map(e=>e.id),all.map(e=>e.id))
  assert.ok(!JSON.stringify(original).includes('QA-PRIVATE'))
  for (const [doctype,name] of [['CRM Deal',data.deal],['CRM Lead',data.lead]]) {
    const result = (await feed(page,{doctype,name})).events
    assert.ok(result.some(e=>e.summary==='red-marker') && !result.some(e=>e.summary==='blue-marker'))
  }
  const logs=[]
  page.on('request',r=>logs.push(new URL(r.url()).pathname))
  await page.goto(base+'/saures?counterparty='+encodeURIComponent(data.cp))
  const card=page.locator('#sc-card .sc-timeline')
  const audio=card.locator('article[data-event] audio')
  for(const [i,items] of pages.entries()){
    if(i)await button(card,'Далее').click()
    await text(card,'Страница '+(i+1)).waitFor()
    const ids=await card.locator('article[data-event]').evaluateAll(nodes=>nodes.map(n=>n.dataset.event))
    assert.deepEqual(ids,items.events.map(e=>e.id))
    if(items.events.some(e=>e.summary==='page-check-00'))await text(card,'page-check-00').waitFor()
  }
  if(!await audio.count())await button(card,'Назад').click()
  await audio.waitFor()
  assert.equal(await audio.getAttribute('preload'),'none')
  assert.ok(!logs.some(p=>p.match(/telephony\.(audio|detail)$/)))
  await button(page,'Расшифровка').click()
  await text(page,'QA text synthetic').waitFor()
  await audio.evaluate(el=>el.play())
  await page.waitForFunction(()=>document.querySelector('article[data-event] audio')?.duration===1)
}
async function downloadProof(page) {
  const mail = (await feed(page,{channel:'mail'})).events
  assert.equal(mail.length,1)
  assert.equal(mail[0].files.length,1)
  await page.goto(base+'/saures?counterparty='+encodeURIComponent(data.cp))
  const [file] = await Promise.all([page.waitForEvent('download'), button(page,'Скачать qa-proof.txt').click()])
  assert.equal(fs.readFileSync(await file.path(),'utf8'),data.tag)
  await file.delete()
  return mail
}
// Use only after acl has removed the staff member's CRM roles.
async function restoredFiles(page) {
  await downloadProof(page)
  const revoked = await signIn(true,true)
  await revoked.context().close()
}
async function files(page) {
  const mail = await downloadProof(page)
  const staff = await signIn(true)
  try {
    const denied = await rpc(staff,'saures_crm.mail.download',{id:mail[0].name,file:mail[0].files[0].name})
    assert.equal(denied.status,403)
    assert.equal((await feed(staff,{search:'qa-proof.txt'})).events.length,0)
  } finally {await staff.context().close()}
}
async function deals(page) {
  for (const [path,id,yes,no] of [['deals',data.deal,'red-marker','blue-marker'],
    ['deals',data.second,'blue-marker','red-marker'],['leads',data.lead,'red-marker','blue-marker']]) {
    await page.goto(base+'/crm/'+path+'/'+encodeURIComponent(id))
    await page.locator('summary').filter({hasText:'История взаимодействий'}).click()
    await text(page.locator('article[data-event]'),yes).waitFor()
    assert.equal(await text(page.locator('article[data-event]'),no).count(),0)
  }
}

async function users(page,{allowSetup=true}={}) {
  await page.goto(base+'/crm/dashboard')
  const settings=text(page,/^(Настройки|Settings)$/)
  const skip=text(page,/^(Пропустить настройку|Skip setup)$/)
  await settings.or(skip).first().waitFor()
  if (await skip.isVisible()) {
    assert.ok(allowSetup,'Complete setup before reading invitations')
    await skip.click()
    await text(page.getByRole('dialog'),/^(Пропустить настройку|Skip setup)$/).click()
    await skip.waitFor({state:'hidden'})
  }
  await settings.click()
  const modal=page.getByRole('dialog').first()
  await text(modal,/^(Users|Пользователи|Сотрудники)$/).click()
  await text(modal,'Новые сотрудники получают права администратора CRM.').waitFor()
  assert.equal(await modal.locator('select').count(),0)
  const search = modal.locator('input:visible').last()
  await search.fill('  '+(data.tag+'-desk@example.test').toUpperCase()+'  ')
  await text(modal,data.tag+'-desk@example.test').waitFor()
  await page.waitForFunction(()=>Array.from(document.querySelectorAll('[role=dialog] li')).filter(el=>el.textContent.includes('@example.test')).length===1)
  await search.fill('')
  return modal
}
async function create(page) {
  const email = data.tag+'-desk@example.test'
  const doc = {doctype:'User', email, first_name:data.tag+'desk', user_type:'System User', send_welcome_email:0}
  const created = await call(page,'frappe.client.insert',{doc})
  const roles = new Set(created.roles.map(row=>row.role))
  assert.ok([role,'Sales Manager','Sales User'].every(r=>roles.has(r)))
  const profile = await call(page,'frappe.client.insert',{doc:{doctype:'Role Profile',
    role_profile:data.tag+'profile',roles:[{role:'Sales User'}]}})
  const bad = await rpc(page,'frappe.client.insert',{doc:{...doc,email:data.tag+'-bad@example.test',
    role_profiles:[{role_profile:profile.name}]}})
  assert.equal(bad.status,417)
}
function pendingInvitations(reply) {
  const url=new URL(reply.url())
  if(url.origin!==base || url.pathname!=='/api/method/frappe.client.get_list')return false
  const req=reply.request()
  const args=req.method()==='GET' ? Object.fromEntries(url.searchParams) : req.postDataJSON()
  if(args?.doctype!=='CRM Invitation')return false
  const filters=typeof args.filters==='string' ? JSON.parse(args.filters) : args.filters
  return filters?.status==='Pending' && Object.keys(filters).length===1
}

async function checkInvitation(page,send) {
  assert.match(data.tag,/^qa11[0-9a-f]{8}$/,'Invalid synthetic invitation tag')
  const email=data.tag+'-invite@example.test'
  const path='/api/method/crm.api.invite_by_email'
  const matches=url=>url.pathname===path || url.pathname===path+'/'
  let armed=false,allowed,accepted=false,blocked=false,notify
  const denied=new Promise(resolve=>{notify=resolve})
  const protect=async route=>{
    const req=route.request()
    let args
    try {args=req.postDataJSON()} catch { /* Reject malformed requests below. */ }
    if(!armed || allowed || blocked || req.method()!=='POST' || req.url()!==base+path ||
       args?.emails!==email || args?.role!==role || Object.keys(args).length!==2) {
      blocked=true
      notify()
      return route.abort('blockedbyclient')
    }
    // Reserve the single submission before yielding to the existing origin guard.
    allowed=req
    return route.fallback()
  }
  let deadline
  const remaining=()=>{
    const timeout=Math.ceil(deadline-performance.now())
    assert.ok(timeout>0,'Invitation exceeded 65s')
    return {timeout}
  }
  // Playwright's response event only confirms arrival of the headers.
  const bodyOf=async reply=>{
    let timer
    try {
      return await Promise.race([reply.json(),new Promise((_,reject)=>{
        timer=setTimeout(()=>reject(Error('Invitation response exceeded 65s')),remaining().timeout)
      })])
    } finally {clearTimeout(timer)}
  }
  // An RPC returning None can produce {} or a null message. Explicit false is a rejection.
  const successful=body=>body && typeof body==='object' && !Array.isArray(body) &&
    body.message!==false && !body.exc && !body.exc_type && !body.exception && !body.error
  // A delayed response to an earlier list request cannot prove that onSuccess reloaded it.
  const startedAfterPost=new WeakMap()
  const mark=req=>startedAfterPost.set(req,accepted)
  const list=expected=>page.waitForResponse(reply=>
    startedAfterPost.get(reply.request())===(send && expected===1) && pendingInvitations(reply),
    remaining()).then(async reply=>{
    assert.equal(reply.status(),200,'Pending list HTTP')
    const body=await bodyOf(reply)
    assert.ok(successful(body) && Array.isArray(body.message),'Invalid Pending response')
    assert.ok(body.message.every(row=>typeof row?.name==='string' && row.name.trim() &&
      typeof row.email==='string' && row.email.trim()),'Invalid Pending identity')
    assert.ok(body.message.every(row=>!Object.hasOwn(row,'status') || row.status==='Pending'),'Invalid Pending status')
    const matches=body.message.filter(row=>row.email===email)
    assert.equal(matches.length,expected,expected ? 'Pending list after invitation' : 'Use invitePending for an existing address')
    if(expected && Object.hasOwn(matches[0],'role'))assert.equal(matches[0].role,role,'Invalid invitation role')
    console.log('Pending list HTTP',reply.status(),'matches',matches.length)
  })
  await page.route(matches,protect)
  try {
    const modal=await users(page,{allowSetup:send})
    page.on('request',mark)
    deadline=performance.now()+65000
    // The initial auto-load must finish before onSuccess can reload the same resource.
    await Promise.all([list(send ? 0 : 1),text(modal,/^(Invite User|Пригласить пользователя)$/i).click(remaining())])
    await text(modal,'Приглашённые сотрудники получат права администратора CRM.').waitFor(remaining())
    assert.equal(await modal.locator('select').count(),0)
    assert.ok(!blocked,'Unexpected invitation during opening')
    if(send) {
      await modal.locator('textarea').fill(email,remaining())
      armed=true
      await Promise.race([denied.then(()=>{throw Error('Invalid or duplicate invitation blocked')}),Promise.all([
        page.waitForResponse(r=>r.request()===allowed,remaining()).then(async reply=>{
          assert.equal(reply.status(),200,'Invitation HTTP')
          accepted=true
          const body=await bodyOf(reply)
          assert.ok(successful(body),'Invitation failed')
          console.log('Invitation HTTP',reply.status())
        }),
        list(1),
        button(modal,/^(Send Invites|Отправить приглашения|Отправить приглашение|Пригласить)$/).click(remaining())
      ])])
    }
    const row=modal.getByText(email,{exact:true})
    await row.waitFor(remaining())
    assert.equal(await row.count(),1)
    assert.ok(!blocked && Boolean(allowed)===send,'Unexpected invitation attempt')
  } finally {
    armed=false
    page.off('request',mark)
    await page.unroute(matches,protect)
  }
}
async function invitePending(page) { await checkInvitation(page,false) }
async function invite(page) { await checkInvitation(page,true) }
async function existing(page) {
  const modal=await users(page)
  await button(modal,/^(New|Создать|Новый|Добавить)$/).click()
  await text(page,/^(Add Existing User|Добавить существующего пользователя|Добавить существующего сотрудника)$/i).click()
  const child=page.getByRole('dialog').filter({hasText:'При добавлении в CRM выбранные пользователи'})
  await child.waitFor()
  assert.equal(await child.locator('select').count(),0)
  const entry=child.locator('input').last()
  await entry.fill(data.existing)
  await entry.press('Enter')
  const [reply]=await Promise.all([page.waitForResponse(r=>r.url().includes('/api/method/crm.api.user.add_existing_users')),
    button(child,/^(Добавить|Add)$/).click()])
  assert.equal(reply.status(),200)
  await child.waitFor({state:'hidden'})
  await text(modal.locator('li'),data.existing).waitFor()
  const user = await call(page, 'frappe.client.get', {doctype:'User',name:data.existing})
  assert.ok(user.roles.some(r=>r.role===role))
}
async function remove(page) {
  const modal=await users(page)
  const row=modal.locator('li').filter({hasText:data.existing})
  await row.locator('button').last().click()
  await text(page,/^(Remove|Удалить|Убрать)$/).click()
  await text(page,/^(Confirm|Подтвердить|Подтвердить удаление|Подтвердить Удалить|Confirm Remove)$/i).click()
  await row.waitFor({state:'detached'})
  const user = await call(page, 'frappe.client.get', {doctype:'User',name:data.existing})
  assert.ok(!user.roles.some(r=>[role,'Sales Manager','Sales User'].includes(r.role)))
}
async function acl(page) {
  const staff=await signIn(true)
  assert.ok((await feed(staff,{search:'QA-PRIVATE'})).events.length===1)
  const update='crm.api.user.update_user_role'
  await call(page,update,{user:data.employee,new_role:'Sales Manager'})
  console.log('Role change, verifying active session')
  const denied=await rpc(staff,update,{user:data.employee,new_role:role})
  assert.ok([401,403].includes(denied.status),'elevation accepted')
  const status=await rpc(staff,'crm.api.invite_by_email',{emails:data.tag+'-denied@example.test',role})
  assert.ok([401,403].includes(status.status),'admin invite accepted')
  const privateData=await feed(staff,{channel:'MAX'})
  assert.equal(privateData.events.length,0)
  assert.ok(!JSON.stringify(privateData).includes('QA-MAX'))
  await call(page,update,{user:data.employee,new_role:role})
  const active = await call(staff,'frappe.auth.get_logged_user')
  assert.equal(active,data.employee)
  await call(page, 'frappe.client.set_value',{doctype:'User',name:data.employee,fieldname:{enabled:0}})
  const state=await staff.evaluate(async()=> {
    const r=await fetch('/api/method/frappe.auth.get_logged_user')
    return r.ok ? (await r.json()).message : 'Guest'
  })
  assert.equal(state,'Guest')
  await call(page, 'frappe.client.set_value',{doctype:'User',name:data.employee,fieldname:'enabled',value:1})
  const stale=await rpc(staff,history,cpScope())
  assert.ok([401,403].includes(stale.status),'history with revoked session '+stale.status)
  await staff.context().close()
  const fresh=await signIn(true)
  assert.equal((await feed(fresh,{search:'QA-PRIVATE'})).events.length,1)
  await call(page,'crm.api.user.remove_crm_roles_from_user',{user:data.employee})
  const after=await rpc(fresh,history,cpScope())
  assert.ok([401,403].includes(after.status),'history after revocation '+after.status)
  await fresh.context().close()
}
// Separate sessions on the same B01 after acl removed the employee's CRM roles.
async function cursorAccess(page) {
  const one=await feed(page)
  assert.ok(one.next_cursor)
  const revoked=await signIn(true,true)
  try {
    // The portal echoes a possibly uninitialized token. This stock Frappe
    // template initializes the employee's own session. Don't boot the editor.
    await revoked.evaluate(async ()=>{
      const template=await fetch('/studio',{redirect:'error'})
      if (!template.ok) throw Error('Session initialization failed')
    })
    const portal=await revoked.goto(base+'/me',{waitUntil:'domcontentloaded'})
    assert.equal(portal.status(),200)
    assert.equal(await revoked.evaluate(async () =>
      (await (await fetch('/api/method/frappe.auth.get_logged_user')).json()).message),data.employee)
    const args={...cpScope(),cursor:one.next_cursor}
    const [next,denial]=await Promise.all([
      call(page,history,args),
      revoked.evaluate(async ([method,args])=>{
        const token=window.frappe?.csrf_token
        if (!token || token==='None') throw Error('Missing employee CSRF token')
        const res=await fetch('/api/method/'+method,{method:'POST',redirect:'error',
          headers:{'X-Frappe-CSRF-Token':token,'Content-Type':'application/json'},
          body:JSON.stringify(args)})
        const body=await res.text()
        const error=JSON.parse(body)
        return {status:res.status,permission:error.exc_type==='PermissionError',
                leaked:/CSRFTokenError|"events"|"next_cursor"|QA-PRIVATE|page-check-/.test(body)}
      },[history,args])
    ])
    assert.deepEqual(denial,{status:403,permission:true,leaked:false})
    assert.ok(!next.next_cursor)
    verifyHistory(one.events.concat(next.events))
  } finally { await revoked.context().close() }
}
async function restart(page) {
  const [one,two] = await Promise.all([feed(page), feed(page)])
  assert.deepEqual(one,two)
  const next=await feed(page,{cursor:one.next_cursor})
  assert.ok(one.next_cursor && !next.next_cursor)
  const all=one.events.concat(next.events)
  verifyHistory(all)
  const max=all.find(e=>e.channel==='MAX')
  assert.ok(max && max.dialog===data.dialog && max.summary==='QA-MAX')
  assert.ok(all.some(e=>e.channel==='Telegram Bot' && e.summary==='QA-TG' && e.deal===data.deal))
  assert.ok(all.some(e=>e.channel==='call' && e.audio && e.transcript && e.deal===data.deal))
  assert.equal(String(one.next_task.task),String(data.task))
  assert.ok(!JSON.stringify(all).match(/QA-PRIVATE|other-person/))
  console.log('PASS concurrent reads and preserved relationships')
  await page.goto(base+'/saures?tab=messengers')
  const panel=page.locator('.sc-messengers')
  await panel.locator('input[name=search]').first().fill(data.tag)
  const matches=panel.locator('a[href*="dialog="]')
  const account=panel.locator('select[name=account]')
  await account.selectOption({label:'Telegram · '+data.tag+'QA-TG'})
  assert.equal(await matches.count(),1)
  assert.match(await matches.innerText(),/QA-TG/)
  await account.selectOption({label:'MAX · '+data.tag+'QA-MAX'})
  assert.equal(await matches.count(),1)
  assert.match(await matches.innerText(),/QA-MAX/)
  await matches.click()
  await page.getByRole('link',{name:data.tag,exact:true}).click()
  const card=page.locator('#sc-card .sc-timeline')
  const row=card.locator('article[data-event]').filter({hasText:'QA-MAX'})
  await locateEvent(page,row)
  const date=max.stamp.slice(0,10)
  await card.locator('[name=from_date]').fill(date)
  await card.locator('[name=to_date]').fill(date)
  await card.locator('[name=event_type]').selectOption('message')
  await card.locator('[name=employee]').fill(max.employee)
  await card.locator('[name=search]').fill('qa-max')
  await button(card,'Найти').click()
  await row.waitFor()
  assert.equal(await card.locator('article[data-event]').count(),1)
  await card.locator('[name=from_date]').fill('2000-01-01')
  await card.locator('[name=to_date]').fill('2000-01-02')
  await button(card,'Найти').click()
  await text(card,'По заданным условиям событий нет.').waitFor()
  await button(card,'Сбросить').click()
  await locateEvent(page,row)
  assert.ok(await card.locator('article[data-event]').count()>1)
}
async function run(){
  await probe()
  data = seed()
  console.log('Fixture',data.tag,'B01',owner.project,image)
  browser=await chromium.launch({channel:'chrome',headless:true,
    args:['--ignore-certificate-errors-spki-list='+fingerprint]})
  try {
    console.log('Chrome',browser.version())
    const page=await signIn()
    console.log('PASS TLS ping + login')
    const scenarios = [max,records,files,create,invite,existing,remove,deals,acl]
    if(tests.includes('invitePending'))scenarios.push(invitePending)
    if(tests.includes('cursorAccess'))scenarios.push(cursorAccess)
    if(tests.includes('restart'))scenarios.push(restart)
    if(tests.includes('restoredFiles'))scenarios.push(restoredFiles)
    if(tests.includes('usability'))scenarios.push(async function usability(page){
      return require('./e1-security2-ui.cjs')(page, base, data.tag, users)
    })
    assert.ok(tests.every(test=>scenarios.some(fn=>fn.name===test)),'Unknown scenario')
    for(const fn of scenarios){
      if(tests.length && !tests.includes(fn.name))continue
      try{
        console.log('start',fn.name); await fn(page)
        console.log('PASS',fn.name)
      }catch(error){
        console.log('FAILED',fn.name,error.name,String(error.message).split('\n')[0].slice(0,140),
                    error.stack.split('\n').find(l=>l.includes(__filename)))
        process.exitCode=1
      }
    }
  }finally{await browser.close()}
}
run().catch(error=>{console.error(error.name,error.message.split('\n')[0].slice(0,120));process.exitCode=1})
