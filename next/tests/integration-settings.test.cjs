const assert=require('node:assert/strict');const {test}=require('node:test');const fs=require('node:fs');const ts=require('typescript');const {Prisma}=require('@prisma/client');require('reflect-metadata');
const prior=require.extensions['.ts'];require.extensions['.ts']=(m,p)=>{const a=ts.transpileModule(fs.readFileSync(p,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true},reportDiagnostics:true});assert.deepEqual(a.diagnostics,[]);m._compile(a.outputText,p)};
let Settings,data,redactBody;try{({IntegrationSettingsController:Settings,redactIntegrationBodyError:redactBody}=require('../apps/api/src/integration-settings.ts'));data=require('../apps/api/src/integration-settings-data.ts')}finally{if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts']}
const req=(id,role)=>({actor:{id:BigInt(id),role,name:'Synthetic user'},digest:String(id),headers:{}}),admin=req('1','admin'),manager=req('2','manager'),viewer=req('3','viewer');
const keys={v1:Buffer.alloc(32,27).toString('base64'),v2:Buffer.alloc(32,39).toString('base64')};
const setKeys=(active='v1',versions={v1:keys.v1})=>{process.env.SAURES_INTEGRATION_KEYRING=JSON.stringify(versions);process.env.SAURES_INTEGRATION_ACTIVE_KEY_ID=active};
const removeKeys=()=>{delete process.env.SAURES_INTEGRATION_KEYRING;delete process.env.SAURES_INTEGRATION_ACTIVE_KEY_ID};
process.env.SAURES_PILOT_DEMO='1';process.env.DATABASE_URL='postgresql://saures_demo:synthetic-unused@127.0.0.1:55432/saures_demo?schema=saures_pilot';
const reject=(f,status,code)=>assert.rejects(f,e=>e.getStatus?.()===status&&(!code||e.getResponse()?.code===code));
const C='INTEGRATION_SETTINGS_CONFLICT',K='INTEGRATION_KEY_UNAVAILABLE';
const token='Synthetic-test-token-ONLY',password='Synthetic pass word ONLY';
const replace=value=>({op:'replace',value}),clear={op:'clear'};
const email={email:'fixture@example.invalid',imap_host:'imap.example.invalid',imap_port:993,imap_username:'fixture',smtp_host:'smtp.example.invalid',smtp_port:587,smtp_username:'fixture'};
const create=(provider,account_key,settings={},secrets={},staff_user_ids=[])=>({provider,account_key,label:'Synthetic account',settings,secrets,staff_user_ids});
function fixture({identity=true,revoked=false,downgraded=false}={}){
 let state={accounts:[],secrets:[],staff:[],events:[]};let failAudit=false;
 const users=[{id:1n,name:'Admin fixture',role:'admin',active:1n},{id:2n,name:'Manager fixture',role:'manager',active:1n},{id:3n,name:'Viewer fixture',role:'viewer',active:1n},{id:4n,name:'Disabled fixture',role:'manager',active:0n}];
 const allowed=()=>users.filter(u=>u.active===1n&&['admin','manager'].includes(u.role));
 const account=(id,rev)=>state.accounts.find(a=>a.id===id&&(rev===undefined||a.revision===rev));
 const bump=(a,data)=>Object.assign(a,data,{revision:a.revision+1n});
 const tx={
  $queryRaw:async(strings,...args)=>{const q=Prisma.sql(strings,...args),s=q.sql,a=q.values;
   if(/SELECT current_database\(\)/.test(s))return [{ok:identity}];
   if(/FROM pilot_sessions .*FOR SHARE/s.test(s))return revoked?[]:[{digest:a[0]}];if(/FROM pilot_auth_factors/.test(s)||/FROM (pilot_credentials|users).*FOR UPDATE/s.test(s))return[{}];
   if(/SELECT id,name,role FROM saures_pilot.users/.test(s))return allowed();
   if(/SELECT id FROM saures_pilot.users WHERE id IN/.test(s))return allowed().filter(u=>a.includes(u.id)).sort((x,y)=>x.id<y.id?-1:1);
   if(/INSERT INTO saures_pilot.pilot_integration_accounts/.test(s)){const [provider,account_key,label,settings]=a;if(state.accounts.some(x=>x.provider===provider&&x.account_key===account_key))return[];const x={id:BigInt(state.accounts.length+1),provider,account_key,label,settings:JSON.parse(settings),active:true,revision:1n,enabled_requested:false,checked_revision:null,checked_at:null,check_state:null};state.accounts.push(x);return[x]}
   if(/SELECT .*FROM saures_pilot.pilot_integration_accounts WHERE id=/s.test(s))return state.accounts.filter(x=>x.id===a[0]);
   if(/SELECT .*FROM saures_pilot.pilot_integration_accounts ORDER BY/s.test(s))return state.accounts.slice().sort((x,y)=>(x.provider+'/'+x.account_key).localeCompare(y.provider+'/'+y.account_key));
   if(/SELECT account_id,slot FROM/.test(s))return state.secrets.filter(x=>!a.length||x.account_id===a[0]).map(({account_id,slot})=>({account_id,slot}));
   if(/SELECT account_id,slot,key_id,/.test(s))return state.secrets.filter(x=>x.account_id===a[0]);
   if(/SELECT account_id,user_id FROM/.test(s))return state.staff.filter(x=>!a.length||x.account_id===a[0]).sort((x,y)=>x.user_id<y.user_id?-1:1);
   if(/SELECT id,action,actor_id,created_at FROM saures_pilot.pilot_audit/.test(s))return state.events.filter(x=>x.entity_id===a[0]&&a.slice(1).includes(x.action)).slice().reverse().slice(0,50);
   if(/UPDATE saures_pilot.pilot_integration_accounts SET label=/.test(s)){const [label,settings,id,rev]=a,x=account(id,rev);return x?.active?[bump(x,{label,settings:JSON.parse(settings),enabled_requested:false,checked_revision:null,checked_at:null,check_state:null})]:[]}
   if(/UPDATE saures_pilot.pilot_integration_accounts SET revision=revision\+1,checked_revision=/.test(s)){const [check_state,valid,id,rev]=a,x=account(id,rev);return x?.active?[bump(x,{checked_revision:x.revision+1n,checked_at:new Date(),check_state,enabled_requested:x.enabled_requested&&valid})]:[]}
   if(/UPDATE saures_pilot.pilot_integration_accounts SET enabled_requested=/.test(s)){const [enabled_requested,id,rev]=a,x=account(id,rev);return x?.active?[bump(x,{enabled_requested,checked_revision:x.checked_revision===null?null:x.revision+1n})]:[]}
   if(/UPDATE saures_pilot.pilot_integration_accounts SET active=/.test(s)){const [active,id,rev,old]=a,x=account(id,rev);return x&&x.active===old?[bump(x,{active,enabled_requested:false,checked_revision:null,checked_at:null,check_state:null})]:[]}
   assert.fail('Unexpected SQL '+s);
  },
  $executeRaw:async(strings,...args)=>{const q=Prisma.sql(strings,...args),s=q.sql,a=q.values;
   if(/DELETE FROM saures_pilot.pilot_integration_account_staff/.test(s)){state.staff=state.staff.filter(x=>x.account_id!==a[0]);return 1}
   if(/INSERT INTO saures_pilot.pilot_integration_account_staff/.test(s)){state.staff.push({account_id:a[0],user_id:a[1]});return 1}
   if(/DELETE FROM saures_pilot.pilot_integration_account_secrets/.test(s)){state.secrets=state.secrets.filter(x=>x.account_id!==a[0]||a.length===2&&x.slot!==a[1]);return 1}
   if(/INSERT INTO saures_pilot.pilot_integration_account_secrets/.test(s)){const [account_id,slot,key_id,wrap_nonce,wrapped_dek,wrap_tag,data_nonce,ciphertext,data_tag]=a;assert.equal(typeof key_id,'string');for(const v of a.slice(3))assert.ok(v instanceof Uint8Array);assert.ok(!a.includes(token)&&!a.includes(password));state.secrets=state.secrets.filter(x=>x.account_id!==account_id||x.slot!==slot);state.secrets.push({account_id,slot,key_id,wrap_nonce,wrapped_dek,wrap_tag,data_nonce,ciphertext,data_tag});return 1}
   assert.fail('Unexpected SQL '+s);
  },
  meta:{findUnique:async()=>({value:'demo'})},pilotSession:{findUnique:async({where})=>({user_id:BigInt(where.digest),expires_at:new Date('2099-01-01')})},user:{findUnique:async({where})=>{const u=users.find(x=>x.id===where.id);return {...u,role:downgraded?'viewer':u.role}}},pilotAudit:{create:async({data})=>{if(failAudit)throw Error('Synthetic audit failure');state.events.push({...data,id:BigInt(state.events.length+1),created_at:new Date()})}}
 };
 const db={$transaction:async(fn,options)=>{assert.equal(options.isolationLevel,'Serializable');const before=structuredClone(state);try{return await fn(tx)}catch(e){state=before;throw e}}};
 return {api:new Settings(db),state:()=>state,failAudit:v=>{failAudit=v}};
}
test('typed metadata rejects arbitrary transport endpoints, secret slots, and malformed envelopes',()=>{
 assert.deepEqual(data.providerSettings('email',email),email);assert.deepEqual(data.providerSettings('telegram',{}),{});
 for(const host of ['https://imap.example.invalid','127.0.0.1','localhost','host.local','x.example.invalid/path','x.example.invalid:993','10.0.0.1'])assert.throws(()=>data.providerSettings('email',{...email,imap_host:host}));
 for(const x of [{...email,smtp_port:25},{...email,imap_port:'993'},{...email,email:'fixture@'},{...email,secret:'invalid'}])assert.throws(()=>data.providerSettings('email',x));
 assert.throws(()=>data.providerSettings('max',{url:'https://example.invalid'}));assert.throws(()=>data.secretOperations('westcall',{bot_token:replace(token)}));assert.throws(()=>data.secretOperations('email',{smtp_password:{op:'clear',value:password}}));assert.throws(()=>data.staffIds(['2','2']));
});
test('AEAD envelope randomisation, binding, tamper, old-key retention and key removal fail closed',()=>{
 const b={account_id:1n,provider:'telegram',account_key:'synthetic',slot:'bot_token'},k=data.IntegrationKeyring.load({SAURES_INTEGRATION_KEYRING:JSON.stringify({v1:keys.v1}),SAURES_INTEGRATION_ACTIVE_KEY_ID:'v1'});
 const p=k.encrypt(b,token),p2=k.encrypt(b,token);assert.notDeepEqual(p,p2);assert.equal(k.authentic(b,p),true);
 for(const changed of [{account_id:2n},{provider:'max'},{account_key:'other'},{slot:'webhook_secret'}])assert.equal(k.authentic({...b,...changed},p),false);
 for(const field of ['wrap_nonce','wrapped_dek','wrap_tag','data_nonce','ciphertext','data_tag']){const broken=Buffer.from(p[field]);broken[0]^=1;assert.equal(k.authentic(b,{...p,[field]:broken}),false)}
 k.dispose();assert.equal(k.authentic(b,p),false);
 const rotate=data.IntegrationKeyring.load({SAURES_INTEGRATION_KEYRING:JSON.stringify(keys),SAURES_INTEGRATION_ACTIVE_KEY_ID:'v2'});assert.equal(rotate.authentic(b,p),true);assert.equal(rotate.encrypt(b,token).key_id,'v2');rotate.dispose();
 const onlyNew=data.IntegrationKeyring.load({SAURES_INTEGRATION_KEYRING:JSON.stringify({v2:keys.v2}),SAURES_INTEGRATION_ACTIVE_KEY_ID:'v2'});assert.equal(onlyNew.authentic(b,p),false);onlyNew.dispose();
 for(const raw of ['{}','{"v1":"invalid"}','{"v1":null}'])assert.throws(()=>data.IntegrationKeyring.load({SAURES_INTEGRATION_KEYRING:raw,SAURES_INTEGRATION_ACTIVE_KEY_ID:'v1'}));
});
test('multiple accounts, all provider metadata, local check/intent redaction and audit/staff scope',async()=>{
 setKeys();const f=fixture(),api=f.api;
 await reject(()=>api.list(manager),403);await reject(()=>api.create(viewer,create('max','x')),403);
 assert.deepEqual((await api.staff(admin)).staff.map(x=>[x.id,x.role]),[['1','admin'],['2','manager']]);
 const inputs=[create('email','mail-1',email,{imap_password:replace(password),smtp_password:replace(password)},['2']),create('email','mail-2',email),create('telegram','tg-1',{}, {bot_token:replace(token),webhook_secret:replace('Synthetic_hook')}),create('max','max-1',{}, {bot_token:replace(token),webhook_secret:replace('Synthetic_hook')}),create('westcall','wc-1',{}, {crm_token:replace(token)}),create('speechkit','sp-1',{auth_kind:'api_key',folder_id:''},{api_key:replace(token)})];
 for(const input of inputs){const a=await api.create(admin,input);assert.equal(a.active,true);assert.equal(a.revision,'1');assert.equal(a.runtime,'BLOCKED_EXTERNAL');assert.equal(a.network,false);assert.equal(a.local_check.status,'not_checked');assert.equal(JSON.stringify(a).includes(token),false);assert.equal(JSON.stringify(a).includes(password),false);
  await reject(()=>api.intent(admin,a.id,{revision:'1',enabled_requested:true}),409,C);
  const c=await api.check(admin,a.id,{revision:'1'});assert.equal(c.local_check.status,input.account_key==='mail-2'?'incomplete':'complete');assert.equal(c.local_check.revision,'2');
  if(input.account_key!=='mail-2'){const i=await api.intent(admin,a.id,{revision:'2',enabled_requested:true});assert.equal(i.enabled_requested,true);assert.equal(i.local_check.revision,'3');assert.equal(i.runtime,'BLOCKED_EXTERNAL');assert.equal(i.network,false)}
 }
 const list=await api.list(admin);assert.equal(list.accounts.length,6);assert.equal(list.key_available,true);assert.equal(list.network,false);assert.equal(JSON.stringify(list).includes(token),false);
 await reject(()=>api.create(admin,inputs[0]),409,C);await reject(()=>api.create(admin,create('email','forbidden',email,{},['3'])),400);assert.equal(f.state().accounts.length,6);
 const first=await api.detail(admin,'1');assert.deepEqual(first.staff_user_ids,['2']);const events=await api.events(admin,'1');assert.deepEqual(events.events.map(e=>e.action),['integration.settings.intent.enable','integration.settings.check.complete','integration.settings.create']);assert.equal(JSON.stringify(events).includes(token),false);
});
test('stale revision, missing key, tamper, explicit rotate/clear, archive/restore and rollback',async()=>{
 setKeys();const f=fixture(),api=f.api,a=await api.create(admin,create('speechkit','one',{auth_kind:'api_key',folder_id:''},{api_key:replace(token)},['2']));
 const initial=structuredClone(f.state());await reject(()=>api.update(admin,a.id,{revision:'2',label:a.label,settings:a.settings,secrets:{api_key:clear}}),409,C);assert.deepEqual(structuredClone(f.state()),initial);
 removeKeys();assert.equal((await api.list(admin)).key_available,false);await reject(()=>api.update(admin,a.id,{revision:'1',label:a.label,settings:a.settings,secrets:{api_key:replace(token)}}),503,K);
 const checked=await api.check(admin,a.id,{revision:'1'});assert.equal(checked.local_check.status,'unavailable');await reject(()=>api.intent(admin,a.id,{revision:'2',enabled_requested:true}),409,C);
 setKeys('v2',keys);const updated=await api.update(admin,a.id,{revision:'2',label:'New label',settings:a.settings,secrets:{api_key:replace(token)}});assert.equal(updated.local_check.status,'not_checked');assert.equal(f.state().secrets[0].key_id,'v2');assert.deepEqual(updated.staff_user_ids,['2']);
 await reject(()=>api.update(admin,a.id,{revision:'3',label:a.label,settings:{auth_kind:'iam_token',folder_id:''},secrets:{iam_token:replace(token)}}),400);
 const switched=await api.update(admin,a.id,{revision:'3',label:a.label,settings:{auth_kind:'iam_token',folder_id:''},secrets:{api_key:clear,iam_token:replace(token)},staff_user_ids:[]});assert.deepEqual(switched.secret_presence,{api_key:false,iam_token:true});assert.deepEqual(switched.staff_user_ids,[]);
 const archived=await api.archive(admin,a.id,{revision:'4'});assert.equal(archived.active,false);assert.equal(archived.secret_presence.iam_token,true);await reject(()=>api.check(admin,a.id,{revision:'5'}),409,C);
 const restored=await api.restore(admin,a.id,{revision:'5'});assert.equal(restored.active,true);assert.equal(restored.secret_presence.iam_token,true);f.state().secrets[0].ciphertext[0]^=1;
 const tampered=await api.check(admin,a.id,{revision:'6'});assert.equal(tampered.local_check.status,'unavailable');
 f.failAudit(true);const baseline=structuredClone(f.state());await reject(()=>api.archive(admin,a.id,{revision:'7',clear_secrets:true}),500);assert.deepEqual(structuredClone(f.state()),baseline);
 f.failAudit(false);const erased=await api.archive(admin,a.id,{revision:'7',clear_secrets:true});assert.deepEqual(erased.secret_presence,{api_key:false,iam_token:false});assert.equal(f.state().secrets.length,0);assert.equal(erased.enabled_requested,false);assert.equal(erased.local_check.status,'not_checked');
});
test('actual synthetic runtime identity and live actor authorization fail closed',async()=>{
 setKeys();for(const [opts,status] of [[{identity:false},403],[{revoked:true},401],[{downgraded:true},403]]){const f=fixture(opts);await reject(()=>f.api.create(admin,create('max','denied')),status);assert.equal(f.state().accounts.length,0)}
});
test('real Express JSON parser error is redacted before credential controller (400/413), other route passes through',async()=>{
 const {Readable}=require('node:stream'),{EventEmitter}=require('node:events'),json=require('express').json;
 const sentinel=require('node:crypto').randomBytes(24).toString('hex');
 async function run(body,limit,code){
  const bytes=Buffer.from(body),request=Readable.from([bytes]);request.headers={'content-type':'application/json','content-length':String(bytes.length)};request.method='POST';request.path='/api/pilot/integrations/settings/1';
  const res=new EventEmitter();res.setHeader=()=>{};let reply='';res.end=x=>{reply=x};
  const error=await new Promise(resolve=>json({limit})(request,res,resolve));assert.ok(error);
  let forwarded=false;redactBody(error,request,res,()=>{forwarded=true});assert.equal(forwarded,false);assert.equal(res.statusCode,code);assert.equal(reply.includes(sentinel),false);assert.equal(JSON.parse(reply).statusCode,code);
  let other=false;redactBody(error,{path:'/api/pilot/sales/leads'},res,e=>{other=e===error});assert.equal(other,true);
 }
 await run('{"secrets":{"bot_token":'+sentinel+'}}','3mb',400);
 await run(JSON.stringify({secrets:{bot_token:sentinel}}),'16b',413);
});
