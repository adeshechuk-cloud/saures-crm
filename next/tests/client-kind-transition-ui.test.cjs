const assert=require('node:assert/strict');const {test}=require('node:test');const fs=require('node:fs');const ts=require('typescript');
const prior=require.extensions['.ts'];require.extensions['.ts']=(m,p)=>{const a=ts.transpileModule(fs.readFileSync(p,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,esModuleInterop:true},reportDiagnostics:true});assert.deepEqual(a.diagnostics,[]);m._compile(a.outputText,p)};
let api;try{api=require('../apps/web/src/client-kind-transition.ts')}finally{if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts']}
test('preflight rejects wrong record/kind, unsupported options, duplicates and missing current kind',()=>{
 const allowed={id:'11',kind:'ИП',allowedKinds:['Организация','ИП','Физлицо']};assert.deepEqual(api.readKindTransition(allowed,'11','ИП'),allowed);
 for(const change of [{id:'12'},{kind:'Организация'},{allowedKinds:['ИП','ИП']},{allowedKinds:['ИП','unknown']},{allowedKinds:['Физлицо']},{allowedKinds:null},{extra:'secret'}])assert.equal(api.readKindTransition({...allowed,...change},'11','ИП'),null);
 assert.equal(api.readKindTransition({...allowed,id:'01'},'01','ИП'),null);assert.equal(api.readKindTransition(allowed,'11','unsupported'),null);
});
test('cross-category target uses new definition context, same category uses original record, invalid identity fails closed',()=>{
 assert.deepEqual(api.clientKindFieldContext('Физлицо'),{entity:'client'});
 assert.deepEqual(api.clientKindFieldContext('ИП',{id:'11',kind:'Организация'}),{entity:'company',id:'11'});
 assert.deepEqual(api.clientKindFieldContext('Физлицо',{id:'11',kind:'Физлицо'}),{entity:'client',id:'11'});
 assert.deepEqual(api.clientKindFieldContext('ИП',{id:'11',kind:'Физлицо'}),{entity:'company'});
 assert.deepEqual(api.clientKindFieldContext('Физлицо',{id:'11',kind:'ИП'}),{entity:'client'});
 assert.equal(api.clientKindFieldContext('ИП',{id:'11',kind:'legacy'}),null);assert.equal(api.clientKindFieldContext('Физлицо',{id:'01',kind:'ИП'}),null);assert.equal(api.clientKindFieldContext('unknown'),null);
});
