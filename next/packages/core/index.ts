import {randomBytes,scryptSync,timingSafeEqual,createHash} from 'node:crypto';
export const roles=['admin','manager','viewer'] as const;
export type Role=typeof roles[number];
export type Actor={id:bigint;name:string;role:Role};
export function allowed(role:unknown,operation:'read'|'write'|'catalog'):boolean{return roles.includes(role as Role)&&(operation==='read'||role==='admin'||(operation==='write'&&role==='manager'))}
export function loginName(v:unknown){if(typeof v!=='string'||!/^[a-zA-Z0-9._-]{3,48}$/.test(v))throw Error('Некорректный логин');return v.toLowerCase()}
export function passwordHash(password:string){if(typeof password!=='string'||password.length<12||password.length>128)throw Error('Пароль: 12–128 символов');const salt=randomBytes(16);return salt.toString('hex')+':'+scryptSync(password,salt,64).toString('hex')}
export function verifyPassword(password:unknown,hash:string){if(typeof password!=='string'||password.length>128||!/^[a-f0-9]{32}:[a-f0-9]{128}$/.test(hash))return false;const [salt,key]=hash.split(':');return timingSafeEqual(scryptSync(password,Buffer.from(salt,'hex'),64),Buffer.from(key,'hex'))}
export function tokenHash(token:string){return createHash('sha256').update(token).digest('hex')}
export function newToken(){return randomBytes(32).toString('hex')}
export function bearer(value:unknown){if(typeof value!=='string'||!/^Bearer [a-f0-9]{64}$/.test(value))throw Error('Требуется авторизация');return tokenHash(value.slice(7))}
export function obj(v:unknown,keys:readonly string[]):Record<string,unknown>{if(!v||typeof v!=='object'||Array.isArray(v)||Object.keys(v).some(k=>!keys.includes(k)))throw Error('Недопустимые поля');return v as Record<string,unknown>}
export function txt(v:unknown,max=250,required=true){if(typeof v!=='string'||v.trim().length>max||v.includes('\0')||(required&&!v.trim()))throw Error('Некорректный текст');return v.trim()}
export function choice(v:unknown,options:readonly string[]){if(typeof v!=='string'||!options.includes(v))throw Error('Недопустимое значение');return v}
export function num(v:unknown,min=0n,max=10000000000000n){if(typeof v!=='string'||!/^\d{1,19}$/.test(v))throw Error('Ожидается целое число в строке');const n=BigInt(v);if(n<min||n>max)throw Error('Число вне допустимого диапазона');return n}
export const id=(v:unknown)=>num(v,1n,9223372036854775807n);
export const clientStatus=['Потенциальный','Активный','Неактивный','Приостановлен'];
export const taskStatus=['Открыта','В работе','Выполнена','Отменена'];
export const orderStatus=['Новый','В обработке','Согласован','Комплектуется','Выполнен','Отменён'];
export function clientInput(v:unknown){const x=obj(v,['name','kind','city','status']);return {name:txt(x.name),kind:choice(x.kind,['Организация','ИП','Физлицо']),city:txt(x.city,250,false),status:choice(x.status,clientStatus)}}
// Original snapshots compare persisted values without applying desired-write normalization.
function originalText(v:unknown){if(typeof v!=='string'||/[\u0000\uD800-\uDFFF]/u.test(v))throw Error('Invalid original text');return v}
const originalId=(v:unknown)=>v===null?null:id(v);
export function snapshotMatches(row:object,expected:object){return Object.entries(expected).every(([key,value])=>(row as Record<string,unknown>)[key]===value)}
export function clientExpectedInput(v:unknown){const x=obj(v,['name','kind','city','status','owner_id']);return{name:originalText(x.name),kind:originalText(x.kind),city:originalText(x.city),status:originalText(x.status),owner_id:originalId(x.owner_id)}}
const productFields=['sku','name','category','retail','dealer','stock','active'] as const;
export function productInput(v:unknown){const x=obj(v,productFields);return{sku:txt(x.sku,100),name:txt(x.name),category:txt(x.category,250,false),retail:num(x.retail),dealer:num(x.dealer),stock:num(x.stock,0n,100000000n),active:num(x.active,0n,1n)}}
// Match the exact previously displayed record, including legacy text spacing
// and stored bigint values. The desired write still uses productInput limits.
export function productExpectedInput(v:unknown){const x=obj(v,productFields);const text=(value:unknown)=>{if(typeof value!=='string'||/[\u0000\uD800-\uDFFF]/u.test(value))throw Error('Некорректный снимок товара');return value};const max=9223372036854775807n;return{sku:text(x.sku),name:text(x.name),category:text(x.category),retail:num(x.retail,0n,max),dealer:num(x.dealer,0n,max),stock:num(x.stock,0n,max),active:num(x.active,0n,1n)}}
export function date(v:unknown){const d=txt(v,10,false);if(d&&(!/^\d{4}-\d{2}-\d{2}$/.test(d)||!Number.isFinite(Date.parse(d))||new Date(d).toISOString().slice(0,10)!==d))throw Error('Некорректная дата');return d}
export function taskInput(v:unknown){const x=obj(v,['title','client_id','due','status']);return{title:txt(x.title),client_id:x.client_id===null?null:id(x.client_id),due:date(x.due),status:choice(x.status,taskStatus)}}
export function taskExpectedInput(v:unknown){const x=obj(v,['title','client_id','due','status','owner_id']);return{title:originalText(x.title),client_id:originalId(x.client_id),due:originalText(x.due),status:originalText(x.status),owner_id:id(x.owner_id)}}
export function orderInput(v:unknown){const x=obj(v,['client_id','request_id','delivery_fee','items']);const request=txt(x.request_id,80);if(!/^[a-zA-Z0-9_-]{16,80}$/.test(request)||!Array.isArray(x.items)||x.items.length<1||x.items.length>50)throw Error('Некорректный запрос заказа');const items=x.items.map(i=>{const p=obj(i,['product_id','quantity']);return{product_id:id(p.product_id),quantity:num(p.quantity,1n,100000n)}});if(new Set(items.map(i=>i.product_id.toString())).size!==items.length)throw Error('Повтор позиции');return{client_id:id(x.client_id),request_id:request,delivery_fee:num(x.delivery_fee),items}}
export function orderHash(x:ReturnType<typeof orderInput>){return tokenHash(JSON.stringify(x,(_k,v)=>typeof v==='bigint'?v.toString():v))}
export function priceLine(unit:bigint,quantity:bigint){const total=unit*quantity;if(unit<0n||quantity<1n||total>10000000000000n)throw Error('Сумма вне диапазона');return total}
export function totalPrice(lines:bigint[],fee:bigint){const total=lines.reduce((a,b)=>a+b,fee);if(fee<0n||lines.some(v=>v<0n)||total>10000000000000n)throw Error('Сумма вне диапазона');return total}
export function transport<T>(value:T):unknown{return JSON.parse(JSON.stringify(value,(_k,v)=>typeof v==='bigint'?v.toString():v))}

export const pipelines=['Розница','B2B','Дилеры','ЖКХ','Проекты','Экспорт'];
export const stages=['Выявление потребностей','Подбор оборудования','КП отправлено','Переговоры','Счёт выставлен','Успешна','Проиграна','Отложена'];
export const terminal=(stage:string)=>['Успешна','Проиграна'].includes(stage);
export const DISCOUNT_LIMIT=1000n;
const leadFields=['title','pipeline','source','need'] as const;
function parseLeadFields(x:Record<string,unknown>){return{title:txt(x.title),pipeline:choice(x.pipeline,pipelines),source:txt(x.source,100),need:txt(x.need,5000,false)}}
export function leadInput(v:unknown){const x=obj(v,['client_id',...leadFields]);return{client_id:id(x.client_id),...parseLeadFields(x)}}
export function leadEditInput(v:unknown){return parseLeadFields(obj(v,leadFields))}
export function leadExpectedInput(v:unknown){const x=obj(v,[...leadFields,'status','reason','client_id','owner_id']);return{title:originalText(x.title),pipeline:originalText(x.pipeline),source:originalText(x.source),need:originalText(x.need),status:originalText(x.status),reason:originalText(x.reason),client_id:id(x.client_id),owner_id:id(x.owner_id)}}
export function dealInput(v:unknown){const x=obj(v,['title','pipeline','need','stage','amount','probability','next_action','next_due','reason']);const stage=choice(x.stage,stages),reason=txt(x.reason,1000,false),next_action=txt(x.next_action,250,false),next_due=date(x.next_due);const p=num(x.probability,0n,100n);if(!terminal(stage)&&(!next_action||!next_due))throw Error('Укажите следующее действие и срок');if(stage==='Проиграна'&&!reason)throw Error('Укажите причину отказа');return{title:txt(x.title),pipeline:choice(x.pipeline,pipelines),need:txt(x.need,5000,false),stage,amount:num(x.amount),probability:stage==='Успешна'?100n:stage==='Проиграна'?0n:p,next_action,next_due,reason}}
export function dealExpectedInput(v:unknown){const x=obj(v,['title','pipeline','need','stage','amount','probability','next_action','next_due','reason','client_id','owner_id','lead_id']);const max=9223372036854775807n;return{title:originalText(x.title),pipeline:originalText(x.pipeline),need:originalText(x.need),stage:originalText(x.stage),amount:num(x.amount,0n,max),probability:num(x.probability,0n,max),next_action:originalText(x.next_action),next_due:originalText(x.next_due),reason:originalText(x.reason),client_id:id(x.client_id),owner_id:id(x.owner_id),lead_id:originalId(x.lead_id)}}
export function quoteInput(v:unknown,today:string){const x=obj(v,['title','tier','valid_until','terms','items']);const valid_until=date(x.valid_until);if(!valid_until||valid_until<today)throw Error('Срок КП истёк');if(!Array.isArray(x.items)||x.items.length<1||x.items.length>50)throw Error('Укажите 1–50 позиций');const items=x.items.map(i=>{const p=obj(i,['product_id','quantity','discount_bp']);return{product_id:id(p.product_id),quantity:num(p.quantity,1n,10000n),discount_bp:num(p.discount_bp,0n,10000n)}});if(new Set(items.map(i=>String(i.product_id))).size!==items.length)throw Error('Повтор позиции');return{title:txt(x.title),tier:choice(x.tier,['retail','dealer']),valid_until,terms:txt(x.terms,5000,false),items}}
export function discountLine(unit:bigint,quantity:bigint,bp:bigint){if(unit<0n||quantity<1n||bp<0n||bp>10000n)throw Error('Некорректная позиция');const total=(unit*quantity*(10000n-bp)+5000n)/10000n;return totalPrice([total],0n)}
export function quoteStatus(discounts:bigint[]){return discounts.some(x=>x>DISCOUNT_LIMIT)?'На согласовании':'Готово'}
export function weighted(amount:bigint,probability:bigint){if(amount<0n||probability<0n||probability>100n)throw Error('Некорректный прогноз');return(amount*probability+50n)/100n}

// Partner state machine and authorization, shared with the pilot API.
export const partnerKinds=['Монтаж','Диагностика','Консультация','Гарантия','Настройка'];
export const partnerSteps:Record<string,string[]>={
 'Передана':['Принята','Отклонена'], 'Принята':['Связь с клиентом','Отказ клиента'],
 'Связь с клиентом':['Монтаж запланирован','Отказ клиента'], 'Монтаж запланирован':['В работе','Отказ клиента'],
 'В работе':['Отказ клиента'], 'Требуется доработка':[]
};
export function partnerAccess(actor:{id:bigint;dealer_id:bigint;role:string},a:{dealer_id:bigint;installer_id:bigint|null;active:bigint}){return a.active===1n&&a.dealer_id===actor.dealer_id&&(actor.role==='owner'||(actor.role==='installer'&&a.installer_id===actor.id))}
export function partnerTransition(current:string,next:string){return (partnerSteps[current]??[]).includes(next)}
export function partnerReassign(status:string){return ['Передана','Отклонена','Отказ клиента'].includes(status)}
export function partnerDeadline(now:Date,hours:number){return new Date(now.getTime()+hours*3600000).toISOString()}
export function partnerRequestInput(v:unknown){const x=obj(v,['client_id','title','kind','address','need']);return{client_id:id(x.client_id),title:txt(x.title),kind:choice(x.kind,partnerKinds),address:txt(x.address,500,false),need:txt(x.need,5000)}}
export function partnerStepInput(v:unknown){const x=obj(v,['status','reason','visit']);const status=txt(x.status,80),reason=txt(x.reason,1000,false),visit=date(x.visit);if(['Отклонена','Отказ клиента'].includes(status)&&!reason)throw Error('Укажите причину');if(status==='Монтаж запланирован'&&!visit)throw Error('Укажите дату выезда');return{status,reason,visit}}
export function partnerPhoto(v:unknown){const x=obj(v,['mime','base64']);const mime=choice(x.mime,['image/jpeg','image/png']);if(typeof x.base64!=='string'||x.base64.length>1398104||!/^[A-Za-z0-9+/]+={0,2}$/.test(x.base64))throw Error('Некорректное фото');const content=Buffer.from(x.base64,'base64');if(content.length>1048576||content.toString('base64')!==x.base64)throw Error('Некорректный размер или кодировка');const signature=mime==='image/png'?'89504e470d0a1a0a':'ffd8ff';if(!content.toString('hex',0,8).startsWith(signature))throw Error('Некорректная сигнатура');return{mime,content}}
export function partnerReportInput(v:unknown,kind:string){const x=obj(v,['work','serials','equipment_cost','labor_cost','result','photos']);if(!Array.isArray(x.photos)||x.photos.length>2||(kind==='Монтаж'&&!x.photos.length))throw Error('Для монтажа нужно фото; максимум два');return{work:txt(x.work,5000),serials:txt(x.serials,1000,false),equipment_cost:num(x.equipment_cost),labor_cost:num(x.labor_cost),result:choice(x.result,['Полностью','Частично']),photos:x.photos.map(partnerPhoto)}}
export function partnerMetrics(rows:{status:string;accept_due:string;contact_due:string}[],now:Date){const total=rows.length,closed=rows.filter(a=>a.status==='Закрыта').length,failed=rows.filter(a=>['Отклонена','Отказ клиента','Отменена','Передана другому'].includes(a.status)).length;return{total,closed,failed,open:total-closed-failed,overdue:rows.filter(a=>a.status==='Передана'&&Date.parse(a.accept_due)<now.getTime()||a.status==='Принята'&&Date.parse(a.contact_due)<now.getTime()).length,conversion:total?Math.round(closed/total*1000)/10:0}}

// Service domain: no cloud actions or automatic warranty decisions.
export const serviceCategories=['Подключение','Связь','Показания','Прошивка','Датчики','Личный кабинет','API','Гарантия','Другое'];
export const serviceSla:Record<string,number>={P1:15,P2:60,P3:240,P4:1440};
export const serviceSteps:Record<string,string[]>={'Новая':['В работе'],'В работе':['Ожидает клиента','Передана инженеру','Решена'],'Ожидает клиента':['В работе'],'Передана инженеру':['В работе','Решена'],'Решена':['Закрыта','В работе'],'Закрыта':['В работе']};
export const rmaSteps:Record<string,string[]>={'Новая':['Диагностика'],'Диагностика':['Ремонт','Замена','Отказ'],'Ремонт':['Готово'],'Замена':['Готово'],'Готово':['Закрыта'],'Отказ':['Закрыта']};
export function serviceTransition(from:string,to:string,rma=false){return ((rma?rmaSteps:serviceSteps)[from]??[]).includes(to)}
export function serviceDeadline(now:Date,priority:string){return new Date(now.getTime()+serviceSla[choice(priority,Object.keys(serviceSla))]*60000).toISOString()}
const optionalId=(v:unknown)=>v===null||v===''?null:id(v);
export function serviceObjectInput(body:unknown){const x=obj(body,['client_id','name','address','kind','notes']);return{client_id:id(x.client_id),name:txt(x.name),address:txt(x.address,500),kind:txt(x.kind,100),notes:txt(x.notes,5000,false)}}
export function serviceDeviceInput(body:unknown){const x=obj(body,['client_id','object_id','product_id','serial','model','revision','firmware','batch','installed','notes']);const serial=txt(x.serial,100).toUpperCase();if(!/^[A-Z0-9._:-]+$/.test(serial))throw Error('Некорректный серийный номер');return{client_id:id(x.client_id),object_id:optionalId(x.object_id),product_id:optionalId(x.product_id),serial,model:txt(x.model),revision:txt(x.revision,100,false),firmware:txt(x.firmware,100,false),batch:txt(x.batch,100,false),installed:date(x.installed),notes:txt(x.notes,5000,false)}}
export function serviceTicketInput(body:unknown){const x=obj(body,['client_id','object_id','device_id','title','description','category','priority']);return{client_id:id(x.client_id),object_id:optionalId(x.object_id),device_id:optionalId(x.device_id),title:txt(x.title),description:txt(x.description,5000),category:choice(x.category,serviceCategories),priority:choice(x.priority,Object.keys(serviceSla))}}
export function serviceLink(client:bigint,object:bigint|null,device:{client_id:bigint;object_id:bigint|null}){if(device.client_id!==client||(object!==null&&object!==device.object_id))throw Error('Устройство принадлежит другому клиенту или объекту');return device.object_id}
export function serviceReplacement(oldId:bigint,client:bigint,replacement:{id:bigint;client_id:bigint}){if(oldId===replacement.id||client!==replacement.client_id)throw Error('Укажите другое устройство того же клиента');return replacement.id}

// Deterministic call review. No external model, no outbound messages.
export const callKinds=['Лид','Сделка','Поддержка','Монтаж','Пропущенный','Комментарий','Нецелевой'];
export function callScope(actor:{id:bigint;role:string},owner:bigint){return actor.role==='admin'||actor.role==='manager'&&actor.id===owner}
export function callInput(body:unknown){const x=obj(body,['external_id','client_id','direction','outcome','duration','transcript']);const external_id=txt(x.external_id,100);if(!/^[a-zA-Z0-9_-]{16,100}$/.test(external_id))throw Error('Некорректный ключ звонка');const outcome=choice(x.outcome,['answered','missed']),duration=num(x.duration,0n,86400n),transcript=txt(x.transcript,30000,false);if(outcome==='missed'&&(duration!==0n||transcript))throw Error('Пропущенный звонок без записи и длительности');return{external_id,client_id:optionalId(x.client_id),direction:choice(x.direction,['incoming','outgoing']),outcome,duration,transcript}}
export function callProposal(transcript:string,outcome:string,today:string){const text=transcript.toLowerCase();const kind=outcome==='missed'?'Пропущенный':/не (работает|переда[её]т)|неисправ|диагностик|прошивк|ошибк/.test(text)?'Поддержка':/монтаж|выезд|установить/.test(text)?'Монтаж':/(?:^|[^а-яё])кп(?:$|[^а-яё])|коммерческ|выставить сч[её]т|пришлите кп/.test(text)?'Сделка':/купить|закуп|дилер|стоимость|цена/.test(text)?'Лид':'Комментарий';const action:Record<string,string>={'Пропущенный':'Перезвонить','Поддержка':'Уточнить неисправность','Монтаж':'Уточнить параметры объекта','Сделка':'Подготовить предложение','Лид':'Уточнить потребность','Комментарий':'Уточнить результат разговора'};const evidence=outcome==='missed'?'Пропущенный звонок':transcript.slice(0,800);const models=Array.from(new Set(transcript.match(/\b(?:R[0-8]|N1)\b|Водомерка/gi)??[]));return{kind,title:kind+' · звонок',comment:evidence,next_action:action[kind],next_due:today,models,engine:'rules',evidence,needs_review:true,message:kind==='Пропущенный'?'': 'Добрый день! '+action[kind]+'. Уточним детали по оборудованию SAURES.',subject:'SAURES — '+kind}}
export function callReview(body:unknown){const x=obj(body,['revision','kind','title','comment','next_action','next_due','message','subject']);const kind=choice(x.kind,callKinds),next_action=txt(x.next_action,250,false),next_due=date(x.next_due);if(!['Нецелевой','Комментарий'].includes(kind)&&(!next_action||!next_due))throw Error('Укажите действие и срок');if(Boolean(next_action)!==Boolean(next_due))throw Error('Действие и срок задаются вместе');return{revision:num(x.revision,0n,1000000000n),kind,title:txt(x.title),comment:txt(x.comment,5000),next_action,next_due,message:txt(x.message,5000,false),subject:txt(x.subject,250,false)}}
export function analyticsRange(from:unknown,to:unknown){const a=date(from),b=date(to);if(!a||!b||a>b)throw Error('Некорректный период');return{from:a,to:b}}
export function segment(last:string|null,today:string){if(last===null)return{recency:null,segment:'Без заказов'};const recency=Math.max(0,Math.floor((Date.parse(date(today))-Date.parse(date(last)))/86400000));return{recency,segment:recency<=90?'Активный':recency<=180?'Снижение активности':recency<=365?'Неактивный':'Давно неактивный'}}
export function planInput(body:unknown){const x=obj(body,['month','target']);const month=txt(x.month,7);if(!/^\d{4}-(0[1-9]|1[0-2])$/.test(month)||!date(month+'-01'))throw Error('Некорректный месяц');return{month,target:num(x.target)}}

// Customer identity is separate from CRM and partner identities.
export function customerScope(actor:{client_id:bigint;active:bigint},mergedInto:bigint|null,requestedClient?:bigint){
 if(actor.active!==1n||mergedInto!==null||(requestedClient!==undefined&&requestedClient!==actor.client_id))throw Error('Доступ закрыт');
 return {client_id:actor.client_id};
}
export function sessionHandle(digest:string){if(!/^[a-f0-9]{64}$/.test(digest))throw Error('Некорректная сессия');return tokenHash('session-handle:'+digest)}
export function sessionScope(actor:Actor,target:bigint){return actor.role==='admin'||actor.id===target}

// Tasks are private to the assigned employee; administrators retain oversight.
export function ownedObjectScope(actor:Actor):{owner_id?:bigint}{
 if(!allowed(actor.role,'read'))throw Error('Недопустимая роль');
 return actor.role==='admin'?{}:{owner_id:actor.id};
}
export { ownedObjectScope as taskReadScope };
// Changing the client would break references from calls, orders, deals and messages.
export function taskClientUnchanged(before:bigint|null,after:bigint|null){return before===after}
// Calendar month in UTC, bounded to the same range as the calendar grid.
export function calendarMonth(raw:unknown){
 if(typeof raw!=='string'||!/^\d{4}-(0[1-9]|1[0-2])$/.test(raw))throw Error('Некорректный месяц');
 const [year,month]=raw.split('-').map(Number);if(year<1900||year>2200)throw Error('Месяц вне диапазона');
 return {gte:raw+'-01',lt:new Date(Date.UTC(year,month,1)).toISOString().slice(0,10)};
}
