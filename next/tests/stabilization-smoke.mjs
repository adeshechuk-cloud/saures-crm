// Run only on fresh synthetic data after earlier integrated smoke tests.
import assert from 'node:assert/strict';
import {verifyRevocationDuringRequest} from './auth-session-transitions.mjs';
const base='http://127.0.0.1:8790/api/pilot/';
async function call(path,token,method='GET',body,expected=200){const r=await fetch(base+path,{method,headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)}),signal:AbortSignal.timeout(10000)});assert.equal(r.status,expected,`${method} ${path}: ${await r.clone().text()}`);return r.json()}
const log=async role=>(await call('auth/login',null,'POST',{login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD']})).token;
const admin=await log('admin'),manager=await log('manager'),other=await log('manager'),viewer=await log('viewer');
await call('security/users/1/sessions',manager,'GET',undefined,403);const sessions=await call('security/users/2/sessions',manager);assert(sessions.length>=2);assert.equal(sessions.filter(s=>s.current).length,1);assert(sessions.every(s=>!('digest' in s)&&!('token' in s)));
await call('security/users/2/revoke',manager,'POST',{handle:'all-other'});await call('summary',other,'GET',undefined,401);await call('summary',manager);
const fresh=await log('manager');await call('security/users/2/revoke',admin,'POST',{handle:'all-other'});await call('summary',fresh,'GET',undefined,401);await call('summary',manager,'GET',undefined,401);
await call('admin/customers',viewer,'GET',undefined,403);
const p1={client_id:'1',login:'smoke-customer-a',password:'Synthetic-Client-A-1'},p2={client_id:'2',login:'smoke-customer-b',password:'Synthetic-Client-B-1'};
const a=await call('admin/customers',admin,'POST',p1,201);const b=await call('admin/customers',admin,'POST',p2,201);assert(!('digest' in a));await call('admin/customers',admin,'POST',p1,409);
const login=async ({login,password})=>(await call('customer/auth/login',null,'POST',{login,password})).token;
const ca=await login(p1),cb=await login(p2);await call('customer/orders',admin,'GET',undefined,401);await call('summary',ca,'GET',undefined,401);await call('partner/assignments',ca,'GET',undefined,401);
const oa=await call('customer/orders',ca),ob=await call('customer/orders',cb);assert(oa.length&&ob.length);assert(!oa.some(x=>ob.some(y=>x.id===y.id)));await call('customer/orders/'+ob[0].id,ca,'GET',undefined,404);await call('customer/orders/'+oa[0].id,ca);await call('customer/orders?client_id=2',ca).then(r=>assert.deepEqual(r,oa));
await call('customer/devices',ca);await call('customer/tickets',ca);await call('customer/installations',ca);
await call('admin/customers/'+b.id+'/disable',admin,'POST');await call('customer/orders',cb,'GET',undefined,401);await call('customer/auth/login',null,'POST',{login:p2.login,password:p2.password},401);await call('customer/orders',ca);await call('customer/auth/logout',ca,'POST');await call('customer/orders',ca,'GET',undefined,401);
assert.deepEqual(await call('health',null),{ok:true});
assert.deepEqual(await call('ready',null),{ok:true});
const securityLogin='security-test',original=process.env.PILOT_SECURITY_PASSWORD;
const testLogin=async (password,status=200)=>call('auth/login',null,'POST',{login:securityLogin,password},status);
const testA=(await testLogin(original)).token,testB=(await testLogin(original)).token;
assert.deepEqual(await call('clients?q='+encodeURIComponent('+70000000001'),testA),[]);
const staleProbe=(await testLogin(original)).token;
await verifyRevocationDuringRequest({
  adminToken:admin,adminPeerToken:await log('admin'),userToken:staleProbe,userId:'987653',userPassword:original,
});
const replacement=original+'-rotated';
await call('auth/password',testA,'POST',{current_password:'Synthetic-wrong-password',new_password:replacement},401);
await call('auth/password',testA,'POST',{current_password:original,new_password:original},400);
const [rotation,racingLogin]=await Promise.all([
 call('auth/password',testA,'POST',{current_password:original,new_password:replacement}),
 fetch(base+'auth/login',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({login:securityLogin,password:original})}),
]);
assert.equal(rotation.ok,true);
assert([200,401].includes(racingLogin.status));
if(racingLogin.status===200)await call('summary',(await racingLogin.json()).token,'GET',undefined,401);
await call('summary',testA,'GET',undefined,401);
await call('summary',testB,'GET',undefined,401);
await testLogin(original,401);
const afterRotation=(await testLogin(replacement)).token;
await call('security/users/987653/disable',afterRotation,'POST',undefined,403);
await call('security/users/1/disable',admin,'POST',undefined,400);
await call('security/users/987653/disable',admin,'POST');
await call('summary',afterRotation,'GET',undefined,401);
await testLogin(replacement,401);
const migrated='admin/customers/migrated';
await call(migrated,viewer,'GET',undefined,403);
const candidates=await call(migrated,admin);
assert.deepEqual(candidates.map(a=>[a.id,a.client_id]),[['1','1'],['987653','3']]);
assert(candidates.every(a=>!('login' in a)&&!('digest' in a)&&!('password' in a)));
const credential={login:'smoke-reissued-client',password:'Synthetic-Reissued-Client-1'};
await call(migrated+'/2',admin,'POST',credential,404);
await call(migrated+'/1',viewer,'POST',credential,403);
await call(migrated+'/1',admin,'POST',{...credential,client_id:'2'},400);
const responses=await Promise.all([credential,{...credential,login:'smoke-reissued-race'}].map(body=>
 fetch(base+migrated+'/1',{method:'POST',headers:{Authorization:'Bearer '+admin,'Content-Type':'application/json'},body:JSON.stringify(body)})));
assert.deepEqual(responses.map(r=>r.status).sort(),[201,409]);
const reissued=await responses.find(r=>r.status===201).json();
assert.equal(reissued.client_id,'1');assert(!('digest' in reissued));
const reissuedToken=await login({...credential,login:reissued.login});
assert.deepEqual(await call('customer/orders',reissuedToken),oa);
await call('admin/customers/'+reissued.id+'/disable',admin,'POST');
await call('customer/orders',reissuedToken,'GET',undefined,401);
assert.deepEqual((await call(migrated,admin)).map(a=>a.id),['987653']);
console.log('Integrated customer and session smoke passed');
