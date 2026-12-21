const assert=require('node:assert/strict');const {test}=require('node:test');const fs=require('node:fs');const ts=require('typescript');const {Prisma}=require('@prisma/client');require('reflect-metadata');
const {pipelineQuery,history}=require('./pipeline-legacy-fixture.cjs');
const prior=require.extensions['.ts'];require.extensions['.ts']=(m,p)=>{const x=ts.transpileModule(fs.readFileSync(p,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});assert.deepEqual(x.diagnostics,[]);m._compile(x.outputText,p)};
let SalesController,CommunicationController;try{({SalesController}=require('../apps/api/src/sales.ts'));({CommunicationController}=require('../apps/api/src/communication.ts'))}finally{if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts']}
const req=(id,role)=>({actor:{id:BigInt(id),role,name:'Synthetic user'},digest:'synthetic-'+id,headers:{}});
const manager=req(2,'manager'),foreign=req(3,'manager'),admin=req(9,'admin'),viewer=req(2,'viewer');
const input={title:'Synthetic deal',pipeline:'B2B',need:'Fixture',stage:'Переговоры',amount:'1000',probability:'30',next_action:'Synthetic follow-up',next_due:'2099-12-31',reason:''};
const matches=(row,where)=>row&&Object.entries(where).every(([k,v])=>row[k]===v);
const reject=(f,status,code)=>assert.rejects(f,e=>e.getStatus?.()===status&&(!code||e.getResponse()?.code===code));
function fixture(actor=manager,{race=false,collision=false,revoked=false,downgraded=false,unavailable=false,mandatory=false,empty=false}={}){
 let state={lead:{id:1n,client_id:10n,owner_id:2n,title:'Synthetic lead',pipeline:'B2B',source:'Fixture',need:'Need',status:'Новый',reason:'',created:'2001-01-01',updated:'2001-01-01'},deal:null,tasks:[],links:[],audits:[],values:[]};
 if(empty)state.lead=null;state.call={id:7n,owner_id:2n,client_id:10n,revision:1n,status:'Расшифрован',outcome:'answered',transcript:'Synthetic transcript'};state.callResult=null;
 const defs=mandatory?[{id:11n,entity:'lead',code:'confirmed',label:'Confirmed',field_type:'boolean',required:true,options:[],sort_order:0,active:true,visible:true,revision:1n},{id:12n,entity:'deal',code:'estimate',label:'Estimate',field_type:'integer',required:true,options:[],sort_order:0,active:true,visible:true,revision:1n}]:[];
 const tx={
  $queryRaw:async(sql,...args)=>{
   const q=Prisma.sql(sql,...args),s=q.sql,a=q.values;
   if(/SELECT .*FROM saures_pilot.pilot_custom_field_definitions WHERE entity=/s.test(s))return defs.filter(d=>d.entity===a[0]);
   if(/SELECT [ld].id,[ld].(stage|status) FROM saures_pilot.(leads|deals)/.test(s)){const row=s.includes('saures_pilot.leads')?state.lead:state.deal;return row&&row.id===a[0]&&(a[1]||row.owner_id===a[2])?[row]:[]}
   if(/SELECT definition_id,value,revision FROM saures_pilot.pilot_custom_field_values/.test(s))return state.values.filter(v=>v.definition_id===a[0]&&v.entity_id===a[1]);
   if(/INSERT INTO saures_pilot.pilot_custom_field_values/.test(s)){const [definition_id,entity,entity_id,field_type,,,,,encoded]=a;const row={definition_id,entity,entity_id,field_type,value:JSON.parse(encoded),revision:1n};state.values.push(row);return [row]}
   const result=pipelineQuery(sql,args,(e,i)=>{const x=state[e];return x?.id===i?x:null});if(result!==undefined)return result;if(/FROM pilot_sessions .*FOR SHARE/s.test(s))return revoked?[]:[{digest:args[0]}];if(/FROM pilot_auth_factors/.test(s))return [{}];assert.match(s,/FROM (pilot_credentials|users) .*FOR UPDATE/s);return []
  },$executeRaw:history,
  pilotSession:{findUnique:async()=>({user_id:actor.actor.id,expires_at:new Date('2099-01-01')})},user:{findUnique:async()=>({...actor.actor,role:downgraded?'viewer':actor.actor.role,active:1n})},
  lead:{findFirst:async({where})=>matches(state.lead,where)?state.lead:null,create:async({data})=>{assert.equal(state.lead,null);state.lead={...data,id:1n};return state.lead},updateMany:async({where,data})=>{if(race||!matches(state.lead,where))return {count:0};state.lead={...state.lead,...data};return{count:1}},findUniqueOrThrow:async()=>state.lead},
  client:{findFirst:async({where})=>!unavailable&&matches({id:10n,owner_id:2n,merged_into:null},where)?{id:10n}:null},
  deal:{findFirst:async({where})=>matches(state.deal,where)?state.deal:null,findUnique:async({where})=>matches(state.deal,where)?state.deal:null,create:async({data})=>{if(collision)throw new Prisma.PrismaClientKnownRequestError('synthetic unique collision',{code:'P2002',clientVersion:'fixture'});assert.equal(state.deal,null);state.deal={...data,id:5n};return state.deal}},
  call:{findUnique:async()=>state.call,update:async({data})=>{state.call={...state.call,...data,revision:state.call.revision+1n};return state.call}},
  pilotCallResult:{findUnique:async()=>state.callResult,create:async({data})=>{state.callResult={...data,id:11n};return state.callResult}},
  dealTask:{findMany:async()=>state.links,create:async({data})=>state.links.push(data)},task:{findFirst:async()=>null,create:async({data})=>{const task={...data,id:8n};state.tasks.push(task);return task}},pilotAudit:{create:async({data})=>state.audits.push(data)},
 };
 const db={$transaction:async(fn,options)=>{assert.equal(options.isolationLevel,'Serializable');const before=structuredClone(state);try{return await fn(tx)}catch(e){state=before;throw e}}},api=new SalesController(db),calls=new CommunicationController(db);
 return {state:()=>state,convert:(data=input)=>api.convert(actor,'1',data),status:(body={status:'Квалифицирован',reason:''})=>api.leadStatus(actor,'1',body),createLead:body=>api.createLead(actor,body),createDeal:body=>api.createDeal(actor,body),apply:body=>calls.apply(actor,'7',body)};
}
test('conversion atomically persists one lead/deal/task binding and exact normalized retry; divergent or edited deal is 409 with no mutation/audit',async()=>{
 const f=fixture();const d=await f.convert();assert.equal(d.id,'5');assert.equal(d.lead_id,'1');assert.equal(d.client_id,'10');assert.equal(d.owner_id,'2');assert.equal(f.state().lead.status,'Конвертирован');assert.equal(f.state().tasks.length,1);assert.deepEqual(f.state().links,[{deal_id:5n,task_id:8n}]);assert.deepEqual(f.state().audits.map(a=>a.action),['sales.task.create','lead.convert']);
 assert.deepEqual(await f.convert({...input,title:' Synthetic deal '}),d);const before=structuredClone(f.state());await reject(()=>f.convert({...input,amount:'1001'}),409,'LEAD_CONVERSION_CONFLICT');assert.deepEqual(f.state(),before);
 f.state().deal.title='Edited later';const edited=structuredClone(f.state());await reject(()=>f.convert(),409,'LEAD_CONVERSION_CONFLICT');assert.deepEqual(f.state(),edited);
});
test('conversion inconsistent lead state and relation fail closed even for admin; malformed or foreign scope blocked',async()=>{
 for(const actor of [manager,admin])for(const field of ['status','owner_id','client_id']){
  const f=fixture(actor);await f.convert();if(field==='status')f.state().lead.status='Новый';else f.state().deal[field]=999n;const before=structuredClone(f.state());await reject(()=>f.convert(),409,'LEAD_CONVERSION_CONFLICT');assert.deepEqual(f.state(),before);
 }
 const missing=fixture();missing.state().lead.status='Конвертирован';await reject(()=>missing.convert(),409,'LEAD_CONVERSION_CONFLICT');assert.equal(missing.state().deal,null);
 await reject(()=>fixture(foreign).convert(),404);await reject(()=>fixture(viewer).convert(),403);await reject(()=>fixture(manager,{revoked:true}).convert(),401);await reject(()=>fixture(manager,{downgraded:true}).convert(),403);
 await reject(()=>fixture().convert({...input,stage:'Успешна'}),400);await reject(()=>fixture(manager,{unavailable:true}).convert(),400);
});
test('concurrent lead conditional-write loss and unique collision return stable conflict, roll back without deal/task/audit or closed lead',async()=>{
 for(const opts of [{race:true},{collision:true}]){const f=fixture(manager,opts);const before=structuredClone(f.state());await reject(()=>f.convert(),409,'LEAD_CONVERSION_CONFLICT');assert.deepEqual(f.state(),before)}
});
test('lead status CAS does not overwrite converted or inconsistent lead; duplicate qualification unchanged, stale write fails closed',async()=>{
 const f=fixture();assert.equal((await f.status()).status,'Квалифицирован');assert.equal(f.state().audits.length,1);await f.status();assert.equal(f.state().audits.length,1);await f.convert();await reject(()=>f.status(),409);
 const bad=fixture();await bad.convert();bad.state().lead.status='Новый';const before=structuredClone(bad.state());await reject(()=>bad.status(),409,'LEAD_CONVERSION_CONFLICT');assert.deepEqual(bad.state(),before);
 const race=fixture(manager,{race:true});await reject(()=>race.status(),409,'LEAD_CONVERSION_CONFLICT');assert.equal(race.state().lead.status,'Новый');assert.equal(race.state().audits.length,0);
});
const patch=(definition_id,value,value_revision='0',definition_revision='1')=>({definition_id,definition_revision,value_revision,value});
test('required source and target custom values are explicit and atomic with conversion; false and zero persist, explicit replay fails closed',async()=>{
 const f=fixture(manager,{mandatory:true}),before=structuredClone(f.state());
 await reject(()=>f.convert(),409,'CUSTOM_FIELD_CONFLICT');assert.deepEqual(f.state(),before);
 await reject(()=>f.convert({...input,lead_custom_fields:[patch('11',false)]}),409,'CUSTOM_FIELD_CONFLICT');assert.deepEqual(f.state(),before);
 await reject(()=>f.convert({...input,lead_custom_fields:[patch('11',false)],deal_custom_fields:[patch('12','0')]}),400);assert.deepEqual(f.state(),before);
 await reject(()=>f.convert({...input,lead_custom_fields:[patch('11',false)],deal_custom_fields:[patch('12',0,'0','2')]}),409,'CUSTOM_FIELD_CONFLICT');assert.deepEqual(f.state(),before);
 const supplied={...input,lead_custom_fields:[patch('11',false)],deal_custom_fields:[patch('12',0)]};
 const result=await f.convert(supplied);assert.equal(result.id,'5');assert.equal(f.state().lead.status,'Конвертирован');assert.deepEqual(f.state().values.map(v=>[v.entity,v.value,v.revision]),[['lead',false,1n],['deal',0,1n]]);assert.equal(f.state().tasks.length,1);
 const after=structuredClone(f.state());await reject(()=>f.convert(supplied),409,'LEAD_CONVERSION_CONFLICT');assert.deepEqual(f.state(),after);
});
test('status changes demand effective required value, preserve satisfied value and deny stale or wrong definition without mutation',async()=>{
 const f=fixture(manager,{mandatory:true}),before=structuredClone(f.state()),body={status:'Квалифицирован',reason:''};
 await reject(()=>f.status(body),409,'CUSTOM_FIELD_CONFLICT');
 await reject(()=>f.status({...body,custom_fields:[patch('12',0)]}),409,'CUSTOM_FIELD_CONFLICT');
 await reject(()=>f.status({...body,custom_fields:[patch('11',false),patch('11',true)]}),400);
 assert.deepEqual(f.state(),before);
 await f.status({...body,custom_fields:[patch('11',false)]});const after=structuredClone(f.state());
 await f.status(body);assert.deepEqual(f.state(),after);
 await f.status({...body,custom_fields:[patch('11',false,'1')]});assert.deepEqual(f.state(),after);
 await reject(()=>f.status({...body,custom_fields:[patch('11',false)]}),409,'CUSTOM_FIELD_CONFLICT');assert.deepEqual(f.state(),after);
});
test('ordinary lead/deal create and call-derived create require the same typed field patch before commit',async()=>{
 const lead={client_id:'10',title:'Synthetic lead',pipeline:'B2B',source:'Fixture',need:'Need'},call={revision:'1',kind:'Лид',title:'Synthetic from call',comment:'Synthetic note',next_action:'Follow up',next_due:'2099-12-31',message:'',subject:''};
 for(const [fn,body,field,expected] of [
  ['createLead',lead,patch('11',false),'lead'],['createDeal',{client_id:'10',deal:input},patch('12',0),'deal'],
  ['apply',call,patch('11',false),'lead'],['apply',{...call,kind:'Сделка'},patch('12',0),'deal']]){
  const f=fixture(manager,{mandatory:true,empty:true}),before=structuredClone(f.state());
  await reject(()=>f[fn](body),409,'CUSTOM_FIELD_CONFLICT');assert.deepEqual(f.state(),before);
  const result=await f[fn]({...body,custom_fields:[field]});assert.ok(result);assert.equal(f.state().values.length,1);assert.equal(f.state().values[0].entity,expected);assert.equal(f.state().values[0].value,field.value);
  if(fn==='apply'){const after=structuredClone(f.state());await reject(()=>f.apply({...body,custom_fields:[field]}),409);assert.deepEqual(f.state(),after)}
 }
});
