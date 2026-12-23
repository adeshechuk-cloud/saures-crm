const assert = require('node:assert/strict');
const {test} = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
require('reflect-metadata');
const entry = path.resolve(__dirname, '../apps/api/src/main.ts');
const prior = require.extensions['.ts'];
require.extensions['.ts'] = (module, filename) => {
 let source = fs.readFileSync(filename, 'utf8');
 if (filename === entry) {
  const ast = ts.createSourceFile(filename,source,ts.ScriptTarget.ES2022,true),last=ast.statements.at(-1);
  assert.match(last.getText(ast),/^main\(\)\.catch\(/);
  source=source.slice(0,last.getStart(ast))+source.slice(last.end)+'\nexport { Pilot };\n';
 }
 const {outputText,diagnostics}=ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});
 assert.deepEqual(diagnostics,[]);module._compile(outputText,filename);
};
let Pilot,CommunicationController,MailController,SalesController,PipelinesController,searchQuery;
try { ({Pilot}=require(entry));({CommunicationController}=require('../apps/api/src/communication.ts'));({MailController}=require('../apps/api/src/mail-controller.ts'));({SalesController}=require('../apps/api/src/sales.ts'));({PipelinesController}=require('../apps/api/src/pipelines.ts'));({searchQuery}=require('../apps/api/src/search-query.ts')); }
finally {if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts'];}
const r=(role='manager',id=2n)=>({actor:{id,role,name:'Synthetic user'},digest:'synthetic',headers:{}});
const reject=(f,status)=>assert.rejects(f,e=>e?.getStatus?.()===status);
const invalid=[null,[],{},7,'\0','\uD800','\uDC00','x'.repeat(101)];

test('all changed read filters fail malformed raw text before touching DB; valid astral characters retained',async()=>{
 const badDb=new Proxy({}, {get(){assert.fail('malformed query must not call DB')}});
 const api=new Pilot(badDb),calls=new CommunicationController(badDb),mail=new MailController(badDb),sales=new SalesController(badDb),pipes=new PipelinesController(badDb);
 for(const q of invalid){
  await reject(()=>api.clients(r(),'1',q),400);await reject(()=>api.products('1',q),400);
  await reject(()=>calls.list(r(),'1',q),400);await reject(()=>mail.list(r(),'1',q),400);
  await reject(()=>sales.leads(r(),'1','B2B',q),400);await reject(()=>sales.deals(r(),'1',q),400);
  await reject(()=>pipes.board(r(),'lead','B2B',undefined,q),400);
 }
 assert.equal(searchQuery('  %_\\🙂  '),'%_\\🙂');
});

test('call search uses scope on both record and client name; literals bound, page applied after search; observer denied',async()=>{
 const reads=[];
 const db={$queryRaw:async(sql,...args)=>{reads.push({sql:sql.join('?'),args});return[{id:20n,client_id:10n}]},call:{findMany:async x=>{reads.push(x);return[]}}};
 const api=new CommunicationController(db),q='%_\\🙂';
 assert.deepEqual(await api.list(r(),'2',q),[{id:'20',client_id:'10'}]);
 assert.match(reads[0].sql,/LEFT JOIN saures_pilot.clients c ON c.id=a.client_id AND c.merged_into IS NULL AND \(\? OR c.owner_id=\?\)\s+WHERE \(\? OR a.owner_id=\?\)\s+AND \(a.id=\?/);
 assert.match(reads[0].sql,/strpos\(lower\(COALESCE\(c.name,''\)\),lower\(\?\)\)>0/);
 assert.match(reads[0].sql,/ORDER BY a.occurred DESC,a.id DESC OFFSET \? LIMIT 50/);assert.ok(!reads[0].sql.includes(q));
 assert.deepEqual(reads[0].args,[false,2n,false,2n,null,q,q,q,q,50]);
 await api.list(r('admin',1n),'1','20');assert.deepEqual(reads[1].args.slice(0,5),[true,1n,true,1n,20n]);
 await api.list(r(),'2','');assert.deepEqual(reads[2].where,{owner_id:2n});assert.deepEqual(reads[2].orderBy,[{occurred:'desc'},{id:'desc'}]);assert.equal(reads[2].skip,50);
 await reject(()=>api.list(r('viewer'),'1',q),403);assert.equal(reads.length,3);
});

test('mail search uses same visibility and literal matching, stable paging, and scoped task enrichment',async()=>{
 const reads=[],row={id:20n,client_id:10n,owner_id:2n,mailbox_alias:'fixture',thread_id:'t',subject:'Fixture',received_at:new Date('2026-01-01'),task_id:12n};
 const api=new MailController({$queryRaw:async(sql,...args)=>{reads.push({sql:sql.join('?'),args});return[row]},mailMessage:{findMany:async x=>{reads.push(x);return[]}},task:{findMany:async x=>{reads.push(x);return[]}}});
 const q='%_\\';const found=await api.list(r(),'3',q);assert.equal(found[0].id,'20');assert.equal(found[0].task_status,null);
 assert.match(reads[0].sql,/LEFT JOIN saures_pilot.clients c ON c.id=m.client_id AND c.merged_into IS NULL AND \(\? OR c.owner_id=\?\)\s+WHERE \(\? OR m.owner_id=\?\)\s+AND \(m.id=\?/);
 assert.match(reads[0].sql,/strpos\(lower\(m.subject\),lower\(\?\)\)>0/);assert.match(reads[0].sql,/ORDER BY m.received_at DESC,m.id DESC OFFSET \? LIMIT 50/);
 assert.deepEqual(reads[0].args,[false,2n,false,2n,null,q,q,100]);assert.deepEqual(reads[1].where,{id:{in:[12n]},owner_id:2n});
 await api.list(r('admin',1n),'1','20');assert.deepEqual(reads[2].args.slice(0,5),[true,1n,true,1n,20n]);assert.deepEqual(reads[3].where,{id:{in:[12n]}});
 await api.list(r(),'2');assert.deepEqual(reads[4].orderBy,[{received_at:'desc'},{id:'desc'}]);assert.equal(reads[4].skip,50);
 await reject(()=>api.list(r('viewer'),'1','test'),403);assert.equal(reads.length,6);
});

test('client 360 uses latest business occurrence rather than arrival ID before each communication limit, and observer sees none',async()=>{
 for(const role of ['manager','admin','viewer']){
  const choices=[];const rows={findMany:async()=>[]};const read=kind=>({findMany:async x=>{choices.push([kind,x]);return[]}});
  const t={client:{findFirst:async()=>({id:10n})},order:rows,task:rows,lead:rows,deal:rows,serviceObject:rows,serviceDevice:rows,serviceTicket:rows,call:read('call'),mailMessage:read('mail'),messengerMessage:read('messenger'),quote:rows,dealer:{findUnique:async()=>null},unfFinanceSnapshot:rows};
  const api=new Pilot({$transaction:async(fn,o)=>{assert.equal(o.isolationLevel,'RepeatableRead');return fn(t)}});
  const result=await api.client360(r(role),'10');assert.equal(result.client.id,'10');assert.equal(result.limit,50);
  if(role==='viewer')assert.deepEqual(choices,[]);else{
   assert.deepEqual(choices.map(([kind,q])=>[kind,q.where,q.orderBy,q.take]),['call','mail','messenger'].map(kind=>[kind,{client_id:10n,...(role==='admin'?{}:{owner_id:2n})},[{[kind==='call'?'occurred':'received_at']:'desc'},{id:'desc'}],50]));
  }
 }
});
