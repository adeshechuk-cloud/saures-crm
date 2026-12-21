// Author fixture validates actual controller query contract; PostgreSQL semantics
// (including canonical latest after matching older history) need live local QA.
const {test}=require('node:test');const assert=require('node:assert/strict');
const fs=require('node:fs');const ts=require('typescript');const {Prisma}=require('@prisma/client');
require('reflect-metadata');
const prior=require.extensions['.ts'];require.extensions['.ts']=(m,p)=>{const x=ts.transpileModule(fs.readFileSync(p,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});assert.deepEqual(x.diagnostics,[]);m._compile(x.outputText,p)};
let MessengerController;try{({MessengerController}=require('../apps/api/src/messenger-controller.ts'))}finally{if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts']}
const req=role=>({actor:{id:2n,role,name:'Synthetic user'}});
const invalid=e=>e?.getStatus?.()===400;
const makeRow=i=>({id:BigInt(i+1),channel:'telegram',account_alias:'DEMO-ACCOUNT',chat_alias:'DEMO-CHAT-'+i,owner_id:2n,client_id:10n,received_at:new Date('2026-12-21T08:00:00Z'),task_id:BigInt(i+1),preview:'Synthetic',client_name:null,client_kind:null,owner_name:'Synthetic',task_status:null});
function fixture(n=51){const calls=[];return {calls,controller:new MessengerController({$queryRaw:async(strings,...bindings)=>{calls.push(Prisma.sql(strings,...bindings));return Array.from({length:n},(_,i)=>makeRow(i));}})};}
test('parameterized literal search, exact five-field grouping, canonical rank then filter/order/page',async()=>{
 const {controller,calls}=fixture();const q="%_\\' OR 1=1";
 const result=await controller.chats(req('manager'),'2','telegram',' '+q+' ');
 assert.equal(result.page,2);assert.equal(result.pageSize,50);assert.equal(result.hasMore,true);assert.equal(result.rows.length,50);assert.equal(result.rows[0].owner_id,'2');assert.equal(result.rows[0].client_id,'10');
 const {sql,values}=calls[0];assert(!sql.includes(q));assert.deepEqual(values,[q,q,q,q,q,false,2n,'telegram','telegram',false,2n,50,51]);
 const key='m.channel,m.account_alias,m.chat_alias,m.owner_id,m.client_id';
 assert(sql.includes(`row_number() OVER (PARTITION BY ${key} ORDER BY m.received_at DESC,m.id DESC)`));
 assert(sql.includes(`OVER (PARTITION BY ${key}) AS matched`));
 assert.match(sql,/strpos\(lower\(m\.body\),lower\(\?\)\)>0/);
 assert.match(sql,/WHERE position=1 AND matched ORDER BY received_at DESC,id DESC\s+OFFSET \? LIMIT \?/);
 assert.match(sql,/c\.id=m\.client_id AND c\.merged_into IS NULL AND \(\? OR c\.owner_id=\?\)/);
 assert.match(sql,/t\.id=m\.task_id AND t\.owner_id=m\.owner_id AND t\.client_id=m\.client_id/);
 assert.match(sql,/AND \(\? OR m\.owner_id=\?\)/);
});
test('empty final page, all channels and admin scope are explicit',async()=>{
 const {controller,calls}=fixture(0);assert.deepEqual(await controller.chats(req('admin'),undefined,undefined,'  '),{rows:[],page:1,pageSize:50,hasMore:false});
 assert.deepEqual(calls[0].values,['','','','','',true,2n,'','',true,2n,0,51]);
});
test('viewer denied; malformed filters rejected before database access',async()=>{
 const {controller,calls}=fixture();await assert.rejects(controller.chats(req('viewer')),e=>e.getStatus?.()===403);
 const r=req('manager');for(const channel of [null,[],{},17,'MAX','unknown',' telegram '])await assert.rejects(controller.chats(r,undefined,channel),invalid);
 for(const q of [null,[],{},17,'a'.repeat(201),' '.repeat(2001),'a\0','\uD800'])await assert.rejects(controller.chats(r,undefined,undefined,q),invalid);
 await assert.rejects(controller.chats(r,'0'),invalid);
 assert.equal(calls.length,0);
});
