const {test}=require('node:test');const assert=require('node:assert/strict');
const {taskReadScope,taskClientUnchanged}=require('../dist/core/index.js');
const {integrationInput,verifiedEventPayload}=require('../dist/core/integration.js');
const actor=(role,id)=>({role,id,name:'Demo'});
test('task visibility defaults to own owner except administrator',()=>{assert.deepEqual(taskReadScope(actor('admin',1n)),{});assert.deepEqual(taskReadScope(actor('manager',2n)),{owner_id:2n});assert.deepEqual(taskReadScope(actor('viewer',3n)),{owner_id:3n});});
test('task client is immutable including null association',()=>{assert(taskClientUnchanged(1n,1n));assert(taskClientUnchanged(null,null));assert(!taskClientUnchanged(1n,2n));assert(!taskClientUnchanged(null,1n));assert(!taskClientUnchanged(1n,null));});
const row=()=>integrationInput({provider:'unf',direction:'inbound',kind:'ping',event_key:'DEMO-VERIFY',payload:{fail_first:0}});
test('queue revalidation accepts canonical event and rejects corrupted payload',()=>{const r=row();assert.deepEqual(verifiedEventPayload(r),{fail_first:0});for(const patch of [{payload:'{'},{payload:'{"fail_first":1}'},{payload_hash:'0'.repeat(64)},{provider:'cdek'},{direction:'outbound'},{kind:'unf.map'},{event_key:'LIVE-1'}])assert.throws(()=>verifiedEventPayload({...r,...patch}));});
// A normalized fixture for every registered kind; verification must round-trip all adapters.
test('all registered event kinds round trip through persistence verification',()=>{
 const t='2026-12-09T08:00:00.000Z',a='DEMO-A',b='DEMO-B';
 const cases=[
 ['unf','ping',{fail_first:0}],['unf','order.check',{order_id:'1'},'outbound'],
 ['unf','unf.map',{entity:'client',entity_id:'1',external_id:a}],['unf','unf.product.snapshot',{external_id:a,revision:'1',retail:'100',dealer:'80',stock:'5'}],['unf','unf.finance.snapshot',{external_id:a,revision:'1',invoiced:'100',paid:'50',realized:'0'}],['unf','unf.order.prepare',{order_id:'1'},'outbound'],
 ['bitrix','bitrix.map',{entity:'client',entity_id:'1',external_id:a}],['bitrix','bitrix.order.snapshot',{external_id:a,revision:'1',client_external_id:b,created:'2026-12-09',status:'Новый',payment:'Не оплачен',shipping:'Не отправлен',delivery_fee:'0',total:'100',items:[{product_external_id:'DEMO-P',quantity:'1',unit_price:'100',discount_bp:'0',line_total:'100'}]}],['bitrix','bitrix.order.reconcile',{external_id:a},'outbound'],
 ['saures-cloud','cloud.map',{device_id:'1',external_id:a,serial:'demo-s'}],['saures-cloud','cloud.telemetry.snapshot',{external_id:a,revision:'1',observed_at:t,last_seen_at:t,reported_state:'online',battery_mv:3600,signal_dbm:-90,firmware:'4.4.5'}],['saures-cloud','cloud.event',{external_id:a,external_event_id:b,occurred_at:t,code:'connection_lost',severity:'warning'}],
 ['telephony','telephony.map',{entity:'employee',entity_id:'1',alias:a}],['telephony','telephony.call.completed',{external_id:a,employee_alias:b,client_alias:'DEMO-C',direction:'incoming',outcome:'answered',occurred:t,duration:60,recording_ref:null}],['telephony','telephony.transcript',{external_id:a,transcript:'Тест'}],
 ['email','mail.map',{entity:'mailbox',entity_id:'1',alias:a}],['email','mail.message.received',{mailbox_alias:a,sender_alias:b,external_id:'DEMO-C',thread_id:'DEMO-T',received_at:t,subject:'Тест',body:'Тест'}],
 ['telegram','messenger.map',{entity:'account',entity_id:'1',account_alias:a,chat_alias:''}],['max','messenger.message.received',{account_alias:a,chat_alias:b,external_id:'DEMO-C',received_at:t,body:'Тест'}],
 ['cdek','cdek.quote.snapshot',{quote_ref:a,order_id:'1',service:'pickup',destination_ref:b,fee_kopecks:'100',min_days:'1',max_days:'2',quoted_at:t,expires_at:'2026-12-10T08:00:00.000Z'}],['cdek','cdek.shipment.snapshot',{shipment_ref:a,tracking_ref:b,order_id:'1',quote_ref:null,revision:'1',observed_at:t,status:'created'}]];
 assert.deepEqual(cases.map(c=>c[1]).sort(),[...require('../dist/core/integration.js').kinds].sort());
 for(const [provider,kind,payload,direction='inbound'] of cases){const r=integrationInput({provider,kind,direction,payload,event_key:'DEMO-ALL'});assert.deepEqual(verifiedEventPayload(r),JSON.parse(r.payload),kind);}
});
