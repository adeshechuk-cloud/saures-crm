import {obj,txt,num,type Actor} from './index';

// Deliberately stricter than the shared client register: personal contacts and
// legal identifiers are accessible only to the client owner or administrator.
export function profileScope(actor:Actor){
 if(actor.role==='admin')return {};
 if(actor.role==='manager')return {owner_id:actor.id};
 throw Error('Недостаточно прав');
}
function single(v:unknown,max:number,required=false){const s=txt(v,max,required);if(/[\r\n\x00-\x1f\x7f]/.test(s))throw Error('Недопустимый символ');return s}
function optionalPhone(v:unknown){const s=single(v,40);if(s&&!/^\+?[0-9 ()-]{5,40}$/.test(s))throw Error('Некорректный телефон');if(s&&s.replace(/\D/g,'').length<5)throw Error('Некорректный телефон');return s}
function optionalEmail(v:unknown){const s=single(v,254);if(s&&!/^[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+$/.test(s))throw Error('Некорректная электронная почта');return s}
export function contactInput(v:unknown){const x=obj(v,['name','position','phone','email','messenger','notes']);return {name:single(x.name,250,true),position:single(x.position,250),phone:optionalPhone(x.phone),email:optionalEmail(x.email),messenger:single(x.messenger,250),notes:txt(x.notes,2000,false)}}
export function revision(v:unknown){return num(v,0n,1000000000n)}
export function contactUpdate(v:unknown){const x=obj(v,['revision','contact']);return {revision:revision(x.revision),contact:contactInput(x.contact)}}
function digits(v:unknown,lengths:number[]){const s=single(v,20);if(s&&(!/^\d+$/.test(s)||!lengths.includes(s.length)))throw Error('Некорректный формат реквизитов');return s}
function checksum(s:string,weights:number[]){return weights.reduce((sum,w,i)=>sum+w*Number(s[i]),0)%11%10}
export function validInn(s:string){return s.length===10?checksum(s,[2,4,10,3,5,9,4,6,8])===Number(s[9]):s.length===12&&checksum(s,[7,2,4,10,3,5,9,4,6,8])===Number(s[10])&&checksum(s,[3,7,2,4,10,3,5,9,4,6,8])===Number(s[11])}
export function requisiteInput(v:unknown,kind:string){const x=obj(v,['revision','legal_name','inn','kpp','ogrn','legal_address']);const inn=digits(x.inn,kind==='Организация'?[10]:[12]),kpp=digits(x.kpp,[9]),ogrn=digits(x.ogrn,kind==='Организация'?[13]:[15]);if(kind==='Физлицо')throw Error('Реквизиты организаций и ИП не применяются к физлицам');if(inn&&!validInn(inn))throw Error('Неверная контрольная цифра ИНН');if(kind==='ИП'&&kpp)throw Error('КПП для ИП не указывается');if(ogrn&&(BigInt(ogrn.slice(0,-1))%(ogrn.length===13?11n:13n))%10n!==BigInt(ogrn.at(-1)!))throw Error('Неверная контрольная цифра ОГРН');return{revision:revision(x.revision),legal_name:single(x.legal_name,500),inn,kpp,ogrn,legal_address:txt(x.legal_address,1000,false)}}
export function revisionMatches(current:bigint|undefined,expected:bigint){return (current??0n)===expected}
