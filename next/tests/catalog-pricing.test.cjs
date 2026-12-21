const a=require('node:assert/strict');const{test}=require('node:test');const fs=require('node:fs');const ts=require('typescript');const{Prisma}=require('@prisma/client');require('reflect-metadata');
const prior=require.extensions['.ts'];require.extensions['.ts']=(m,p)=>{const x=ts.transpileModule(fs.readFileSync(p,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true},reportDiagnostics:true});a.deepEqual(x.diagnostics,[]);m._compile(x.outputText,p)};
let Api,D,redact;try{({CatalogPricingController:Api}=require('../apps/api/src/catalog-pricing.ts'));D=require('../apps/api/src/catalog-pricing-data.ts');({redactIntegrationBodyError:redact}=require('../apps/api/src/integration-settings.ts'))}finally{if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts']}
process.env.SAURES_PILOT_DEMO='1';process.env.DATABASE_URL='postgresql://saures_demo:synthetic-unused@127.0.0.1:55432/saures_demo?schema=saures_pilot';
const req=(id,role)=>({actor:{id:BigInt(id),role,name:'Synthetic user'},digest:String(id),headers:{}}),admin=req('1','admin'),manager=req('2','manager'),viewer=req('3','viewer');
const C='CATALOG_PRICING_CONFLICT',reject=(f,status,code)=>a.rejects(f,e=>e.getStatus?.()===status&&(!code||e.getResponse()?.code===code));
const column={id:'1',code:'retail_source',label:'Synthetic price',currency:'RUB',vat_mode:'included',vat_rate:'22',revision:'1',active:true};
const row=(sku='DEMO-CAT-1',name='Synthetic item',prices=['42.120000'])=>({sku,name,category:'Synthetic category',prices});
const source=(rows=[row()],over={})=>({source_mode:'synthetic',source_label:'Synthetic source',effective_date:'2026-01-01',columns:[{source_column:'Synthetic source price',column_id:'1',column_revision:'1'}],rows,...over});
const product={requested_sku:'DEMO-CAT-1',id:'91',sku:'DEMO-CAT-1',name:'Synthetic item',active:true};
const uuid=()=>require('node:crypto').randomUUID();
test('synthetic candidate draft preserves named-column metadata and does not fabricate legacy product fields',()=>{
 const s=D.importSource(source([row('DEMO-NEW-1','Synthetic candidate',['42.120000'])])),plan=D.buildPlan(s,[column],[],new Map(),'2026-01-02');
 a.equal(plan.can_apply,false);a.deepEqual(plan.rows[0].issues,['NEW_CANDIDATE']);
 const d=D.createDraftCandidates(s,plan,[column]);
 a.deepEqual(d,[{sku:'DEMO-NEW-1',name:'Synthetic candidate',category:'Synthetic category',prices:[{
  source_column:'Synthetic source price',column_id:'1',column_revision:'1',column_code:'retail_source',column_label:'Synthetic price',
  currency:'RUB',vat_mode:'included',vat_rate:'22',amount:'42.120000'}]}]);
 a.deepEqual(D.draftCandidates(JSON.parse(JSON.stringify(d))),d);
 a.equal(Object.hasOwn(d[0],'stock'),false);a.equal(Object.hasOwn(d[0],'dealer'),false);
 const real={...s,source_mode:'real_preflight'};a.throws(()=>D.createDraftCandidates(real,D.buildPlan(real,[column],[],new Map(),'2026-01-02'),[column]));
 const dup=D.importSource(source([row('DEMO-NEW-1'),row('DEMO-NEW-1')]));a.throws(()=>D.createDraftCandidates(dup,D.buildPlan(dup,[column],[],new Map(),'2026-01-02'),[column]));
 const unknown={...column,vat_mode:'unknown',vat_rate:null};a.throws(()=>D.createDraftCandidates(s,D.buildPlan(s,[unknown],[],new Map(),'2026-01-02'),[unknown]));
 const blank=D.importSource(source([row('DEMO-NEW-2','Blank candidate',[null])]));a.equal(D.createDraftCandidates(blank,D.buildPlan(blank,[column],[],new Map(),'2026-01-02'),[column])[0].prices[0].amount,null);
 const bare=D.importSource(source([row('DEMO-')]));a.throws(()=>D.createDraftCandidates(bare,D.buildPlan(bare,[column],[],new Map(),'2026-01-02'),[column]));
});
test('bounded source mapping preserves arbitrary header, exact decimals, blank prices and 190×7 source rows without writes',()=>{
 const labels=['РРЦ','1','2','3','4','5','Д'];
 const input=source(Array.from({length:190},(_,i)=>row('SOURCE-SKU-'+i,'Source item '+i,['123.00',null,'0','1.2','2','3','4'])),{source_mode:'real_preflight',columns:labels.map((source_column,i)=>({source_column,column_id:String(i+1),column_revision:'1'}))});
 const parsed=D.importSource(input),defs=labels.map((label,i)=>({...column,id:String(i+1),code:'p'+i,label}));
 const plan=D.buildPlan(parsed,defs,[],new Map(),'2026-12-21');a.equal(plan.rows.length,190);a.equal(plan.summary.held,190);a.equal(plan.can_apply,false);a.equal(plan.rows[0].prices[0].amount,'123.00');a.equal(plan.rows[0].prices[1].amount,null);a.equal(plan.rows[0].prices[1].status,'blank');a.equal(plan.rows[0].prices[2].amount,'0');
 a.equal(D.importSource(source([row('SOURCE-LONG','x'.repeat(555),['5'])],{source_mode:'real_preflight'})).rows[0].name.length,555);
 a.throws(()=>D.importSource(source([row('DEMO-LONG','x'.repeat(555),['5'])])));
 for(const amount of ['01','1e2','1.0000000','-1','1,2',42,undefined])a.throws(()=>D.priceAmount(amount));
 for(const price of [null,'0','123.00'])a.equal(D.importSource(source([row(undefined,undefined,[price])])).rows[0].prices[0],price);
 for(const bad of [{...source(),columns:[source().columns[0],source().columns[0]]},{...source(),rows:[row(undefined,undefined,[])]},{...source(),effective_date:'2026-02-30'},{...source(),rows:[{...row(),dealer_price:'0'}]}])a.throws(()=>D.importSource(bad));
 a.throws(()=>D.columnConfig({code:'x',label:'X',currency:'rub',vat_mode:'included',vat_rate:'22'}));a.throws(()=>D.columnConfig({code:'x',label:'X',currency:'RUB',vat_mode:'none',vat_rate:'22'}));a.throws(()=>D.columnConfig({code:'x',label:'X',currency:'RUB',vat_mode:'included',vat_rate:'100.01'}));
});
test('dry-run holds duplicate/ambiguous/new/inactive/name mismatch/newer dates; exact hash binds current revision',()=>{
 const plan=(src,matches=[product],prices=new Map(),defs=[column])=>D.buildPlan(D.importSource(src),defs,matches,prices,'2026-12-21');
 const ready=plan(source());a.equal(ready.can_apply,true);a.equal(ready.summary.changes,1);
 const priced={...D.emptyPrice('1'),amount:'42.120000',effective_date:'2026-01-01',source_kind:'manual',source_label:'prior',revision:'1'};
 const unchanged=plan(source(),[product],new Map([['91/1',priced]]));a.equal(unchanged.summary.changes,0);a.notEqual(unchanged.plan_hash,ready.plan_hash);
 const stale=plan(source(),[product],new Map([['91/1',{...priced,effective_date:'2026-02-01'}]]));a.ok(stale.rows[0].issues.includes('NEWER_PRICE'));
 for(const [src,matches,issue] of [[source([row(),row('demo-cat-1')]),[product],'DUPLICATE_SKU'],[source(),[product,{...product,id:'92',sku:'demo-cat-1'}],'AMBIGUOUS_SKU'],[source(),[],'NEW_CANDIDATE'],[source(),[{...product,name:'Wrong item'}],'NAME_MISMATCH'],[source(),[{...product,active:false}],'INACTIVE_PRODUCT']]){const p=plan(src,matches);a.equal(p.can_apply,false);a.ok(p.rows[0].issues.includes(issue))}
 a.ok(plan(source([row()],{effective_date:'2099-01-01'})).rows[0].issues.includes('FUTURE_DATE'));a.ok(plan(source(),[product],new Map(),[{...column,vat_mode:'unknown',vat_rate:null}]).rows[0].issues.includes('UNKNOWN_VAT'));
});
function fixture({identity=true,revoked=false}={}){
 let state={cols:[{...column,id:1n,revision:1n}],prices:[],batches:[],history:[],audit:[],drafts:[],promotions:[],archives:[],referenced:false};
 const products=[{id:91n,sku:'DEMO-CAT-1',name:'Synthetic item',category:'Legacy category',retail:10n,dealer:9n,stock:5n,active:1n,description:'',created:'',updated:''},{id:92n,sku:'DEMO-CAT-2',name:'Synthetic item 2',category:'Legacy category',retail:20n,dealer:18n,stock:7n,active:1n,description:'',created:'',updated:''}];let failAudit=false;
 const tx={
  $queryRaw:async(strings,...args)=>{const q=Prisma.sql(strings,...args),s=q.sql,v=q.values;
   if(/SELECT current_database\(\)/.test(s))return[{ok:identity}];
   if(/FROM pilot_sessions .*FOR SHARE/s.test(s))return revoked?[]:[{digest:v[0]}];if(/FROM pilot_auth_factors/.test(s)||/FROM (pilot_credentials|users).*FOR UPDATE/s.test(s))return[{}];
   if(/SELECT .*FROM saures_pilot.pilot_catalog_price_columns WHERE id IN/s.test(s))return state.cols.filter(c=>v.includes(c.id));
   if(/SELECT .*FROM saures_pilot.pilot_catalog_price_columns WHERE id=/s.test(s))return state.cols.filter(c=>c.id===v[0]);
   if(/SELECT .*FROM saures_pilot.pilot_catalog_price_columns WHERE \(/s.test(s))return state.cols.filter(c=>v[0]||c.active);
   if(/SELECT r.sku AS requested_sku/.test(s))return v.flatMap(sku=>products.filter(p=>p.sku.toLowerCase()===sku.toLowerCase()).map(p=>({...p,requested_sku:sku})));
   if(/SELECT \* FROM saures_pilot.products WHERE id=/.test(s))return products.filter(p=>p.id===v[0]);
   if(/SELECT id,active FROM saures_pilot.products WHERE id IN/.test(s))return products.filter(p=>v.includes(p.id));
   if(/SELECT .*FROM saures_pilot.pilot_catalog_prices WHERE product_id IN/s.test(s))return state.prices.filter(p=>v.includes(p.product_id)&&v.includes(p.column_id));
   if(/SELECT .*FROM saures_pilot.pilot_catalog_prices WHERE product_id=/s.test(s))return state.prices.filter(p=>p.product_id===v[0]);
   if(/SELECT EXISTS\(SELECT 1 FROM saures_pilot.pilot_audit/.test(s))return[{changed:state.audit.some(a=>a.action==='product.update'&&a.entity_id===v[0])}];
   if(/SELECT EXISTS\(SELECT 1 FROM saures_pilot.pilot_catalog_price_history/.test(s))return[{changed:state.history.some(h=>h.product_id===v[0]&&(h.batch_id!==v[1]||h.action!=='import'))}];
   if(/SELECT EXISTS\(\s*SELECT 1 FROM saures_pilot.order_items/s.test(s))return[{referenced:state.referenced}];
   if(/SELECT .*FROM saures_pilot.pilot_catalog_product_promotion_archives WHERE promotion_id IN/s.test(s))return state.archives.filter(a=>v.includes(a.promotion_id));
   if(/SELECT .*FROM saures_pilot.pilot_catalog_product_promotion_archives WHERE promotion_id=/s.test(s))return state.archives.filter(a=>a.promotion_id===v[0]);
   if(/SELECT .*FROM saures_pilot.pilot_catalog_product_promotion_archives WHERE actor_id=/s.test(s))return state.archives.filter(a=>a.actor_id===v[0]&&a.request_id===v[1]);
   if(/UPDATE saures_pilot.products SET active=0/.test(s)){const p=products.find(p=>p.id===v[0]&&p.active===1n);if(!p)return[];p.active=0n;return[p]}
   if(/INSERT INTO saures_pilot.pilot_catalog_product_promotion_archives/.test(s)){
    const [promotion_id,actor_id,request_id,request_hash,archive_hash,product_snapshot]=v;
    if(state.archives.some(a=>a.promotion_id===promotion_id||a.actor_id===actor_id&&a.request_id===request_id))return [];
    const r={promotion_id,actor_id,request_id,request_hash,archive_hash,product_snapshot:JSON.parse(product_snapshot),archived_at:new Date()};state.archives.push(r);return[r];
   }
   if(/SELECT .*FROM saures_pilot.pilot_catalog_import_batches WHERE actor_id=/s.test(s))return state.batches.filter(b=>b.actor_id===v[0]&&b.request_id===v[1]);
   if(/SELECT .*FROM saures_pilot.pilot_catalog_import_batches WHERE id=/s.test(s))return state.batches.filter(b=>b.id===v[0]);
   if(/SELECT .*FROM saures_pilot.pilot_catalog_import_batches ORDER BY id DESC/s.test(s))return [...state.batches].reverse().slice(v[0],v[0]+51);
   if(/SELECT .*FROM saures_pilot.pilot_catalog_product_draft_batches WHERE actor_id=/s.test(s))return state.drafts.filter(b=>b.actor_id===v[0]&&b.request_id===v[1]);
   if(/SELECT .*FROM saures_pilot.pilot_catalog_product_draft_batches WHERE id=/s.test(s))return state.drafts.filter(b=>b.id===v[0]);
   if(/SELECT .*FROM saures_pilot.pilot_catalog_product_draft_batches ORDER BY id DESC/s.test(s))return [...state.drafts].reverse().slice(v[0],v[0]+51);
   if(/INSERT INTO saures_pilot.pilot_catalog_product_draft_batches/.test(s)){
    const [actor_id,request_id,request_hash,plan_hash,source_label,source_date,candidate_count,ignored_existing_rows,json]=v;
    if(state.drafts.some(d=>d.actor_id===actor_id&&d.request_id===request_id))return [];
    const d={id:BigInt(state.drafts.length+1),actor_id,request_id,request_hash,plan_hash,source_label,source_date,candidate_count,ignored_existing_rows,candidates:JSON.parse(json),created_at:new Date()};state.drafts.push(d);return[d];
   }
   if(/SELECT .*FROM saures_pilot.pilot_catalog_product_draft_promotions WHERE actor_id=/s.test(s))return state.promotions.filter(p=>p.actor_id===v[0]&&p.request_id===v[1]);
   if(/SELECT .*FROM saures_pilot.pilot_catalog_product_draft_promotions WHERE id=/s.test(s))return state.promotions.filter(p=>p.id===v[0]&&p.draft_id===v[1]);
   if(/SELECT .*FROM saures_pilot.pilot_catalog_product_draft_promotions WHERE draft_id IN/s.test(s))return state.promotions.filter(p=>v.includes(p.draft_id));
   if(/SELECT .*FROM saures_pilot.pilot_catalog_product_draft_promotions WHERE draft_id=/s.test(s))return state.promotions.filter(p=>p.draft_id===v[0]&&p.candidate_sku===v[1]);
   if(/SELECT .*FROM saures_pilot.pilot_catalog_product_draft_promotions WHERE price_batch_id=/s.test(s))return state.promotions.filter(p=>p.price_batch_id===v[0]);
   if(/SELECT price_batch_id FROM saures_pilot.pilot_catalog_product_draft_promotions WHERE price_batch_id IN/s.test(s))return state.promotions.filter(p=>v.includes(p.price_batch_id)).map(p=>({price_batch_id:p.price_batch_id}));
   if(/INSERT INTO saures_pilot.pilot_catalog_product_draft_promotions/.test(s)){
    const[draft_id,candidate_sku,actor_id,request_id,request_hash,product_id,price_batch_id]=v;
    const p={id:BigInt(state.promotions.length+1),draft_id,candidate_sku,actor_id,request_id,request_hash,product_id,price_batch_id,created_at:new Date()};state.promotions.push(p);return[p];
   }
   if(/INSERT INTO saures_pilot.pilot_catalog_import_batches/.test(s)){const[actor_id,request_id,request_hash,plan_hash,source_label,source_date,changed_count]=v;const b={id:BigInt(state.batches.length+1),actor_id,request_id,request_hash,plan_hash,source_label,source_date,changed_count,status:'applied',revision:1n,created_at:new Date(),rolled_back_at:null,rolled_back_by:null};state.batches.push(b);return[b]}
   if(/INSERT INTO saures_pilot.pilot_catalog_prices\(/.test(s)){const[product_id,column_id,amount,effective_date,source_kind,source_label,source_column,last_batch_id,updated_by]=v;if(state.prices.some(p=>p.product_id===product_id&&p.column_id===column_id))return[];const p={product_id,column_id,amount,effective_date,source_kind,source_label,source_column,last_batch_id,revision:1n,updated_by};state.prices.push(p);return[p]}
   if(/UPDATE saures_pilot.pilot_catalog_prices SET amount=/.test(s)){const[amount,effective_date,source_kind,source_label,source_column,last_batch_id,updated_by,pid,ci,rev]=v,p=state.prices.find(p=>p.product_id===pid&&p.column_id===ci&&p.revision===rev);if(!p)return[];Object.assign(p,{amount,effective_date,source_kind,source_label,source_column,last_batch_id,updated_by,revision:rev+1n});return[p]}
   if(/SELECT .*FROM saures_pilot.pilot_catalog_price_history WHERE batch_id=/s.test(s))return state.history.filter(h=>h.batch_id===v[0]&&h.action==='import');
   if(/UPDATE saures_pilot.pilot_catalog_import_batches SET status='rolled_back'/.test(s)){const[actor,id,rev]=v,b=state.batches.find(b=>b.id===id&&b.revision===rev&&b.status==='applied');if(!b)return[];Object.assign(b,{status:'rolled_back',revision:rev+1n,rolled_back_at:new Date(),rolled_back_by:actor});return[b]}
   a.fail('Unexpected SQL '+s);
  },
  $executeRaw:async(strings,...args)=>{const q=Prisma.sql(strings,...args),s=q.sql,v=q.values;
   if(/SET LOCAL lock_timeout='2s'|LOCK TABLE saures_pilot.products IN SHARE ROW EXCLUSIVE MODE/.test(s))return 0;
   if(/INSERT INTO saures_pilot.pilot_catalog_price_history/.test(s)){const[product_id,column_id,action,before_value,after_value,column_revision,column_label,currency,vat_mode,vat_rate,actor_id,batch_id]=v;state.history.push({id:BigInt(state.history.length+1),product_id,column_id,action,before_value:JSON.parse(before_value),after_value:JSON.parse(after_value),column_revision,column_label,currency,vat_mode,vat_rate,actor_id,batch_id,created_at:new Date()});return 1}
   a.fail('Unexpected SQL '+s);
  },
  meta:{findUnique:async()=>({value:'demo'})},pilotSession:{findUnique:async({where})=>({user_id:BigInt(where.digest),expires_at:new Date('2099-01-01')})},user:{findUnique:async({where})=>({...([admin,manager,viewer].find(r=>r.actor.id===where.id)?.actor),active:1n})},
  pilotAudit:{create:async({data})=>{if(failAudit)throw Error('Synthetic audit failure');state.audit.push(data)}},
  product:{create:async({data})=>{a.ok(!products.some(p=>p.sku===data.sku));const p={id:BigInt(100+products.length),description:'',created:'',updated:'',...data};products.push(p);return p}}
 };
 const db={$transaction:async(fn,opts)=>{a.ok(['Serializable','ReadCommitted'].includes(opts.isolationLevel));const before=structuredClone(state),beforeProducts=structuredClone(products);try{return await fn(tx)}catch(e){state=before;products.splice(0,products.length,...beforeProducts);throw e}}};
 return{api:new Api(db),state:()=>state,products,failAudit:v=>{failAudit=v}};
}
const set=(sourceLabel='Manual synthetic',amount='9.00',price_revision='0')=>({column_revision:'1',price_revision,amount,effective_date:'2025-01-01',source_label:sourceLabel});
test('candidate draft and explicit synthetic promotion are separate, exact, idempotent and rollback-safe',async()=>{
 const f=fixture(),api=f.api,s=source([row('DEMO-NEW-1','Synthetic candidate',['42.12'])]),before=structuredClone(f.products);
 const plan=await api.preflight(admin,s),command={request_id:uuid(),plan_hash:plan.plan_hash,source:s};
 a.equal(plan.can_apply,false);await reject(()=>api.materializeDraft(manager,command),403);
 const draft=await api.materializeDraft(admin,command);
 a.equal(draft.status,'candidate_snapshot');a.equal(draft.candidate_count,1);a.deepEqual(f.products,before);a.equal(f.state().prices.length,0);
 a.deepEqual(await api.materializeDraft(admin,command),draft);
 const promote={request_id:uuid(),sku:'DEMO-NEW-1',plan_hash:draft.plan_hash,confirm_synthetic:true,legacy_base:{retail:'4212',dealer:'3000',stock:'4',active:'1'}};
 await reject(()=>api.promoteDraft(admin,draft.id,{...promote,legacy_base:{retail:'4212',active:'1'}}),400);
 const stale={...promote,plan_hash:'0'.repeat(64)};await reject(()=>api.promoteDraft(admin,draft.id,stale),409,C);
 const done=await api.promoteDraft(admin,draft.id,promote),p=f.products.find(x=>String(x.id)===done.product_id);
 a.equal(done.status,'synthetic_product_created');a.equal(done.rollback_supported,false);a.equal(p.sku,promote.sku);
 a.equal(p.retail,4212n);a.equal(p.dealer,3000n);a.equal(p.stock,4n);
 a.equal(f.state().prices[0].amount,'42.12');a.equal(f.state().history.length,1);
 a.equal((await api.imports(admin,'1')).rows[0].rollback_supported,false);
 a.deepEqual(await api.promoteDraft(admin,draft.id,promote),done);
 await reject(()=>api.promoteDraft(admin,draft.id,{...promote,legacy_base:{...promote.legacy_base,stock:'5'}}),409,C);
 await reject(()=>api.promoteDraft(admin,draft.id,{...promote,request_id:uuid()}),409,C);
 await reject(()=>api.rollback(admin,done.price_batch_id,{revision:'1'}),409,'CATALOG_PRODUCT_PROMOTION_NOT_REVERSIBLE');
 const g=fixture(),z=await g.api.preflight(admin,s),dr=await g.api.materializeDraft(admin,{request_id:uuid(),plan_hash:z.plan_hash,source:s});
 const prior=structuredClone(g.products);g.failAudit(true);
 await reject(()=>g.api.promoteDraft(admin,dr.id,{...promote,request_id:uuid(),plan_hash:dr.plan_hash}),500);
 a.deepEqual(g.products,prior);a.equal(g.state().prices.length,0);a.equal(g.state().promotions.length,0);
});
async function promotedFixture(){
 const f=fixture(),api=f.api,s=source([row('DEMO-NEW-ARCHIVE','Synthetic archive candidate',['42.12'])]),pre=await api.preflight(admin,s);
 const draft=await api.materializeDraft(admin,{request_id:uuid(),plan_hash:pre.plan_hash,source:s});
 const promote={request_id:uuid(),sku:s.rows[0].sku,plan_hash:draft.plan_hash,confirm_synthetic:true,legacy_base:{retail:'4212',dealer:'3000',stock:'4',active:'1'}};
 const p=await api.promoteDraft(admin,draft.id,promote),preview=()=>api.archivePreview(admin,draft.id,p.id),archive=(body)=>api.archivePromotion(admin,draft.id,p.id,body);
 return {...f,draft,p,promote,preview,archive,product:()=>f.products.find(x=>String(x.id)===p.product_id)};
}
const archiveCode='CATALOG_PRODUCT_ARCHIVE_CONFLICT';
test('pristine promoted product archives once; exact replay and list truthfully retain provenance, no deletion or price rollback',async()=>{
 const f=await promotedFixture(),before=structuredClone(f.state()),product=structuredClone(f.product()),pre=await f.preview();
 a.equal(pre.status,'eligible');a.equal(pre.can_archive,true);a.match(pre.archive_hash,/^[0-9a-f]{64}$/);a.deepEqual(pre.reasons,[]);a.deepEqual(f.state(),before);
 await reject(()=>f.api.archivePreview(manager,f.draft.id,f.p.id),403);
 await reject(()=>f.api.archivePreview(admin,'999',f.p.id),404);
 const body={request_id:uuid(),archive_hash:pre.archive_hash,confirm_archive:true};
 await reject(()=>f.archive({...body,confirm_archive:false}),400);
 await reject(()=>f.archive({...body,archive_hash:'0'.repeat(64)}),409,archiveCode);a.deepEqual(f.state(),before);a.deepEqual(f.product(),product);
 const done=await f.archive(body);
 a.equal(done.status,'synthetic_product_archived');a.equal(done.archive_request_id,body.request_id);a.equal(done.rollback_supported,false);a.equal(done.archive_supported,true);a.ok(done.archived_at);
 a.deepEqual(f.product(),{...product,active:0n});a.deepEqual(f.state().history,before.history);a.deepEqual(f.state().prices,before.prices);a.deepEqual(f.state().batches,before.batches);
 a.equal(f.state().archives.length,1);a.equal(f.state().audit.filter(a=>a.action==='catalog.product.draft.archive').length,1);
 const after=structuredClone(f.state());a.deepEqual(await f.archive(body),done);a.deepEqual(await f.api.promoteDraft(admin,f.draft.id,f.promote),done);
 a.deepEqual((await f.api.drafts(admin,'1')).rows[0].promotions,[done]);a.deepEqual(f.state(),after);
 const archived=await f.preview();a.equal(archived.status,'archived');a.equal(archived.can_archive,false);a.equal(archived.archive_hash,null);a.deepEqual(archived.reasons,['ALREADY_ARCHIVED']);
 await reject(()=>f.archive({...body,request_id:uuid()}),409,archiveCode);
 await reject(()=>f.archive({...body,archive_hash:'0'.repeat(64)}),409,archiveCode);
 await reject(()=>f.api.rollback(admin,f.p.price_batch_id,{revision:'1'}),409,'CATALOG_PRODUCT_PROMOTION_NOT_REVERSIBLE');a.deepEqual(f.state(),after);
});
test('changed product/price/column/source or existing references deny archive without any mutation; late audit failure rolls back',async()=>{
 for(const [reason,change] of [
  ['PRODUCT_CHANGED',f=>{f.product().stock+=1n}],
  ['PRODUCT_CHANGED',f=>{f.state().audit.push({action:'product.update',entity_id:f.product().id})}],
  ['PRODUCT_INACTIVE',f=>{f.product().active=0n}],
  ['PRICE_CHANGED',f=>{f.state().prices[0].revision+=1n}],
  ['COLUMN_CHANGED',f=>{f.state().cols[0].revision+=1n}],
  ['SOURCE_CHANGED',f=>{f.state().batches[0].revision+=1n}],
  ['REFERENCED_PRODUCT',f=>{f.state().referenced=true}]
 ]){
  const f=await promotedFixture(),pre=await f.preview();a.equal(pre.status,'eligible');change(f);
  const before=structuredClone(f.state()),product=structuredClone(f.product()),blocked=await f.preview();
  a.equal(blocked.status,'blocked');a.equal(blocked.archive_hash,null);a.ok(blocked.reasons.includes(reason),reason);
  await reject(()=>f.archive({request_id:uuid(),archive_hash:pre.archive_hash,confirm_archive:true}),409,archiveCode);
  a.deepEqual(f.state(),before);a.deepEqual(f.product(),product);
 }
 const f=await promotedFixture(),pre=await f.preview(),before=structuredClone(f.state()),product=structuredClone(f.product());
 f.failAudit(true);await reject(()=>f.archive({request_id:uuid(),archive_hash:pre.archive_hash,confirm_archive:true}),500);
 a.deepEqual(f.state(),before);a.deepEqual(f.product(),product);
});
test('synthetic preflight/apply exact replay and rollback restore former price + absence tombstone, without changing legacy product',async()=>{
 const f=fixture(),api=f.api,legacy=structuredClone(f.products);
 await api.manual(admin,'91','1',set());
 const src=source([row(),row('DEMO-CAT-2','Synthetic item 2',['50'])]),before=structuredClone(f.state()),plan=await api.preflight(admin,src);a.equal(plan.can_apply,true);a.equal(plan.summary.changes,2);a.deepEqual(f.state(),before);
 const input={request_id:uuid(),plan_hash:plan.plan_hash,source:src};
 await reject(()=>api.apply(admin,{...input,plan_hash:'0'.repeat(64)}),409,C);a.deepEqual(f.state(),before);
 const batch=await api.apply(admin,input);a.equal(batch.changed_count,2);a.equal(batch.status,'applied');a.equal(f.state().history.length,3);a.deepEqual(f.products,legacy);
 const after=structuredClone(f.state());a.deepEqual(await api.apply(admin,input),batch);a.deepEqual(f.state(),after);
 await reject(()=>api.apply(admin,{...input,source:{...src,source_label:'Different'}}),409,C);
 const done=await api.rollback(admin,batch.id,{revision:'1'});a.equal(done.status,'rolled_back');a.equal(done.revision,'2');
 const p1=f.state().prices.find(p=>p.product_id===91n),p2=f.state().prices.find(p=>p.product_id===92n);
 a.equal(p1.amount,'9.00');a.equal(p1.revision,3n);a.equal(p1.source_kind,'manual');a.equal(p2.amount,null);a.equal(p2.revision,2n);a.equal(p2.source_kind,null);
 a.equal(f.state().history.length,5);const restored=structuredClone(f.state());a.deepEqual(await api.rollback(admin,batch.id,{revision:'1'}),done);a.deepEqual(f.state(),restored);a.deepEqual(f.products,legacy);
});
test('stale preview, real preflight, intervening price and audit failure cannot mutate or acknowledge unsafe import/rollback',async()=>{
 const f=fixture(),api=f.api,src=source(),plan=await api.preflight(admin,src),input={request_id:uuid(),plan_hash:plan.plan_hash,source:src};
 await api.manual(admin,'91','1',set());const current=structuredClone(f.state());await reject(()=>api.apply(admin,input),409,C);a.deepEqual(f.state(),current);
 const real={...src,source_mode:'real_preflight'},realPlan=await api.preflight(admin,real);a.equal(realPlan.can_apply,false);a.deepEqual(f.state(),current);await reject(()=>api.apply(admin,{request_id:uuid(),plan_hash:realPlan.plan_hash,source:real}),409,C);
 const fresh=await api.preflight(admin,src),freshInput={request_id:uuid(),plan_hash:fresh.plan_hash,source:src};
 f.failAudit(true);await reject(()=>api.apply(admin,freshInput),500);a.deepEqual(f.state(),current);f.failAudit(false);
 const batch=await api.apply(admin,freshInput);await api.manual(admin,'91','1',set('Edited','8.00','2'));const changed=structuredClone(f.state());await reject(()=>api.rollback(admin,batch.id,{revision:'1'}),409,C);a.deepEqual(f.state(),changed);
 await reject(()=>api.preflight(manager,src),403);await reject(()=>api.manual(viewer,'91','1',set()),403);a.deepEqual(f.state(),changed);
 for(const [opts,status] of [[{identity:false},403],[{revoked:true},401]])await reject(()=>fixture(opts).api.preflight(admin,src),status);
});
test('malformed catalog JSON parser response cannot contain generated synthetic source sentinel',async()=>{
 const {Readable}=require('node:stream'),{EventEmitter}=require('node:events'),json=require('express').json,sentinel=require('node:crypto').randomBytes(24).toString('hex');
 const bytes=Buffer.from('{"rows":'+sentinel+'}'),request=Readable.from([bytes]);request.headers={'content-type':'application/json','content-length':String(bytes.length)};request.method='POST';request.path='/api/pilot/catalog/pricing/imports/preflight';
 const res=new EventEmitter();res.setHeader=()=>{};let reply='';res.end=x=>{reply=x};
 const error=await new Promise(resolve=>json({limit:'3mb'})(request,res,resolve));a.ok(error);let forwarded=false;redact(error,request,res,()=>{forwarded=true});a.equal(forwarded,false);a.equal(res.statusCode,400);a.equal(reply.includes(sentinel),false);
});
