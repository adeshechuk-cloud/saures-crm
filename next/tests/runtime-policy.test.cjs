const {test}=require('node:test');
const assert=require('node:assert/strict');
const {assertRuntimePolicy}=require('../dist/core/runtime-policy.js');
test('runtime starts with no excluded provider variables',()=>assert.doesNotThrow(()=>assertRuntimePolicy({SAURES_PILOT_DEMO:'1',SAURES_OLLAMA_ENABLED:'0'})));
test('excluded provider configuration rejected without leaking values',()=>{for(const name of ['OPENAI_API_KEY','OPENAI_BASE_URL','AZURE_OPENAI_ENDPOINT','CHATGPT_TOKEN','openai_api_key'])assert.throws(()=>assertRuntimePolicy({[name]:'synthetic-secret'}),{message:'Forbidden AI provider configuration'});});
test('model sidecars and arbitrary integration transports fail closed',()=>{
 for(const env of [
  {SAURES_OLLAMA_ENABLED:'1'},
  {SAURES_N8N_WEBHOOK_URL:'synthetic-value'},
  {generic_http_base_url:'synthetic-value'},
 ]) assert.throws(()=>assertRuntimePolicy(env), /disabled|Unapproved/);
});
test('live communication transport flags fail closed, not standalone fixture config',()=>{
 for(const name of ['MAIL','SMTP','IMAP','TELEGRAM','MAX','WESTCALL','SPEECHKIT','BOT']){
  const flag='SAURES_'+name+'_ENABLED';
  assert.doesNotThrow(()=>assertRuntimePolicy({[flag]:'0'}));
  assert.doesNotThrow(()=>assertRuntimePolicy({[flag]:undefined}));
  for(const value of ['1','true','yes','','synthetic-secret'])assert.throws(()=>assertRuntimePolicy({[flag]:value}),{message:'Live communication transport is disabled'});
 }
 assert.throws(()=>assertRuntimePolicy({saures_telegram_enabled:'1'}),{message:'Live communication transport is disabled'});
 assert.doesNotThrow(()=>assertRuntimePolicy({SAURES_PILOT_DEMO:'1',SAURES_MAIL_FIXTURE_PATH:'synthetic-fixture'}));
});
