const a=require('node:assert/strict');const{test}=require('node:test');const fs=require('node:fs');const ts=require('typescript');const{Prisma}=require('@prisma/client');require('reflect-metadata');
const prior=require.extensions['.ts'];require.extensions['.ts']=(m,p)=>{const x=ts.transpileModule(fs.readFileSync(p,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true},reportDiagnostics:true});a.deepEqual(x.diagnostics,[]);m._compile(x.outputText,p)};
let Api,D,guard,redact;try{({DealItemsController:Api,assertManagedDealAmount:guard}=require('../apps/api/src/deal-items.ts'));D=require('../apps/api/src/deal-items-data.ts');({redactIntegrationBodyError:redact}=require('../apps/api/src/integration-settings.ts'))}finally{if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts']}
process.env.SAURES_PILOT_DEMO='1';process.env.DATABASE_URL='postgresql://saures_demo:synthetic-unused@127.0.0.1:55432/saures_demo?schema=saures_pilot';
const req=(id,role)=>({actor:{id:BigInt(id),role,name:'Synthetic user'},digest:String(id),headers:{}}),admin=req('1','admin'),manager=req('2','manager'),foreign=req('3','manager'),viewer=req('2','viewer');
const C='DEAL_ITEMS_CONFLICT',reject=(f,status,code)=>a.rejects(f,e=>e.getStatus?.()===status&&(!code||e.getResponse()?.code===code));
const edit=(revision='0',quantity='2',discount_bp='0',override_unit_minor=null,override_reason=null)=>({revision,quantity,discount_bp,override_unit_minor,override_reason});
const prod=(revision='0',over={})=>({...edit(revision),kind:'product',product_id:'91',column_id:'1',column_revision:'1',price_revision:'1',...over});
const service=(revision='0',over={})=>({...edit(revision),kind:'service',name:'Synthetic service',unit_amount:'1.23',vat_mode:'included',vat_rate:'22',...over});
test('exact major-to-minor conversion, zero suffix, half-up discount, bounds and homogeneous explicit tax basis',()=>{
 a.deepEqual(D.exactUnit('1.230000'),{amount:'1.230000',minor:'123'});a.deepEqual(D.exactUnit('0'),{amount:'0',minor:'0'});
 for(const x of ['1.230001','0.001','01.1','1e2','-1',0.1,'1000000000000'])a.throws(()=>D.exactUnit(x));
 a.equal(D.calcLine('1','1','5000',null),'1');a.equal(D.calcLine('123','2','1250',null),'215');a.equal(D.calcLine('123','4','0','0'),'0');a.throws(()=>D.calcLine('10000000000000','2','0',null));
 a.throws(()=>D.addInput(service('0',{vat_mode:'included',vat_rate:null})));a.throws(()=>D.addInput(service('0',{override_unit_minor:'12',override_reason:null})));a.throws(()=>D.addInput(service('0',{quantity:'1.5'})));
 const snap=D.serviceSnapshot(D.addInput(service())),p={id:'1',kind:'service',product_id:null,column_id:null,snapshot:snap,unit_minor:'123',quantity:'2',discount_bp:'0',override_unit_minor:null,override_reason:null,line_total_minor:'246'};
 a.deepEqual(D.validateLine(p),p);a.deepEqual(D.calcSet([p]),{total_minor:'246',vat_basis:'included'});
 const excluded={...p,id:'2',snapshot:{...snap,vat_mode:'excluded'}};a.throws(()=>D.calcSet([p,excluded]));
});
function fixture({identity=true,required=false,revoked=false}={}){
 let state={deal:{id:41n,owner_id:2n,amount:5000n,stage:'Переговоры',merged_into:null},set:null,items:[],history:[],audit:[]};
 const col={id:1n,code:'price',label:'Synthetic price',currency:'RUB',vat_mode:'included',vat_rate:'22',active:true,revision:1n};
 const price={column_id:1n,amount:'1.23',effective_date:'2026-01-01',source_kind:'manual',source_label:'Synthetic source',source_column:null,last_batch_id:null,revision:1n};
 const p={id:91n,sku:'DEMO-SKU',name:'Synthetic product',active:1n};let failAudit=false;
 const t={
  $queryRaw:async(strings,...args)=>{const q=Prisma.sql(strings,...args),s=q.sql,v=q.values;
   if(/SELECT current_database\(\)/.test(s))return[{ok:identity}];
   if(/FROM pilot_sessions .*FOR SHARE/s.test(s))return revoked?[]:[{digest:v[0]}];if(/FROM pilot_auth_factors/.test(s)||/FROM (pilot_credentials|users).*FOR UPDATE/s.test(s))return[{}];
   if(/SELECT entity FROM saures_pilot.pilot_custom_field_fences/.test(s))return[{entity:v[0]}];
   if(/SELECT d.id,d.owner_id,d.amount,d.stage,p.merged_into/.test(s))return state.deal.id===v[0]&&(v[1]||state.deal.owner_id===v[2])?[state.deal]:[];
   if(/SELECT id,amount FROM saures_pilot.deals/.test(s))return state.deal.id===v[0]?[state.deal]:[];
   if(/SELECT managed,total_minor FROM saures_pilot.pilot_deal_item_sets/.test(s))return state.set?[state.set]:[];
   if(/SELECT .*FROM saures_pilot.pilot_custom_field_definitions WHERE entity=/s.test(s))return required?[{id:7n,entity:'deal',code:'required_value',label:'Required',field_type:'text',required:true,options:[],sort_order:0,active:true,visible:true,revision:1n}]:[];
   if(/SELECT d.id,d.stage FROM saures_pilot.deals d JOIN/.test(s))return [{id:state.deal.id,stage:state.deal.stage}];
   if(/SELECT definition_id,value,revision FROM saures_pilot.pilot_custom_field_values/.test(s))return[];
   if(/SELECT .*FROM saures_pilot.pilot_deal_item_sets WHERE deal_id=/s.test(s))return state.set?[state.set]:[];
   if(/SELECT .*FROM saures_pilot.pilot_deal_items WHERE deal_id=/s.test(s))return state.items.filter(x=>x.deal_id===v[0]&&x.active);
   if(/SELECT id,code,label,currency,vat_mode,vat_rate,active,revision FROM saures_pilot.pilot_catalog_price_columns/.test(s))return v[0]===col.id?[col]:[];
   if(/SELECT id,sku,name,active FROM saures_pilot.products/.test(s))return v[0]===p.id?[p]:[];
   if(/SELECT column_id,amount,effective_date::text AS effective_date/.test(s))return v[0]===p.id&&v[1]===col.id?[price]:[];
   if(/INSERT INTO saures_pilot.pilot_deal_item_sets/.test(s)){const[deal_id,total_minor,managed,actor_id]=v;if(state.set)return[];state.set={deal_id,total_minor,managed,actor_id,revision:1n};return[state.set]}
   if(/UPDATE saures_pilot.pilot_deal_item_sets SET revision=/.test(s)){const[total_minor,managed,actor_id,i,rev]=v;if(!state.set||state.set.deal_id!==i||state.set.revision!==rev)return[];state.set={...state.set,total_minor,managed,actor_id,revision:rev+1n};return[state.set]}
   if(/INSERT INTO saures_pilot.pilot_deal_items\(/.test(s)){const[deal_id,kind,product_id,column_id,snapshot,unit_minor,quantity,discount_bp,override_unit_minor,override_reason,line_total_minor,created_by]=v;const row={id:BigInt(state.items.length+1),deal_id,kind,product_id,column_id,snapshot:JSON.parse(snapshot),unit_minor,quantity,discount_bp,override_unit_minor,override_reason,line_total_minor,created_by,active:true};state.items.push(row);return[row]}
   if(/UPDATE saures_pilot.pilot_deal_items SET quantity=/.test(s)){const[quantity,discount_bp,override_unit_minor,override_reason,line_total_minor,itemId,dealId]=v,item=state.items.find(i=>i.id===itemId&&i.deal_id===dealId&&i.active);if(!item)return[];Object.assign(item,{quantity,discount_bp,override_unit_minor,override_reason,line_total_minor});return[item]}
   if(/SELECT id,item_id,action,set_revision/.test(s))return state.history.slice().reverse();
   a.fail('unexpected SQL '+s);
  },
  $executeRaw:async(strings,...args)=>{const q=Prisma.sql(strings,...args),s=q.sql,v=q.values;
   if(/UPDATE saures_pilot.deals SET amount=/.test(s)){const[amount,updated,id,owner,stage,old]=v;if(state.deal.id!==id||state.deal.owner_id!==owner||state.deal.stage!==stage||state.deal.amount!==old)return 0;state.deal={...state.deal,amount,updated};return 1}
   if(/UPDATE saures_pilot.pilot_deal_items SET active=false/.test(s)){const[itemId,dealId]=v,item=state.items.find(i=>i.id===itemId&&i.deal_id===dealId&&i.active);if(!item)return 0;item.active=false;return 1}
   if(/INSERT INTO saures_pilot.pilot_deal_item_history/.test(s)){const[deal_id,item_id,action,before_state,after_state,actor_id,set_revision]=v;state.history.push({id:BigInt(state.history.length+1),deal_id,item_id,action,before_state:JSON.parse(before_state),after_state:JSON.parse(after_state),actor_id,set_revision,created_at:new Date()});return 1}
   a.fail('unexpected SQL '+s);
  },
  meta:{findUnique:async()=>({value:'demo'})},pilotSession:{findUnique:async({where})=>({user_id:BigInt(where.digest),expires_at:new Date('2099-01-01')})},user:{findUnique:async({where})=>({...([admin,manager,foreign].find(r=>r.actor.id===where.id)?.actor),active:1n})},
  pilotAudit:{create:async({data})=>{if(failAudit)throw Error('Synthetic audit failure');state.audit.push(data)}}
 };
 const db={$transaction:async(fn,opts)=>{a.equal(opts.isolationLevel,'Serializable');const before=structuredClone(state);try{return await fn(t)}catch(e){state=before;throw e}}};
 return{api:new Api(db),state:()=>state,t,col,price,p,failAudit:v=>{failAudit=v}};
}
test('frozen catalog price, independent legacy amount until one explicit adopt, managed sync and soft remove with atomic history',async()=>{
 const f=fixture(),api=f.api;
 const initial=await api.read(manager,'41');a.equal(initial.revision,'0');a.equal(initial.legacy_amount,'5000');a.equal(initial.total_minor,'0');a.equal(initial.managed,false);
 const created=await api.create(manager,'41',prod());a.equal(created.revision,'1');a.equal(created.total_minor,'246');a.equal(created.legacy_amount,'5000');a.equal(created.items[0].snapshot.source_amount,'1.23');
 f.price.amount='8.88';f.price.revision=2n;f.col.label='Changed later';f.col.revision=2n;
 const edited=await api.update(manager,'41','1',edit('1','3','5000'));a.equal(edited.total_minor,'185');a.equal(edited.legacy_amount,'5000');a.deepEqual(edited.items[0].snapshot,created.items[0].snapshot);
 const before=structuredClone(f.state());await reject(()=>api.update(manager,'41','1',edit('1')),409,C);await reject(()=>api.adopt(manager,'41',{revision:'2',expected_amount:'4999'}),409,C);a.deepEqual(f.state(),before);
 const adopted=await api.adopt(manager,'41',{revision:'2',expected_amount:'5000'});a.equal(adopted.managed,true);a.equal(adopted.legacy_amount,'185');a.equal(adopted.revision,'3');a.equal(adopted.amount_matches,true);
 await reject(()=>guard(f.t,41n,185n,99n),409,C);await guard(f.t,41n,185n,185n);
 const noOp=await api.update(manager,'41','1',edit('3','3','5000'));a.equal(noOp.revision,'3');
 const over=await api.update(manager,'41','1',edit('3','3','0','77','Synthetic approved override'));a.equal(over.total_minor,'231');a.equal(over.legacy_amount,'231');a.equal(over.items[0].unit_minor,'123');a.equal(over.items[0].override_unit_minor,'77');
 const removed=await api.remove(manager,'41','1',{revision:'4'});a.equal(removed.total_minor,'0');a.equal(removed.legacy_amount,'0');a.equal(removed.managed,true);a.equal(removed.items.length,0);a.equal(f.state().items[0].active,false);
 const history=await api.history(manager,'41',undefined);a.deepEqual(history.rows.map(x=>x.action),['remove','update','adopt','update','create']);a.equal(history.rows.at(-1).before.revision,'0');a.equal(history.rows[0].after.item,null);
});
test('stale/unsupported source, mixed VAT, foreign/closed/required denial and audit-failure rollback',async()=>{
 const f=fixture(),api=f.api,before=structuredClone(f.state());
 await reject(()=>api.create(manager,'41',prod('0',{price_revision:'2'})),409,C);await reject(()=>api.create(foreign,'41',prod()),404);await reject(()=>api.create(viewer,'41',prod()),403);a.deepEqual(f.state(),before);
 f.price.amount='1.230001';await reject(()=>api.create(manager,'41',prod()),409,C);f.price.amount='1.23';f.col.currency='USD';await reject(()=>api.create(manager,'41',prod()),409,C);f.col.currency='RUB';
 await api.create(manager,'41',service());const active=structuredClone(f.state());await reject(()=>api.create(manager,'41',service('1',{vat_mode:'excluded'})),409,C);a.deepEqual(f.state(),active);
 f.failAudit(true);await reject(()=>api.adopt(manager,'41',{revision:'1',expected_amount:'5000'}),500);a.deepEqual(f.state(),active);f.failAudit(false);
 f.state().deal.stage='Успешна';const closed=structuredClone(f.state());await reject(()=>api.remove(manager,'41','1',{revision:'1'}),409,C);a.deepEqual(f.state(),closed);a.equal((await api.read(manager,'41')).editable,false);
 await reject(()=>fixture({required:true}).api.create(manager,'41',service()),409,'CUSTOM_FIELD_CONFLICT');
 for(const [opts,status] of [[{identity:false},403],[{revoked:true},401]])await reject(()=>fixture(opts).api.create(manager,'41',service()),status);
});
test('malformed items JSON parser response redacts generated source sentinel',async()=>{
 const {Readable}=require('node:stream'),{EventEmitter}=require('node:events'),json=require('express').json,sentinel=require('node:crypto').randomBytes(24).toString('hex');
 const bytes=Buffer.from('{"name":'+sentinel+'}'),request=Readable.from([bytes]);request.headers={'content-type':'application/json','content-length':String(bytes.length)};request.method='POST';request.path='/api/pilot/sales/deals/41/items';
 const res=new EventEmitter();res.setHeader=()=>{};let reply='';res.end=x=>{reply=x};const error=await new Promise(resolve=>json({limit:'3mb'})(request,res,resolve));
 a.ok(error);let forwarded=false;redact(error,request,res,()=>{forwarded=true});a.equal(forwarded,false);a.equal(res.statusCode,400);a.equal(reply.includes(sentinel),false);
});
