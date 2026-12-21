const {test}=require('node:test');
const assert=require('node:assert/strict');
const {normalizeProviderInbound:normalize,classifyProviderReplay:classify}=require('../dist/core/provider-inbound.js');
const secret='synthetic-secret-012345';
const tg={provider:'telegram',accountId:'offline-tg',secret,dialogs:[{chatId:'-1001',senderId:'123'}]};
const max={provider:'max',accountId:'offline-max',secret,dialogs:[{chatId:'9223372036854775807',senderId:'123'}]};
const wc={provider:'westcall',accountId:'offline-pbx',secret,parties:[{user:'demo-operator',phone:'demo-number'}]};
const tm={update_id:111,message:{message_id:12,chat:{id:-1001},from:{id:123,is_bot:false},text:'synthetic hello'}};
const mm={update_type:'message_created',message:{recipient:{chat_id:'9223372036854775807'},sender:{user_id:123,is_bot:false},body:{mid:'mid-test-1',text:'synthetic hello',attachments:[]}}};
const wh={crm_token:secret,callid:'test-call-id',user:'demo-operator',phone:'demo-number',type:'fixture-direction',status:'Missed',start:'fixture-start',duration:'0',link:'https://example.invalid/fixture'};
function input(scope,body,extra={}){return {provider:scope.provider,accountId:scope.accountId,headerSecret:scope.secret,bodyJson:JSON.stringify(body),...(scope.provider==='westcall'?{operation:'history'}:{}),...extra}}
test('Telegram scope, text, event/entity keys and stable canonical hash',()=>{
 const first=normalize(tg,input(tg,tm)); const second=normalize(tg,input(tg,{message:{text:tm.message.text,from:tm.message.from,chat:tm.message.chat,message_id:12},update_id:111}));
 assert.equal(first.kind,'text_message');assert.equal(first.chatId,'-1001');assert.equal(first.senderId,'123');assert.equal(first.text,'synthetic hello');assert.equal(classify(first,second),'duplicate');
 const replayNewUpdate=normalize(tg,input(tg,{...tm,update_id:112}));assert.notEqual(first.eventKey,replayNewUpdate.eventKey);assert.equal(classify(first,replayNewUpdate),'duplicate');
 const conflict=normalize(tg,input(tg,{...tm,message:{...tm.message,text:'different text'}}));assert.equal(classify(first,conflict),'conflict');
 const next=normalize(tg,input(tg,{...tm,update_id:112,message:{...tm.message,message_id:13}}));assert.equal(classify(first,next),'distinct');
});
test('Telegram rejects absent/incorrect secret, wrong bot routing, wrong chat/sender',()=>{
 for(const provided of [undefined,'incorrect-secret-0000',''])assert.throws(()=>normalize(tg,input(tg,tm,{headerSecret:provided})),/AUTH_INVALID/);
 assert.throws(()=>normalize(tg,input(tg,tm,{accountId:'other-bot'})),/SCOPE_MISMATCH/);
 assert.throws(()=>normalize(tg,input(tg,tm,{provider:'max'})),/SCOPE_MISMATCH/);
 assert.throws(()=>normalize(tg,input(tg,{...tm,message:{...tm.message,chat:{id:-1002}}})),/DIALOG_NOT_ALLOWED/);
 assert.throws(()=>normalize(tg,input(tg,{...tm,message:{...tm.message,from:{id:124,is_bot:false}}})),/DIALOG_NOT_ALLOWED/);
});
test('Telegram rejects unsupported updates, bot senders, media and oversized text',()=>{
 for(const x of [{update_id:111,edited_message:tm.message},{...tm,callback_query:{}},{...tm,message:{...tm.message,photo:[]}},{...tm,message:{...tm.message,from:{id:123,is_bot:true}}}])assert.throws(()=>normalize(tg,input(tg,x)),/EVENT_UNSUPPORTED/);
 assert.throws(()=>normalize(tg,input(tg,{...tm,message:{...tm.message,text:'x'.repeat(8193)}})),/FIELD_INVALID/);
});
test('MAX exact int64 string, stable mid and different payload conflict',()=>{
 const first=normalize(max,input(max,mm));assert.equal(first.chatId,'9223372036854775807');assert.equal(first.messageId,'mid-test-1');
 assert.equal(classify(first,normalize(max,input(max,mm))),'duplicate');
 assert.equal(classify(first,normalize(max,input(max,{...mm,message:{...mm.message,body:{...mm.message.body,text:'changed'}}}))),'conflict');
 assert.throws(()=>normalize(max,input(max,mm,{headerSecret:'incorrect-secret-001'})),/AUTH_INVALID/);
 assert.throws(()=>normalize(max,input(max,mm,{accountId:'other-bot'})),/SCOPE_MISMATCH/);
 assert.throws(()=>normalize(max,input(max,{...mm,message:{...mm.message,recipient:{chat_id:'9223372036854775806'}}})),/DIALOG_NOT_ALLOWED/);
 assert.throws(()=>normalize(max,input(max,{...mm,message:{...mm.message,recipient:{chat_id:9007199254740992}}})),/ID_PRECISION_UNSAFE/);
 assert.throws(()=>normalize(max,input(max,{...mm,update_type:'message_edited'})),/EVENT_UNSUPPORTED/);
 assert.throws(()=>normalize(max,input(max,{...mm,message:{...mm.message,body:{...mm.message.body,attachments:[{}]}}})),/EVENT_UNSUPPORTED/);
});
test('WestCall only authorized history identity; no recording URI or token in result',()=>{
 const first=normalize(wc,input(wc,wh));assert.equal(first.callId,'test-call-id');assert.equal(first.status,'Missed');assert.equal(first.eventKey,first.entityKey);
 assert(!JSON.stringify(first).includes(secret));assert(!JSON.stringify(first).includes('example.invalid'));
 assert.equal(classify(first,normalize(wc,input(wc,{...wh}))),'duplicate');
 assert.equal(classify(first,normalize(wc,input(wc,{...wh,status:'Success'}))),'conflict');
 assert.throws(()=>normalize(wc,input(wc,{...wh,crm_token:'bad-secret-for-test'})),/AUTH_INVALID/);
 assert.throws(()=>normalize(wc,input(wc,wh,{operation:'event'})),/EVENT_UNSUPPORTED/);
 assert.throws(()=>normalize(wc,input(wc,{...wh,status:'Unknown'})),/EVENT_UNSUPPORTED/);
 assert.throws(()=>normalize(wc,input(wc,{...wh,phone:'another-number'})),/PARTY_NOT_ALLOWED/);
 assert.throws(()=>normalize(wc,input(wc,wh,{accountId:'wrong-pbx'})),/SCOPE_MISMATCH/);
});
test('provider account isolation and bounded malformed JSON',()=>{
 const a=normalize(tg,input(tg,tm)),other={...tg,accountId:'separate-bot',secret:'separate-test-secret-000'};
 const b=normalize(other,input(other,tm));assert.equal(classify(a,b),'distinct');assert.notEqual(a.entityKey,b.entityKey);
 assert.throws(()=>normalize(tg,input(tg,tm,{bodyJson:'x'.repeat(65537)})),/BODY_LIMIT/);
 assert.throws(()=>normalize(tg,input(tg,tm,{bodyJson:'['})),/PAYLOAD_INVALID/);
 assert.throws(()=>normalize(tg,input(tg,tm,{bodyJson:'[]'})),/PAYLOAD_INVALID/);
 const deep=structuredClone(tm);let x=deep.message.extra={};for(let n=0;n<18;n++)x=x.a={};
 assert.throws(()=>normalize(tg,input(tg,deep)),/BODY_LIMIT/);
});
test('raw-wire numeric tokens cannot round into valid integers',()=>{
 const raw=JSON.stringify(tm);
 for(const token of ['1.0000000000000001','9007199254740990.9','1e0','1E+0','9007199254740992','-9007199254740992','-0']){
  const bodyJson=raw.replace('"update_id":111','"update_id":'+token);
  assert.throws(()=>normalize(tg,input(tg,tm,{bodyJson})),/ID_PRECISION_UNSAFE/);
 }
 const safe=normalize(tg,input(tg,tm,{bodyJson:raw.replace('"update_id":111','"update_id":9007199254740991')}));
 assert.equal(safe.kind,'text_message');
 const nested=raw.replace('"text":"synthetic hello"','"text":"synthetic hello","extra":[{"a":1.0000000000000001}]');
 assert.throws(()=>normalize(tg,input(tg,tm,{bodyJson:nested})),/ID_PRECISION_UNSAFE/);
});
test('raw-wire duplicate object keys rejected, including escaped and nested names',()=>{
 const raw=JSON.stringify(tm);
 for(const bodyJson of [
  raw.replace('"update_id":111','"update_id":112,"update_id":111'),
  raw.replace('"update_id":111','"update_id":112,"update_\\u0069d":111'),
  raw.replace('"id":-1001','"id":-1002,"id":-1001'),
  raw.replace('"text":"synthetic hello"','"text":"ignored","te\\u0078t":"synthetic hello"'),
  raw.replace('"text":"synthetic hello"','"text":"synthetic hello","extra":[{"a":1,"a":2}]')
 ])assert.throws(()=>normalize(tg,input(tg,tm,{bodyJson})),/DUPLICATE_KEY/);
 const authDuplicate=JSON.stringify(wh).replace('"crm_token":','"crm_token":"fake-token-not-authorized","crm_token":');
 assert.throws(()=>normalize(wc,input(wc,wh,{bodyJson:authDuplicate})),/DUPLICATE_KEY/);
});
test('lexical gate accepts escaped text and repeated keys in distinct objects, rejects malformed syntax',()=>{
 const text='escaped "quote" and \\ slash; numeric strings: 1.0000000000000001, 1e+4, 9007199254740990.9; literal \\u0061';
 const value={...tm,message:{...tm.message,text,extra:[{a:1},{a:2}]}};
 const parsed=normalize(tg,input(tg,value,{bodyJson:JSON.stringify(value,null,1)}));
 assert.equal(parsed.text,text);
 for(const bodyJson of ['{"a":01}','{"a":1,}','{"a":[1,]}','{"a":truefalse}','{"a":"unterminated}', '{"a":"\\q"}','{} {}'])
  assert.throws(()=>normalize(tg,input(tg,tm,{bodyJson})),/PAYLOAD_INVALID/);
 const unicodeSecret={...tg,secret:'synthetic-secret-\uFFFD'};
 assert.throws(()=>normalize(unicodeSecret,input(unicodeSecret,tm,{headerSecret:'synthetic-secret-\uD800'})),/AUTH_INVALID/);
});
test('shared response parser preserves fractional tokens as opaque non-string/non-number markers',()=>{
 const {parseBoundedProviderJson:parse,PreservedNumericLexeme}=require('../dist/core/provider-inbound.js');
 const raw='{"finalIndex":1.0000000000000001,"confidence":0.95,"nested":[1E+0,-2.5e-2,7,"1E+0"],"text":"hello"}';
 assert.throws(()=>parse(raw),/ID_PRECISION_UNSAFE/);
 const parsed=parse(raw,{preserveNonIntegerLexemes:true});
 for(const [field,token] of [[parsed.finalIndex,'1.0000000000000001'],[parsed.confidence,'0.95'],[parsed.nested[0],'1E+0'],[parsed.nested[1],'-2.5e-2']]){
  assert(field instanceof PreservedNumericLexeme);assert.equal(field.raw,token);assert.equal(typeof field,'object');assert(Object.isFrozen(field));
 }
 assert.equal(parsed.nested[2],7);assert.equal(parsed.nested[3],'1E+0');assert.equal(parsed.text,'hello');
 assert.throws(()=>parse('{"x":{"\\u0000saures_numeric_lexeme":"1.0"}}',{preserveNonIntegerLexemes:true}),/RESERVED_KEY/);
 assert.throws(()=>parse('{"confidence":0.1,"confi\\u0064ence":0.2}',{preserveNonIntegerLexemes:true}),/DUPLICATE_KEY/);
 for(const bad of ['{"a":1.}','{"a":01.1}','{"a":1e}','{"a":1e++3}'])assert.throws(()=>parse(bad,{preserveNonIntegerLexemes:true}),/PAYLOAD_INVALID/);
 assert.throws(()=>parse('{"index":9007199254740992}',{preserveNonIntegerLexemes:true}),/ID_PRECISION_UNSAFE/);
});

