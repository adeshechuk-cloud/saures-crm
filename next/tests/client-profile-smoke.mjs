// Full demo stack only. Exercises real HTTP authorization and persistence.
import assert from 'node:assert/strict';
const base='http://127.0.0.1:8790/api/pilot/';
async function call(path,token,method='GET',body,status=200){const res=await fetch(base+path,{method,headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)}),signal:AbortSignal.timeout(10000)});assert.equal(res.status,status,method+' '+path+' '+await res.clone().text());return res.json()}
const log=async role=>(await call('auth/login',null,'POST',{login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD']})).token;
const admin=await log('admin'),manager=await log('manager'),viewer=await log('viewer');const fields={name:'DEMO PROFILE OWNER',kind:'Организация',city:'Демо',status:'Активный'};
const own=await call('clients',manager,'POST',fields,201),foreign=await call('clients',admin,'POST',{...fields,name:'DEMO PROFILE FOREIGN'},201);const url='clients/'+own.id+'/profile',other='clients/'+foreign.id+'/profile';
await call(url,null,'GET',undefined,401);await call(url,viewer,'GET',undefined,403);await call(other,manager,'GET',undefined,404);
const contact={name:'Демо-контакт',position:'Инженер',phone:'',email:'demo@example.invalid',messenger:'',notes:''};
const c=await call(url+'/contacts',manager,'POST',contact,201);assert.equal(c.revision,'1');assert.equal((await call(url,admin)).contacts[0].id,c.id);
await call(other+'/contacts/'+c.id,admin,'PATCH',{revision:'1',contact},404);
const edit=await call(url+'/contacts/'+c.id,manager,'PATCH',{revision:'1',contact:{...contact,position:'Руководитель'}},200);assert.equal(edit.revision,'2');await call(url+'/contacts/'+c.id,manager,'PATCH',{revision:'1',contact},409);
await call(url+'/contacts/'+c.id+'/archive',manager,'POST',{revision:'2'},201);assert.equal((await call(url,manager)).contacts.length,0);
const legal={revision:'0',legal_name:'ООО Демо',inn:'',kpp:'',ogrn:'',legal_address:'Демонстрационный адрес'};assert.equal((await call(url+'/requisites',manager,'PUT',legal)).revision,'1');await call(url+'/requisites',manager,'PUT',legal,409);assert.equal((await call(url,admin)).requisites.legal_name,legal.legal_name);await call('clients/'+own.id,manager,'PATCH',{...fields,kind:'Физлицо'},409);
console.log('Integrated contact and requisite scope, revisions, archive and kind guard passed');
