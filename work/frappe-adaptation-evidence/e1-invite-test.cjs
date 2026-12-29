// Offline. Run with node e1-invite-test.cjs. No Playwright, browser, daemon or network.
const assert = require('node:assert/strict')
const {readFileSync} = require('node:fs')
const {test} = require('node:test')
const vm = require('node:vm')

// Execute only the invitation functions, excluding fixture seeding and run().
const source = readFileSync(__dirname+'/pre-stage11-qa.cjs','utf8')
const start = source.indexOf('function pendingInvitations(')
const end = source.indexOf('async function existing(',start)
assert.ok(start >= 0 && end > start)
const scenario = new vm.Script(source.slice(start,end)+'; ({invite,invitePending})')
const base = 'https://127.0.0.1:18811', role = 'System Manager'
const tag = 'qa11aabbccdd', email = tag+'-invite@example.test'
const endpoint = '/api/method/crm.api.invite_by_email'

function fixture(fault, runTag=tag) {
  const seen = {sent:0,blocked:0}
  const readOnly = fault.startsWith('read')
  const listeners = []
  let loaded=false, guard, matcher, mark
  const budget = ms=>assert.ok(ms>0 && ms<=65000)
  const page = {
    route(match,handler) {matcher=match;guard=handler},
    unroute(match,handler) {assert.equal(matcher,match);assert.equal(guard,handler);guard=null},
    on(event,handler) {assert.equal(event,'request');mark=handler},
    off(event,handler) {assert.equal(event,'request');assert.equal(mark,handler);mark=null},
    waitForResponse(match,{timeout}) {
      budget(timeout)
      return new Promise((resolve,reject)=>{
        const timer=setImmediate(()=>reject(Error('Missing response')))
        listeners.push(reply=>{
          if(match(reply)){clearImmediate(timer);resolve(reply)}
        })
      })
    },
    locator:()=>({count:async()=>0,fill:async value=>assert.equal(value,email)}),
    getByText:()=>({
      async waitFor({timeout}) {
        budget(timeout)
        if(fault==='readWrite')await submit()
        if(fault==='hidden')throw Error('Not visible')
      },
      count:async()=>fault==='duplicateUI'?2:1
    })
  }
  const emit = (req,status,json)=>listeners.forEach(receive=>receive({request:()=>req,url:req.url,status:()=>status,json}))
  function startList(after) {
    const count=after ? (fault==='stale'?0:fault==='duplicateList'?2:1) : Number(readOnly || fault==='existing')
    const filters={status:'Pending'}
    if(fault===(after?'extraFilterRefresh':'extraFilterOpen'))filters.name='unrelated'
    const get=fault==='getList'
    const params={doctype:'CRM Invitation',filters:get || fault==='jsonFilters'?JSON.stringify(filters):filters}
    const req={url:()=>base+'/api/method/frappe.client.get_list'+(get?'?'+new URLSearchParams(params):''),
      method:()=>get?'GET':'POST',postDataJSON:()=>params}
    mark(req)
    return ()=>emit(req,200,async()=>{
      await Promise.resolve()
      loaded=true
      const status={readPending:'Pending',readExpired:'Expired',readNull:null,expiredAfterSend:'Expired'}
      const message=Array.from({length:count},(_,i)=>{
        const row={email,name:'invitation-'+i}
        if(Object.hasOwn(status,fault))row.status=status[fault]
        if(fault==='readRole')row.role=role
        if(fault==='readRoleFail')row.role='Sales User'
        if(fault==='readMissingName')delete row.name
        if(fault==='nullName')row.name=null
        if(fault==='blankName')row.name='  '
        return row
      })
      if(fault.startsWith('read:'))return {message,[fault.slice(5)]:'failed'}
      if(fault==='initialError' || (after && fault==='refreshError'))return {message,error:'failed'}
      return {message}
    })
  }
  async function submit() {
    if(fault!=='early')assert.ok(loaded,'Submission before the first complete list')
    const req={
      url:()=>(fault==='origin'?'https://other.invalid':base)+endpoint+(fault==='query'?'?extra=1':''),
      method:()=>fault==='method'?'GET':'POST',
      postDataJSON:()=>{
        if(fault==='malformed')throw Error('Malformed request')
        return {emails:fault==='recipient'?'other@example.test':email,role:fault==='role'?'Sales User':role,
          ...(fault==='extra'?{extra:1}:{})}
      }
    }
    assert.ok(matcher(new URL(req.url())))
    mark?.(req)
    await guard({request:()=>req,abort:()=>{seen.blocked++},fallback:async()=>{
      seen.sent++
      await Promise.resolve()
      emit(req,fault==='403'?403:200,async()=>{
        if(fault==='stalled')return new Promise(()=>{})
        if(fault==='emptyReturn')return {}
        if(fault==='nullReturn')return {message:null}
        if(fault==='falseReturn')return {message:false}
        return fault==='exception'?{exc:'failed'}:{message:1}
      })
    }})
  }
  const methods=scenario.runInNewContext({
    assert,base,role,data:{tag:runTag},URL,performance,
    setTimeout:(callback,ms)=>{budget(ms);return setImmediate(callback)},clearTimeout:clearImmediate,
    users:async()=>{if(fault==='early')await submit();return page},
    text:()=>({waitFor:async()=>{},click:()=>startList(false)()}),
    button:()=>({click:async()=>{
      const delayed=fault==='oldRequest'?startList(true):fault==='oldThenFresh'?startList(false):null
      await Promise.all(fault==='duplicatePOST'?[submit(),submit()]:[submit()])
      delayed?.()
      if(seen.sent && fault!=='oldRequest')startList(true)()
    }})
  })
  return {seen,run:()=>methods[readOnly?'invitePending':'invite'](page),
    check:()=>assert.ok(!guard && !mark,'Invitation guard or listener leaked')}
}

function check(name,sent,blocked,error,runTag) {
  test(name,async()=>{
    const item=fixture(name,runTag)
    if(error)await assert.rejects(item.run,error)
    else await item.run()
    assert.deepEqual(item.seen,{sent,blocked})
    item.check()
  })
}
check('send',1,0)
for(const fault of ['getList','jsonFilters','emptyReturn','nullReturn','oldThenFresh'])check(fault,1,0)
check('read',0,0)
check('readPending',0,0)
check('readRole',0,0)
check('readRoleFail',0,0,/Invalid invitation role/)
check('readMissingName',0,0,/Invalid Pending identity/)
check('extraFilterOpen',0,0,/Missing response/)
for(const fault of ['extraFilterRefresh','oldRequest'])check(fault,1,0,/Missing response/)
for(const fault of ['nullName','blankName'])check(fault,1,0,/Invalid Pending identity/)
check('falseReturn',1,0,/Invitation failed/)
for(const key of ['exc','exc_type','exception','error'])check('read:'+key,0,0,/Invalid Pending response/)
check('initialError',0,0,/Invalid Pending response/)
check('refreshError',1,0,/Invalid Pending response/)
check('readExpired',0,0,/Invalid Pending status/)
check('readNull',0,0,/Invalid Pending status/)
check('expiredAfterSend',1,0,/Invalid Pending status/)
check('existing',0,0,/Use invitePending/)
check('readWrite',0,1,/Unexpected invitation attempt/)
check('early',0,1,/Unexpected invitation during opening/)
check('duplicatePOST',1,1,/Invalid or duplicate/)
for(const fault of ['recipient','role','extra','origin','query','method','malformed'])
  check(fault,0,1,/Invalid or duplicate/)
for(const [fault,error] of Object.entries({
  '403':/Invitation HTTP/,exception:/Invitation failed/,stalled:/response exceeded 65s/,
  stale:/Pending list after invitation/,duplicateList:/Pending list after invitation/,
  hidden:/Not visible/,duplicateUI:/2 !== 1/
}))check(fault,1,0,error)
for(const invalid of ['qa11aabbccdd@example.test','qa11ABCDEF12','qa11bad','qa11zzzzzzzz',''])
  check('invalid tag '+invalid,0,0,/Invalid synthetic invitation tag/,invalid)
