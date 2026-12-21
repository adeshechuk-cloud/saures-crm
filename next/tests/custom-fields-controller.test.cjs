const assert=require('node:assert/strict');const {test}=require('node:test');const fs=require('node:fs');const ts=require('typescript');const {Prisma}=require('@prisma/client');require('reflect-metadata');
const prior=require.extensions['.ts'];require.extensions['.ts']=(m,p)=>{const a=ts.transpileModule(fs.readFileSync(p,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});assert.deepEqual(a.diagnostics,[]);m._compile(a.outputText,p)};
let Api,core;try{({CustomFieldsController:Api}=require('../apps/api/src/custom-fields.ts'));core=require('../packages/core/custom-field-schema.ts')}finally{if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts']}
process.env.SAURES_PILOT_DEMO='1';process.env.DATABASE_URL='postgresql://saures_demo:synthetic-unused@127.0.0.1:55432/saures_demo?schema=saures_pilot';
const req=(id,role)=>({actor:{id:BigInt(id),role,name:'Synthetic user'},digest:String(id),headers:{}}),admin=req('1','admin'),manager=req('2','manager'),foreign=req('3','manager'),viewer=req('4','viewer');
const config={label:'Fixture',type:'text',required:false,options:[],sort_order:2};const reject=(f,status,code)=>assert.rejects(f,e=>e.getStatus?.()===status&&(!code||e.getResponse()?.code===code));const conflict='CUSTOM_FIELD_CONFLICT';
function fixture({identity=true,mode='demo',revoked=false}={}){
 let state={defs:[],values:[],audit:[]};let failAudit=false;const records={client:[{id:11n,owner:2n},{id:13n,owner:3n}],company:[{id:12n,owner:2n}],contact:[{id:21n,owner:2n},{id:22n,owner:3n}],lead:[{id:31n,owner:2n,status:'Новый'},{id:32n,owner:2n,status:'Конвертирован'},{id:33n,owner:2n,status:'Отклонён'}],deal:[{id:41n,owner:2n,stage:'Переговоры'},{id:42n,owner:2n,stage:'Успешна'},{id:43n,owner:2n,stage:'Проиграна'}]};
 const match=(d,e,id)=>d.entity===e&&d.entity_id===id;const searches=[];
 const decimalUnits=v=>{const negative=v.startsWith('-'),[whole,fraction='']=v.replace(/^-/,'').split('.');return (BigInt(whole)*1000000n+BigInt(fraction.padEnd(6,'0')))*(negative?-1n:1n)};
 const tx={
  $queryRaw:async(strings,...args)=>{const q=Prisma.sql(strings,...args),s=q.sql,a=q.values;
   if(/SELECT current_database\(\)/.test(s))return [{ok:identity}];if(/FROM pilot_sessions .*FOR SHARE/s.test(s))return revoked?[]:[{digest:a[0]}];if(/FROM pilot_auth_factors/.test(s)||/FROM (pilot_credentials|users).*FOR UPDATE/s.test(s))return[{}];
   if(/SELECT entity FROM saures_pilot.pilot_custom_field_fences/.test(s)||/UPDATE saures_pilot.pilot_custom_field_fences/.test(s))return [{entity:a[0]}];
   if(/SELECT EXISTS\(SELECT 1 FROM/.test(s)){const e=s.includes('pilot_client_contacts')?'contact':s.includes('saures_pilot.leads')?'lead':s.includes('saures_pilot.deals')?'deal':s.includes("kind='Физлицо'")?'client':'company';return [{missing:records[e].filter(r=>e==='lead'?['Новый','Квалифицирован'].includes(r.status):e==='deal'?!['Успешна','Проиграна'].includes(r.stage):true).some(r=>!state.values.some(v=>v.definition_id===a.at(-1)&&v.entity_id===r.id&&v.value!==null))}]}
   if(/SELECT v.value FROM saures_pilot.pilot_custom_field_values v JOIN/.test(s)){const e=s.includes('pilot_client_contacts')?'contact':s.includes('saures_pilot.leads')?'lead':s.includes('saures_pilot.deals')?'deal':s.includes("kind='Физлицо'")?'client':'company';return state.values.filter(v=>v.definition_id===a[0]&&records[e].some(r=>r.id===v.entity_id&&(e==='lead'?['Новый','Квалифицирован'].includes(r.status):e==='deal'?!['Успешна','Проиграна'].includes(r.stage):true)))}
   if(/FOR SHARE/.test(s)){const e=s.includes('pilot_client_contacts')?'contact':s.includes('saures_pilot.leads')?'lead':s.includes('saures_pilot.deals')?'deal':a[3]?'client':'company';return records[e].filter(x=>x.id===a[0]&&(a[1]||x.owner===a[2]))}
   if(/SELECT .*FROM saures_pilot.pilot_custom_field_definitions WHERE entity=/s.test(s))return state.defs.filter(d=>d.entity===a[0]&&(a[1]||(d.active&&d.visible)));
   if(/SELECT .*FROM saures_pilot.pilot_custom_field_definitions WHERE id=/s.test(s))return state.defs.filter(d=>d.id===a[0]);
   if(/INSERT INTO saures_pilot.pilot_custom_field_definitions/.test(s)){const [entity,code,label,field_type,required,options,sort_order]=a;if(state.defs.some(d=>d.entity===entity&&d.code===code))return[];const d={id:BigInt(state.defs.length+1),entity,code,label,field_type,required,options:JSON.parse(options),sort_order,active:true,visible:true,revision:1n};state.defs.push(d);return[d]}
   if(/UPDATE saures_pilot.pilot_custom_field_definitions SET label=/.test(s)){const [label,field_type,required,options,sort_order,i,rev]=a,d=state.defs.find(d=>d.id===i&&d.revision===rev&&d.active);if(!d)return[];Object.assign(d,{label,field_type,required,options:JSON.parse(options),sort_order,revision:d.revision+1n});state.values.filter(v=>v.definition_id===i).forEach(v=>v.field_type=field_type);return[d]}
   if(/UPDATE saures_pilot.pilot_custom_field_definitions SET active=/.test(s)){const [active,i,revision,old]=a,d=state.defs.find(d=>d.id===i&&d.revision===revision&&d.active===old);if(!d)return[];Object.assign(d,{active,revision:d.revision+1n});return[d]}
   if(/UPDATE saures_pilot.pilot_custom_field_definitions SET visible=/.test(s)){const [visible,i,revision,old]=a,d=state.defs.find(d=>d.id===i&&d.revision===revision&&d.active&&d.visible===old);if(!d)return[];Object.assign(d,{visible,revision:d.revision+1n});return[d]}
   if(/SELECT value FROM saures_pilot.pilot_custom_field_values/.test(s))return state.values.filter(v=>v.definition_id===a[0]);
   if(/SELECT definition_id,value,revision FROM/.test(s))return state.values.filter(v=>v.definition_id===a[0]&&v.entity_id===a[1]);
   if(/SELECT v.definition_id,v.value,v.revision/.test(s))return state.values.filter(v=>match(v,a[0],a[1])&&state.defs.some(d=>d.id===v.definition_id&&d.active&&d.visible));
   if(/SELECT r.id,r.parent_client_id,v.value,v.revision/.test(s)){
    searches.push({sql:s,args:a});assert.match(s,/f.active AND f.visible AND f.revision=\?/);assert.match(s,/WHERE \(\? OR r.owner_id=\?\) AND/);assert.match(s,/NULLS LAST,r.id ASC OFFSET \? LIMIT 51/);
    const [e,di,dr,isAdmin,owner]=a,d=state.defs.find(d=>d.id===di&&d.revision===dr&&d.visible&&d.active);assert.ok(d);
    let rows=state.values.filter(v=>v.definition_id===di&&v.entity===e).flatMap(v=>{const r=records[e].find(x=>x.id===v.entity_id&&(isAdmin||x.owner===owner));return r?[{id:r.id,parent_client_id:e==='contact'?11n:null,value:v.value,revision:v.revision}]:[]});
    if(s.includes('strpos(lower'))rows=rows.filter(v=>typeof v.value==='string'&&v.value.toLowerCase().includes(a[5].toLowerCase()));
    else if(s.includes("END=?::numeric"))rows=rows.filter(v=>v.value!==null&&decimalUnits(v.value)===decimalUnits(a[5]));
    else if(s.includes("v.value='null'::jsonb)"))rows=rows.filter(v=>v.value===null);
    else if(s.includes('v.value=?::jsonb'))rows=rows.filter(v=>JSON.stringify(v.value)===a[5]);
    const sortValue=v=>d.field_type==='number'?decimalUnits(v):d.field_type==='integer'?BigInt(v):typeof v==='string'?v.toLowerCase():JSON.stringify(v),direction=s.includes('DESC NULLS LAST')?-1:1;
    rows.sort((a,b)=>{if(a.value===null||b.value===null){if(a.value!==b.value)return a.value===null?1:-1}else{const x=sortValue(a.value),y=sortValue(b.value);if(x!==y)return (x<y?-1:1)*direction}return a.id<b.id?-1:a.id>b.id?1:0});return rows.slice(a.at(-1),a.at(-1)+51);
   }
   if(/INSERT INTO saures_pilot.pilot_custom_field_values/.test(s)){const [definition_id,entity,entity_id,field_type,client_id,contact_id,lead_id,deal_id,encoded]=a;if(state.values.some(v=>v.definition_id===definition_id&&v.entity_id===entity_id))return[];assert.equal([client_id,contact_id,lead_id,deal_id].filter(v=>v!==null).length,1);const v={definition_id,entity,entity_id,field_type,client_id,contact_id,lead_id,deal_id,value:JSON.parse(encoded),revision:1n};state.values.push(v);return[v]}
   if(/UPDATE saures_pilot.pilot_custom_field_values SET value=/.test(s)){const [encoded,d,i,rev]=a,v=state.values.find(v=>v.definition_id===d&&v.entity_id===i&&v.revision===rev);if(!v)return[];v.value=JSON.parse(encoded);v.revision++;return[v]}
   assert.fail('Unexpected SQL '+s);
  },meta:{findUnique:async()=>({value:mode})},pilotSession:{findUnique:async({where})=>({user_id:BigInt(where.digest),expires_at:new Date('2099-01-01')})},user:{findUnique:async({where})=>({...([admin,manager,foreign,viewer].find(r=>r.actor.id===where.id)?.actor),active:1n})},pilotAudit:{create:async({data})=>{if(failAudit)throw Error('fixture rollback');state.audit.push(data)}}};
 const db={$transaction:async(fn,opts)=>{assert.equal(opts.isolationLevel,'Serializable');const before=structuredClone(state);try{return await fn(tx)}catch(e){state=before;throw e}}};
 return {api:new Api(db),state:()=>state,failAudit:v=>{failAudit=v},searches,addRecord:(e,id,owner=2n)=>records[e].push({id,owner})};
}
const create=(f,e='client',code='fixture',c=config)=>f.api.create(admin,{entity:e,code,...c});
const set=(f,e,id,d,val,vr='0',dr=d.revision,r=manager)=>f.api.save(r,e,id,d.id,{definition_revision:dr,value_revision:vr,value:val});
test('all nine types and bounded options: strict scalar/array/date/link/decimal contracts',()=>{
 const samples=[['text','ok',['a\nb',1]],['multiline','a\nb',[1]],['integer',42,[1.5,'42',Number.MAX_SAFE_INTEGER+1]],['number','-999999999999.123456',[1.2,'1e2','01','-0.00','1.1234567','1000000000000','+1','1.']],['boolean',false,[0,'false']],['date','2028-02-29',['2027-02-29','2028-02-30']],['select','A',['a',['A']]],['multiselect',['A','B'],[['A','A'],[],['X'],'A']],['link','https://example.invalid/path',['javascript:alert(1)','https://u:p@example.invalid','https://example.invalid/a b']]];
 for(const [type,good,bad] of samples){const c=core.pilotFieldConfig({...config,type,options:['select','multiselect'].includes(type)?['A','B']:[]});assert.ok(core.acceptsPilotFieldValue(c,good),type);assert.ok(core.acceptsPilotFieldValue(c,null));for(const value of bad)assert.equal(core.acceptsPilotFieldValue(c,value),false,type);assert.equal(core.acceptsPilotFieldValue({...c,required:true},null),false)}
 for(const code of ['id','owner_id','__proto__','name','constructor'])assert.throws(()=>core.pilotFieldCode(code));assert.throws(()=>core.pilotFieldConfig({...config,type:'select',options:['A','A']}));assert.throws(()=>core.pilotFieldConfig({...config,type:'text',options:['A']}));assert.throws(()=>core.pilotFieldConfig({...config,sort_order:10000}));
});
test('only actual scoped record/entity/role can read and write, value and definition revisions CAS; audit atomic',async()=>{
 const f=fixture();await reject(()=>f.api.create(manager,{entity:'client',code:'fixture',...config}),403);await reject(()=>f.api.list(viewer,'client'),403);
 for(const [e,i] of [['client','11'],['company','12'],['contact','21'],['lead','31'],['deal','41']]){
  const d=await create(f,e);assert.equal(d.revision,'1');assert.equal((await f.api.read(manager,e,i)).fields[0].value_revision,'0');await reject(()=>set(f,e,i,d,'v','0','2'),409,conflict);await reject(()=>set(f,e,i,d,9),400);await reject(()=>set(f,e,i,d,'v','0','1',foreign),404);await reject(()=>f.api.read(viewer,e,i),403);
  const v=await set(f,e,i,d,'actual');assert.equal(v.value_revision,'1');assert.deepEqual((await f.api.read(manager,e,i)).fields[0],v);await reject(()=>set(f,e,i,d,'stale'),409,conflict);assert.equal((await set(f,e,i,d,'actual','1')).value_revision,'1');
 }
 await reject(()=>f.api.read(manager,'company','11'),404);await reject(()=>f.api.read(manager,'client','12'),404);await reject(()=>f.api.read(manager,'contact','99'),404);
 const d=(await f.api.list(admin,'client'))[0];f.failAudit(true);const before=structuredClone(f.state());await assert.rejects(()=>set(f,'client','11',d,'new','1'),/fixture rollback/);assert.deepEqual(f.state(),before);
});
test('archive preserves typed values, no access/write while archived; incompatible change and required gap reject without audit',async()=>{
 const f=fixture();await reject(()=>create(f,'client','must_fill',{...config,required:true}),409,conflict);const d=await create(f);const v=await set(f,'client','11',d,'text');
 await reject(()=>f.api.update(admin,d.id,{revision:'1',...config,type:'integer'}),409,conflict);await reject(()=>f.api.update(admin,d.id,{revision:'1',...config,required:true}),409,conflict);
 const archive=await f.api.archive(admin,d.id,{revision:'1'});assert.equal(archive.active,false);assert.equal(archive.revision,'2');assert.deepEqual((await f.api.read(manager,'client','11')).fields,[]);await reject(()=>set(f,'client','11',archive,'hidden','1'),409,conflict);await reject(()=>f.api.restore(admin,d.id,{revision:'1'}),409,conflict);await reject(()=>create(f),409,conflict);
 const restored=await f.api.restore(admin,d.id,{revision:'2'});assert.equal(restored.active,true);assert.equal((await f.api.read(manager,'client','11')).fields[0].value,v.value);const cleared=await set(f,'client','11',restored,null,'1');assert.equal(cleared.value_revision,'2');assert.equal(cleared.value,null);
 const selected=await create(f,'company','selected',{...config,type:'multiselect',options:['A','B']});await set(f,'company','12',selected,['B']);await reject(()=>f.api.update(admin,selected.id,{...config,type:'multiselect',options:['A'],revision:'1'}),409,conflict);
 const company=await create(f,'company','must');await set(f,'company','12',company,'value');const required=await f.api.update(admin,company.id,{...config,required:true,revision:'1'});await reject(()=>set(f,'company','12',required,null,'1'),400);
});
test('actual synthetic runtime identity and actor reauthorization required',async()=>{
 for(const opts of [{identity:false},{mode:'other'}]){const f=fixture(opts);await reject(()=>create(f),403);assert.equal(f.state().defs.length,0)}const f=fixture({revoked:true});await reject(()=>create(f),401);assert.equal(f.state().defs.length,0);
});
test('terminal sales records remain readable but custom writes fail before any mutation or audit, including admin',async()=>{
 const f=fixture(),lead=await create(f,'lead'),deal=await create(f,'deal');
 for(const [e,i,d] of [['lead','32',lead],['lead','33',lead],['deal','42',deal],['deal','43',deal]]){
  assert.equal((await f.api.read(manager,e,i)).fields[0].value_revision,'0');const before=structuredClone(f.state());for(const r of [manager,admin])await reject(()=>set(f,e,i,d,'blocked','0','1',r),409,conflict);assert.deepEqual(f.state(),before);
 }
});
const query=(f,d,opts={},r=manager)=>f.api.search(r,{entity:d.entity,definition_id:d.id,definition_revision:d.revision,operator:'all',value:null,sort:'asc',page:'1',...opts});
test('exact decimal stored without coercion; scoped numeric equality and sort precede page, explicit null only',async()=>{
 const f=fixture(),d=await create(f,'client','decimal',{...config,type:'number'});assert.equal(d.visible,true);assert.equal((await set(f,'client','11',d,'1.200000')).value,'1.200000');await set(f,'client','13',d,'999.99','0','1',foreign);
 f.addRecord('client',14n);await set(f,'client','14',d,'-2.000001');f.addRecord('client',15n);await set(f,'client','15',d,null);f.addRecord('client',16n); // missing value intentionally absent
 let result=await query(f,d);assert.deepEqual(result.rows.map(r=>[r.id,r.value]),[['14','-2.000001'],['11','1.200000'],['15',null]]);assert.equal(result.has_more,false);assert.deepEqual((await query(f,d,{sort:'desc'})).rows.map(r=>r.id),['11','14','15']);
 assert.deepEqual((await query(f,d,{operator:'equals',value:'1.2'})).rows.map(r=>r.id),['11']);assert.deepEqual((await query(f,d,{operator:'equals',value:null})).rows.map(r=>r.id),['15']);assert.equal((await query(f,d,{},admin)).rows.length,4);
 for(const opts of [{operator:'equals',value:1.2},{operator:'contains',value:'1'},{page:'01'},{sort:'raw SQL'},{entity:'company'}])await reject(()=>query(f,d,opts),opts.entity?404:400);
 await reject(()=>query(f,d,{definition_revision:'2'}),409,conflict);await reject(()=>query(f,d,{},viewer),403);assert.match(f.searches[0].sql,/CASE WHEN v.field_type='number'.*::numeric END/);assert.ok(!f.searches[0].sql.includes('1.200000'));
 for(let i=100n;i<152n;i++){f.addRecord('client',i);await set(f,'client',String(i),d,'3.000000')};result=await query(f,d);assert.equal(result.rows.length,50);assert.equal(result.has_more,true);const page2=await query(f,d,{page:'2'});assert.equal(page2.rows.length,5);assert.equal(page2.has_more,false);assert.equal(page2.rows.at(-1).id,'15');
 const integer=await create(f,'company','legacyint',{...config,type:'integer'});await set(f,'company','12',integer,12);await reject(()=>f.api.update(admin,integer.id,{...config,type:'number',revision:'1'}),409,conflict);
});
test('visibility independently retained on archive/restore; hidden value not read/search/save; required show checks missing',async()=>{
 const f=fixture(),d=await create(f,'company','required_text');await set(f,'company','12',d,'literal %_');const required=await f.api.update(admin,d.id,{...config,required:true,revision:'1'});
 assert.deepEqual((await query(f,required,{operator:'contains',value:'%_'})).rows.map(r=>r.id),['12']);assert.ok(!f.searches.at(-1).sql.includes('%_'));const hidden=await f.api.hide(admin,d.id,{revision:'2'});assert.equal(hidden.active,true);assert.equal(hidden.visible,false);assert.deepEqual(await f.api.searchDefinitions(manager,'company'),[]);assert.deepEqual((await f.api.read(manager,'company','12')).fields,[]);await reject(()=>set(f,'company','12',hidden,'changed','1'),409,conflict);await reject(()=>query(f,hidden),404);await reject(()=>f.api.show(admin,d.id,{revision:'2'}),409,conflict);
 const archived=await f.api.archive(admin,d.id,{revision:'3'});assert.equal(archived.visible,false);await reject(()=>f.api.show(admin,d.id,{revision:'4'}),409,conflict);f.addRecord('company',17n);const restored=await f.api.restore(admin,d.id,{revision:'4'});assert.equal(restored.visible,false);await reject(()=>f.api.show(admin,d.id,{revision:'5'}),409,conflict);const optional=await f.api.update(admin,d.id,{...config,required:false,revision:'5'});const shown=await f.api.show(admin,d.id,{revision:optional.revision});assert.equal(shown.visible,true);assert.equal((await f.api.read(manager,'company','12')).fields[0].value,'literal %_');assert.equal((await f.api.searchDefinitions(manager,'company')).length,1);assert.equal((await query(f,shown)).rows.length,1);
});
