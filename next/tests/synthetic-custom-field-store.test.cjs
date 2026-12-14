const assert = require('node:assert/strict');
const { test } = require('node:test');
const { inspectSyntheticCustomField, publishSyntheticCustomField } = require('../dist/core/synthetic-custom-field-store');
const ctx={actorId:'admin',scope:'demo',session:'fixture',correlationId:'c4010000-0000-4000-8000-000000000001'};
const first={scope:'demo',entity:'order',code:'category',type:'text',required:false,version:1};
function fixture(values=[null,'retail']) {
  let state={history:[],audits:[],values};
  let pending=Promise.resolve();
  const controls={grant:{actorId:'admin',scope:'demo',mayManage:true},fail:false};
  const store={transaction(work){
    const run=pending.then(async()=>{
      const next=structuredClone(state);
      const result=await work({
        async authorize(){return controls.grant;},
        async lock(){},
        async current(){return next.history.at(-1)??null;},
        async values(){return next.values;},
        async append(expected,row,audit){
          if((next.history.at(-1)?.version??0)!==expected)return false;
          next.history.push(row);next.audits.push(audit);
          if(controls.fail)throw Error('audit failure');
          return true;
        },
      });
      state=next;
      return structuredClone(result);
    });
    pending=run.catch(()=>{});
    return run;
  }};
  return {store,controls,state:()=>state};
}
test('registration and dry-run preserve domain values and history',async()=>{
  const f=fixture();
  assert.deepEqual(await inspectSyntheticCustomField(f.store,ctx,first),{compatible:true,incompatible:0,fromVersion:0});
  assert.equal(f.state().history.length,0);
  await publishSyntheticCustomField(f.store,ctx,first);
  const required={...first,version:2,required:true};
  assert.deepEqual(await inspectSyntheticCustomField(f.store,ctx,required),{compatible:false,incompatible:1,fromVersion:1});
  await assert.rejects(publishSyntheticCustomField(f.store,ctx,required),/migration required/);
  await assert.rejects(publishSyntheticCustomField(f.store,ctx,{...first,version:2,type:'integer'}),/migration required/);
  assert.deepEqual(f.state().values,[null,'retail']);
  assert.equal(f.state().history.length,1);
});
test('new required definitions reject missing existing values',async()=>{
  const f=fixture([null]);
  await assert.rejects(publishSyntheticCustomField(f.store,ctx,{...first,required:true}),/migration required/);
  assert.equal(f.state().history.length,0);
});
test('publication rechecks domain values after dry-run and rejects stale versions',async()=>{
  const f=fixture(['retail']);
  await publishSyntheticCustomField(f.store,ctx,first);
  const second={...first,version:2,required:true};
  assert.equal((await inspectSyntheticCustomField(f.store,ctx,second)).compatible,true);
  f.state().values.push(null);
  await assert.rejects(publishSyntheticCustomField(f.store,ctx,second),/migration required/);
  f.state().values.pop();
  const race=await Promise.allSettled([publishSyntheticCustomField(f.store,ctx,second),publishSyntheticCustomField(f.store,ctx,second)]);
  assert.equal(race.filter(x=>x.status==='fulfilled').length,1);
  assert.match(race.find(x=>x.status==='rejected').reason.message,/version conflict/);
  assert.deepEqual(f.state().history.map(x=>x.version),[1,2]);
  assert.deepEqual(f.state().audits.map(x=>[x.fromVersion,x.toVersion]),[[0,1],[1,2]]);
});
test('denied grants and audit failure do not publish definitions',async()=>{
  const f=fixture();
  for(const grant of [null,{actorId:'other',scope:'demo',mayManage:true},{actorId:'admin',scope:'demo',mayManage:'true'}]){
    f.controls.grant=grant;
    await assert.rejects(publishSyntheticCustomField(f.store,ctx,first),/access denied/);
  }
  f.controls.grant={actorId:'admin',scope:'demo',mayManage:true};
  await assert.rejects(publishSyntheticCustomField(f.store,ctx,{...first,scope:'other'}),/Invalid custom field context/);
  f.controls.fail=true;
  await assert.rejects(publishSyntheticCustomField(f.store,ctx,first),/audit failure/);
  assert.equal(f.state().history.length,0);
  assert.equal(f.state().audits.length,0);
});
