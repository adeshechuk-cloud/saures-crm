const {test}=require('node:test');
const assert=require('node:assert/strict');
const {assertRuntimePolicy}=require('../dist/core/runtime-policy.js');
test('runtime starts with no excluded provider variables',()=>assert.doesNotThrow(()=>assertRuntimePolicy({SAURES_PILOT_DEMO:'1',SAURES_OLLAMA_ENABLED:'0'})));
test('excluded provider configuration rejected without leaking values',()=>{for(const name of ['OPENAI_API_KEY','OPENAI_BASE_URL','AZURE_OPENAI_ENDPOINT','CHATGPT_TOKEN','openai_api_key'])assert.throws(()=>assertRuntimePolicy({[name]:'synthetic-secret'}),{message:'Forbidden AI provider configuration'});});
