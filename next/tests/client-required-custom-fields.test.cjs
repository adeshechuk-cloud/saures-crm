// Author fixture uses actual decorated base controllers + shared field helper.
// Transaction/query double verifies atomic rollback/order; PG concurrency
// and schema fence semantics are independently tested by DevOps.
const assert=require('node:assert/strict');const {test}=require('node:test');const fs=require('node:fs');const path=require('node:path');const ts=require('typescript');const {Prisma}=require('@prisma/client');require('reflect-metadata');
const entry=path.resolve(__dirname,'../apps/api/src/main.ts'),prior=require.extensions['.ts'];
require.extensions['.ts']=(m,p)=>{let source=fs.readFileSync(p,'utf8');if(p===entry){const ast=ts.createSourceFile(p,source,ts.ScriptTarget.ES2022,true),last=ast.statements.at(-1);assert.ok(ts.isExpressionStatement(last));assert.match(last.getText(ast),/^main\(\)\.catch\(/);source=source.slice(0,last.getStart(ast))+source.slice(last.end)+'\nexport { Pilot };\n'}const x=ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});assert.deepEqual(x.diagnostics,[]);m._compile(x.outputText,p)};
let Pilot,ClientProfileController,core;try{({Pilot}=require(entry));({ClientProfileController}=require('../apps/api/src/client-profile.ts'));core=require('../packages/core/index.ts')}finally{if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts']}
const req=(id,role)=>({actor:{id:BigInt(id),role,name:'Synthetic user'},digest:String(id),headers:{}}),manager=req(2,'manager'),foreign=req(3,'manager'),viewer=req(4,'viewer'),admin=req(1,'admin');
const clientData=(kind='Физлицо',name='Synthetic customer')=>({name,kind,city:'Demo',status:core.clientStatus[0]});
const contactData=(name='Synthetic contact')=>({name,position:'',phone:'',email:'',messenger:'',notes:''});
const patch=(definition_id,value='valid',definition_revision='1',value_revision='0')=>({definition_id:String(definition_id),definition_revision,value_revision,value});
const def=(id,entity,extra={})=>({id:BigInt(id),entity,code:'field_'+id,label:'Synthetic field '+id,field_type:'text',required:true,options:[],sort_order:1,active:true,visible:true,revision:1n,...extra});
const expected=c=>({name:c.name,kind:c.kind,city:c.city,status:c.status,owner_id:String(c.owner_id)});
const fail=(promise,status,code)=>assert.rejects(promise,e=>e?.getStatus?.()===status&&(!code||e.getResponse()?.code===code));
const fieldConflict='CUSTOM_FIELD_CONFLICT';
function fixture(){
 const records=[{id:11n,owner_id:2n,merged_into:null,...clientData('Физлицо','Existing person')},{id:12n,owner_id:2n,merged_into:null,...clientData('ИП','Existing company')},{id:13n,owner_id:3n,merged_into:null,...clientData('Организация','Foreign')},{id:14n,owner_id:2n,merged_into:11n,...clientData('Физлицо','Merged')}];
 let state={clients:new Map(records.map(c=>[c.id,c])),contacts:new Map([[21n,{id:21n,client_id:11n,revision:1n,archived:0n,...contactData('Existing contact')}],[22n,{id:22n,client_id:13n,revision:1n,archived:0n,...contactData('Foreign contact')}],[23n,{id:23n,client_id:11n,revision:1n,archived:1n,...contactData('Archived contact')}]]),defs:[def(1,'client'),def(2,'company'),def(3,'contact'),def(4,'client',{visible:false}),def(5,'company',{active:false})],values:[],audits:[],requisites:new Set(),nextClient:100n,nextContact:200n,missingFence:null,failAudit:false,revoked:false};
 const calls=[],isolations=[],matches=(row,where)=>!!row&&Object.entries(where).every(([k,v])=>row[k]===v);
 const tx={
  $queryRaw:async(strings,...args)=>{const q=Prisma.sql(strings,...args),s=q.sql,a=q.values;
   if(/FROM (pilot_credentials|users).*FOR UPDATE/s.test(s)){calls.push('actor-lock');return[]}
   if(/FROM pilot_sessions .*FOR SHARE/s.test(s)){calls.push('session-lock');return state.revoked?[]:[{digest:a[0]}]}
   if(/SELECT entity FROM saures_pilot.pilot_custom_field_fences WHERE entity=\? FOR SHARE/.test(s)){calls.push('fence:'+a[0]);return state.missingFence===a[0]?[]:[{entity:a[0]}]}
   if(/SELECT id FROM saures_pilot.clients WHERE id=\? FOR UPDATE/.test(s)){calls.push('kind-lock');return state.clients.has(a[0])?[{id:a[0]}]:[]}
   if(/SELECT 1 AS present FROM saures_pilot.pilot_custom_field_values WHERE client_id=\?/.test(s)){calls.push('kind-values');return state.values.some(v=>v.client_id===a[0])?[{present:1}]:[]}
   if(/SELECT .*FROM saures_pilot.pilot_custom_field_definitions WHERE entity=/s.test(s)){calls.push('defs:'+a[0]);return state.defs.filter(d=>d.entity===a[0]&&(a[1]||d.active&&d.visible))}
   if(/SELECT c.id FROM saures_pilot.pilot_client_contacts c JOIN/s.test(s)){calls.push('scope:contact');const c=state.contacts.get(a[0]),p=c&&state.clients.get(c.client_id);return c&&p&&c.archived===0n&&p.merged_into===null&&(a[1]||p.owner_id===a[2])?[{id:c.id}]:[]}
   if(/SELECT id FROM saures_pilot.clients WHERE id=\? AND merged_into IS NULL/s.test(s)){const row=state.clients.get(a[0]),e=a[3]?'client':'company';calls.push('scope:'+e);return row&&row.merged_into===null&&(a[1]||row.owner_id===a[2])&&((a[3]&&row.kind==='Физлицо')||(a[4]&&['Организация','ИП'].includes(row.kind)))?[{id:row.id}]:[]}
   if(/SELECT definition_id,value,revision FROM saures_pilot.pilot_custom_field_values/.test(s)){calls.push('value-read');return state.values.filter(v=>v.definition_id===a[0]&&v.entity_id===a[1])}
   if(/INSERT INTO saures_pilot.pilot_custom_field_values/.test(s)){calls.push('value-insert');const [definition_id,entity,entity_id,field_type,client_id,contact_id,lead_id,deal_id,encoded]=a;assert.equal(lead_id,null);assert.equal(deal_id,null);assert.equal(client_id,entity==='contact'?null:entity_id);assert.equal(contact_id,entity==='contact'?entity_id:null);if(state.values.some(v=>v.definition_id===definition_id&&v.entity_id===entity_id))return[];const v={definition_id,entity,entity_id,field_type,client_id,contact_id,value:JSON.parse(encoded),revision:1n};state.values.push(v);return[v]}
   if(/UPDATE saures_pilot.pilot_custom_field_values SET value=/.test(s)){calls.push('value-update');const [encoded,d,i,revision]=a,v=state.values.find(v=>v.definition_id===d&&v.entity_id===i&&v.revision===revision);if(!v)return[];v.value=JSON.parse(encoded);v.revision++;return[v]}
   assert.fail('Unexpected SQL '+s);
  },
  pilotSession:{findUnique:async({where})=>state.revoked?null:{user_id:BigInt(where.digest),expires_at:new Date('2099-01-01')}},user:{findUnique:async({where})=>({...([manager,foreign,viewer,admin].find(r=>r.actor.id===where.id)?.actor),active:1n})},
  client:{findFirst:async({where})=>{calls.push('client-read');const c=state.clients.get(where.id);return matches(c,where)?c:null},findUnique:async({where})=>state.clients.get(where.id)??null,
   create:async({data})=>{calls.push('client-create');assert(!Object.hasOwn(data,'custom_fields'));const row={id:state.nextClient++,merged_into:null,...data};state.clients.set(row.id,row);return row},
   updateMany:async({where,data})=>{calls.push('client-update');assert(!Object.hasOwn(data,'custom_fields'));const c=state.clients.get(where.id);if(!matches(c,where))return {count:0};state.clients.set(c.id,{...c,...data});return {count:1}}},
  clientRequisite:{findUnique:async({where})=>state.requisites.has(where.client_id)?{client_id:where.client_id}:null},
  clientContact:{count:async({where})=>[...state.contacts.values()].filter(c=>matches(c,where)).length,findFirst:async({where})=>{calls.push('contact-read');const c=state.contacts.get(where.id);return matches(c,where)?c:null},
   create:async({data})=>{calls.push('contact-create');assert(!Object.hasOwn(data,'custom_fields'));const row={id:state.nextContact++,...data};state.contacts.set(row.id,row);return row},
   update:async({where,data})=>{calls.push('contact-update');assert(!Object.hasOwn(data,'custom_fields'));const c=state.contacts.get(where.id);assert.ok(c);const row={...c,...data,revision:data.revision?.increment?c.revision+data.revision.increment:c.revision};state.contacts.set(c.id,row);return row}},
  pilotAudit:{create:async({data})=>{calls.push('audit:'+data.action);if(state.failAudit&&data.action===state.failAudit)throw Error('Synthetic audit failure');state.audits.push(data);return data}},
 };
 const db={$transaction:async(fn,options)=>{assert(['Serializable','RepeatableRead'].includes(options?.isolationLevel));isolations.push(options.isolationLevel);calls.push('tx');const saved=structuredClone(state);try{return await fn(tx)}catch(e){state=saved;throw e}}};
 const value=(d,e,id,val='existing',revision=1n)=>{state.values.push({definition_id:BigInt(d),entity:e,entity_id:BigInt(id),field_type:'text',client_id:e==='contact'?null:BigInt(id),contact_id:e==='contact'?BigInt(id):null,value:val,revision});};
 return {pilot:new Pilot(db),profile:new ClientProfileController(db),state:()=>state,calls,isolations,value,edit:(id,data,fields)=>{const row=state.clients.get(BigInt(id));return {expected:expected(row),data,...(fields===undefined?{}:{custom_fields:fields})}}};
}
const noValuesWrite=f=>assert(!f.calls.some(c=>c==='value-insert'||c==='value-update'));

test('required person/company fields are validated atomically at create, exact kind mapping and lock order',async()=>{
 const f=fixture();await fail(f.pilot.createClient(manager,clientData()),409,fieldConflict);assert.equal(f.state().clients.size,4);assert.deepEqual(f.state().values,[]);assert.deepEqual(f.state().audits,[]);
 const from=f.calls.length,person=await f.pilot.createClient(manager,{...clientData(),custom_fields:[patch(1)]});assert.equal(person.kind,'Физлицо');assert.equal(person.owner_id,'2');assert.equal(f.state().values[0].client_id,BigInt(person.id));assert.deepEqual(f.calls.slice(from),['tx','actor-lock','actor-lock','session-lock','fence:client','fence:company','client-create','defs:client','scope:client','value-read','value-insert','audit:custom.field.value.set','audit:client.create']);
 await fail(f.pilot.createClient(manager,{...clientData('ИП'),custom_fields:[patch(1)]}),409,fieldConflict);assert.equal(f.state().clients.size,5);
 const company=await f.pilot.createClient(manager,{...clientData('Организация'),custom_fields:[patch(2)]});assert.equal(f.state().values.at(-1).entity,'company');assert.equal(f.state().values.at(-1).client_id,BigInt(company.id));
 assert(f.isolations.every(x=>x==='Serializable'));
});

test('base edit with persisted required value supports omission; stale, unknown, hidden, invalid fields rollback',async()=>{
 const f=fixture();f.value(1,'client',11,'original');const desired=clientData('Физлицо','Edited name');
 const updated=await f.pilot.editClient(manager,'11',f.edit(11,desired));assert.equal(updated.name,'Edited name');assert.equal(f.state().values[0].value,'original');
 for(const [fields,status] of [[[patch(1,'next','9','1')],409],[[patch(1,'next','1','0')],409],[[patch(4,'hidden')],409],[[patch(9,'unknown')],409],[[patch(1,null,'1','1')],400]]){
  const before=structuredClone(f.state());await fail(f.pilot.editClient(manager,'11',f.edit(11,clientData('Физлицо','Must rollback'),fields)),status,status===409?fieldConflict:undefined);assert.deepEqual(f.state(),before);
 }
 const before=f.state().clients.get(11n),stale=f.edit(11,clientData('Физлицо','Other'),[patch(1,'next','1','1')]);stale.expected.name='stale';const from=f.calls.length;await fail(f.pilot.editClient(manager,'11',stale),409,'CLIENT_EDIT_CONFLICT');assert(!f.calls.slice(from).includes('defs:client'));assert.deepEqual(f.state().clients.get(11n),before);
 const ok=await f.pilot.editClient(manager,'11',f.edit(11,clientData('Физлицо','Changed'),[patch(1,'next','1','1')]));assert.equal(ok.name,'Changed');assert.equal(f.state().values[0].revision,2n);assert.equal(f.state().values[0].value,'next');
});

test('kind crossing keeps historical values/requisites, requires target-kind fields, same-group kind preserves company values',async()=>{
 const f=fixture();f.value(4,'client',11,'hidden historical');const before=structuredClone(f.state());await fail(f.pilot.editClient(manager,'11',f.edit(11,clientData('ИП'),[patch(2)])),409,'CLIENT_EDIT_CONFLICT');assert.deepEqual(f.state(),before);
 const clean=fixture();clean.state().requisites.add(11n);await fail(clean.pilot.editClient(manager,'11',clean.edit(11,clientData('ИП'),[patch(2)])),409);clean.state().requisites.clear();
 await fail(clean.pilot.editClient(manager,'11',clean.edit(11,clientData('ИП'))),409,fieldConflict);assert.equal(clean.state().clients.get(11n).kind,'Физлицо');
 const ok=await clean.pilot.editClient(manager,'11',clean.edit(11,clientData('ИП'),[patch(2)]));assert.equal(ok.kind,'ИП');assert.equal(clean.state().values[0].entity,'company');
 const same=await clean.pilot.editClient(manager,'11',clean.edit(11,clientData('Организация')));assert.equal(same.kind,'Организация');assert.equal(clean.state().values[0].value,'valid');
});

test('contact create and edit use required contact values in same transaction; archive retains history',async()=>{
 const f=fixture();await fail(f.profile.create(manager,'11',contactData()),409,fieldConflict);assert.equal(f.state().contacts.size,3);assert.deepEqual(f.state().audits,[]);
 const from=f.calls.length,c=await f.profile.create(manager,'11',{...contactData(),custom_fields:[patch(3)]});assert.equal(c.client_id,'11');assert.equal(f.state().values[0].contact_id,BigInt(c.id));assert.deepEqual(f.calls.slice(from),['tx','actor-lock','actor-lock','session-lock','fence:contact','client-read','contact-create','defs:contact','scope:contact','value-read','value-insert','audit:custom.field.value.set','audit:client.contact.create']);
 const old=structuredClone(f.state());await fail(f.profile.update(manager,'11',c.id,{revision:'1',contact:contactData('No commit'),custom_fields:[patch(3,'next','1','0')]}),409,fieldConflict);assert.deepEqual(f.state(),old);
 const ok=await f.profile.update(manager,'11',c.id,{revision:'1',contact:contactData('Edited'),custom_fields:[patch(3,'next','1','1')]});assert.equal(ok.name,'Edited');assert.equal(ok.revision,'2');const omitted=await f.profile.update(manager,'11',c.id,{revision:'2',contact:contactData('Edited again')});assert.equal(omitted.revision,'3');
 const staleFrom=f.calls.length;await fail(f.profile.update(manager,'11',c.id,{revision:'1',contact:contactData(),custom_fields:[patch(3,'again','1','2')]}),409);assert(!f.calls.slice(staleFrom).includes('defs:contact'));
 const a=await f.profile.archive(manager,'11',c.id,{revision:'3'});assert.equal(a.archived,true);assert.equal(f.state().values[0].value,'next');await fail(f.profile.update(manager,'11',c.id,{revision:'4',contact:contactData()}),404);
 // Archive an eligible record that lacks a required field: no forced completion.
 const missing=await f.profile.archive(manager,'11','21',{revision:'1'});assert.equal(missing.archived,true);
});

test('scope denials, missing fence and audit rollback precede or roll back all field mutations',async()=>{
 const f=fixture();await fail(f.pilot.editClient(manager,'13',{custom_fields:[patch(2)],expected:{},data:clientData('ИП')}),404);await fail(f.pilot.editClient(manager,'14',{custom_fields:[patch(1)],expected:{},data:clientData()}),404);
 await fail(f.profile.create(manager,'13',{...contactData(),custom_fields:[patch(3)]}),404);await fail(f.profile.update(manager,'11','22',{revision:'1',contact:contactData(),custom_fields:[patch(3)]}),404);await fail(f.profile.create(viewer,'11',{...contactData(),custom_fields:[patch(3)]}),403);noValuesWrite(f);assert.deepEqual(f.state().audits,[]);
 f.state().missingFence='company';const from=f.calls.length;await fail(f.pilot.createClient(manager,{...clientData(),custom_fields:[patch(1)]}),409,fieldConflict);assert(!f.calls.slice(from).includes('client-create'));
 const rollback=fixture();rollback.state().failAudit='client.create';const before=structuredClone(rollback.state());await assert.rejects(rollback.pilot.createClient(manager,{...clientData(),custom_fields:[patch(1)]}),/Synthetic audit failure/);assert.deepEqual(rollback.state(),before);
 rollback.state().failAudit='client.contact.create';const beforeContact=structuredClone(rollback.state());await assert.rejects(rollback.profile.create(manager,'11',{...contactData(),custom_fields:[patch(3)]}),/Synthetic audit failure/);assert.deepEqual(rollback.state(),beforeContact);
});

test('kind transition preflight is scoped, read-only and fail-closed for historical values/requisites/legacy kind',async()=>{
 const f=fixture(),before=structuredClone(f.state());
 assert.deepEqual(await f.pilot.clientKindTransition(manager,'11'),{id:'11',kind:'Физлицо',allowedKinds:['Организация','ИП','Физлицо']});
 assert.deepEqual(f.state(),before);assert.deepEqual(f.isolations,['RepeatableRead']);
 let start=f.calls.length;await fail(f.pilot.clientKindTransition(manager,'13'),404);assert.deepEqual(f.calls.slice(start),['tx','client-read']);
 start=f.calls.length;await fail(f.pilot.clientKindTransition(manager,'14'),404);assert.deepEqual(f.calls.slice(start),['tx','client-read']);
 start=f.calls.length;await fail(f.pilot.clientKindTransition(viewer,'11'),403);assert.equal(f.calls.length,start);
 f.value(4,'client',11,'hidden historical');assert.deepEqual((await f.pilot.clientKindTransition(manager,'11')).allowedKinds,['Физлицо']);
 f.value(5,'company',12,'archived historical');assert.deepEqual((await f.pilot.clientKindTransition(manager,'12')).allowedKinds,['Организация','ИП']);
 f.state().requisites.add(12n);assert.deepEqual((await f.pilot.clientKindTransition(manager,'12')).allowedKinds,['ИП']);
 f.state().clients.set(11n,{...f.state().clients.get(11n),kind:'Legacy unsupported'});const legacy=await f.pilot.clientKindTransition(manager,'11');assert.deepEqual(legacy,{id:'11',kind:'Legacy unsupported',allowedKinds:[]});
 const noLegacyValues=fixture();noLegacyValues.state().clients.set(11n,{...noLegacyValues.state().clients.get(11n),kind:'Legacy unsupported'});await fail(noLegacyValues.pilot.editClient(manager,'11',noLegacyValues.edit(11,clientData('ИП'),[patch(2)])),409,'CLIENT_EDIT_CONFLICT');
});

test('advisory kind eligibility cannot bypass stale history or target required-field check',async()=>{
 const stale=fixture();assert((await stale.pilot.clientKindTransition(manager,'11')).allowedKinds.includes('ИП'));stale.value(4,'client',11,'written after preflight');
 const old=structuredClone(stale.state());await fail(stale.pilot.editClient(manager,'11',stale.edit(11,clientData('ИП'),[patch(2)])),409,'CLIENT_EDIT_CONFLICT');assert.deepEqual(stale.state(),old);
 const fresh=fixture();assert((await fresh.pilot.clientKindTransition(manager,'11')).allowedKinds.includes('ИП'));await fail(fresh.pilot.editClient(manager,'11',fresh.edit(11,clientData('ИП'))),409,fieldConflict);assert.equal(fresh.state().clients.get(11n).kind,'Физлицо');
 const changed=await fresh.pilot.editClient(manager,'11',fresh.edit(11,clientData('ИП'),[patch(2,'new target value')]));assert.equal(changed.kind,'ИП');assert.deepEqual(fresh.state().values.map(v=>[v.definition_id,v.entity,v.value]),[[2n,'company','new target value']]);assert.equal(fresh.isolations.at(-1),'Serializable');
});
