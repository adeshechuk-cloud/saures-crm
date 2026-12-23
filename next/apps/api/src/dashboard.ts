import {BadRequestException,Controller,Get,Query,Req,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Database} from './db';
import {AuthGuard,Request} from './auth';
import {dashboardRange,dashboardScope,dashboardStages,type Dashboard,type DashboardMessage} from '../../../packages/contracts';
@Controller('api/pilot/dashboard') @UseGuards(AuthGuard)
export class DashboardController {
 constructor(private db:Database){}
 @Get() async summary(@Req() r:Request,@Query('days') days?:string,@Query('pipeline') pipeline?:string):Promise<Dashboard>{
  let p;try{p=dashboardRange(days,pipeline,new Date())}catch(e){throw new BadRequestException((e as Error).message)}
  const scope=dashboardScope(r.actor.role,r.actor.id),staff=r.actor.role!=='viewer',direction=p.pipeline==='Все направления'?{}:{pipeline:p.pipeline},textRange={gte:p.from,lt:p.end},dateRange={gte:new Date(p.from+'T00:00:00Z'),lt:new Date(p.end+'T00:00:00Z')};
  return this.db.$transaction(async t=>{
   const dealWhere={...scope,...direction,stage:{notIn:['Успешна','Проиграна']}},taskWhere={...scope,status:{notIn:['Выполнена','Отменена']}};
   const [leads,deals,stages,orders,openTasks,tasks,recentTasks,clientCount,companyCount,productCount]=await Promise.all([
    t.lead.count({where:{...scope,...direction,created:textRange}}),t.deal.aggregate({where:dealWhere,_count:true,_sum:{amount:true}}),t.deal.groupBy({by:['stage'],where:dealWhere,_count:{_all:true}}),
    p.pipeline==='Все направления'?t.order.aggregate({where:{...scope,created:textRange,status:{not:'Отменён'}},_count:true,_sum:{total:true}}):null,
    t.task.count({where:taskWhere}),t.task.findMany({where:{...taskWhere,due:{not:''}},orderBy:[{due:'asc'},{id:'desc'}],take:5}),t.task.findMany({where:scope,orderBy:[{updated:'desc'},{id:'desc'}],take:4}),
    t.client.count({where:{merged_into:null,...scope}}),t.client.count({where:{merged_into:null,...scope,kind:{in:['Организация','ИП']}}}),t.product.count()]);
   const [calls,mail,chat,phoneCount,mailCount,telegramCount,maxCount,tickets,openTickets,shipments,shipmentCount,cloudSnapshots]=staff?await Promise.all([
    t.call.findMany({where:{...scope,occurred:textRange},orderBy:[{occurred:'desc'},{id:'desc'}],take:4,select:{id:true,client_id:true,occurred:true,direction:true,outcome:true}}),
    t.mailMessage.findMany({where:{...scope,received_at:dateRange},orderBy:[{received_at:'desc'},{id:'desc'}],take:4,select:{id:true,client_id:true,received_at:true,subject:true}}),
    Promise.all(['telegram','max'].map(channel=>t.messengerMessage.findMany({where:{...scope,channel,received_at:dateRange},orderBy:[{received_at:'desc'},{id:'desc'}],take:4,select:{id:true,client_id:true,received_at:true,channel:true}}))).then(a=>a.flat()),
    t.call.count({where:{...scope,occurred:textRange}}),t.mailMessage.count({where:{...scope,received_at:dateRange}}),t.messengerMessage.count({where:{...scope,channel:'telegram',received_at:dateRange}}),t.messengerMessage.count({where:{...scope,channel:'max',received_at:dateRange}}),
    t.serviceTicket.findMany({where:scope,orderBy:[{updated:'desc'},{id:'desc'}],take:4,select:{id:true,client_id:true,title:true,status:true,updated:true}}),t.serviceTicket.count({where:{...scope,status:{notIn:['Решена','Закрыта']}}}),
    t.$queryRaw<{order_id:bigint;status:string;tracking_ref:string}[]>`SELECT s.order_id,s.status,s.tracking_ref FROM saures_pilot.pilot_cdek_shipments s JOIN saures_pilot.orders o ON o.id=s.order_id WHERE s.status IN ('created','accepted','in_transit','ready_for_pickup','returning') AND (${r.actor.role==='admin'} OR o.owner_id=${r.actor.id}) ORDER BY s.observed_at DESC,s.shipment_ref LIMIT 1`,
    t.$queryRaw<{count:bigint}[]>`SELECT count(*) AS count FROM saures_pilot.pilot_cdek_shipments s JOIN saures_pilot.orders o ON o.id=s.order_id WHERE s.status IN ('created','accepted','in_transit','ready_for_pickup','returning') AND (${r.actor.role==='admin'} OR o.owner_id=${r.actor.id})`,
    r.actor.role==='admin'?t.cloudTelemetry.count():Promise.resolve(null)
   ]):[[],[],[],0,0,0,0,[],null,[],[],null] as const;
   const ids=[...new Set([...tasks,...recentTasks,...calls,...mail,...chat,...tickets].map(x=>x.client_id).filter((x):x is bigint=>x!==null))];
   const clients=await t.client.findMany({where:{id:{in:ids},merged_into:null,...scope},select:{id:true,name:true}}),names=new Map(clients.map(c=>[c.id,c.name]));const name=(id:bigint|null)=>id===null?'Клиент не указан':names.get(id)??'Клиент недоступен';
   const task=(x:typeof tasks[number])=>({id:String(x.id),title:x.title,client:name(x.client_id),due:x.due,status:x.status});
   const messages:DashboardMessage[]=[...calls.map(x=>({id:String(x.id),channel:'phone' as const,client:name(x.client_id),title:x.direction+' · '+x.outcome,at:x.occurred})),...mail.map(x=>({id:String(x.id),channel:'mail' as const,client:name(x.client_id),title:x.subject,at:x.received_at.toISOString()})),...chat.map(x=>({id:String(x.id),channel:x.channel==='telegram'?'telegram' as const:'max' as const,client:name(x.client_id),title:'Входящее сообщение',at:x.received_at.toISOString()}))];
   messages.sort((a,b)=>b.at.localeCompare(a.at)||a.channel.localeCompare(b.channel)||b.id.localeCompare(a.id));
   return {scope:r.actor.role==='admin'?'Все сотрудники':'Мои записи',period:{from:p.from,to:p.to,days:p.days,pipeline:p.pipeline},leads,deals:deals._count,dealTotal:String(deals._sum.amount??0n),clients:clientCount,companies:companyCount,products:productCount,orders:orders?orders._count:null,orderTotal:orders?String(orders._sum.total??0n):null,openTasks,stages:dashboardStages.map(label=>({label,count:stages.find(x=>x.stage===label)?._count._all??0})),tasks:tasks.map(task),recentTasks:recentTasks.map(task),messages,channelCounts:{phone:phoneCount,mail:mailCount,telegram:telegramCount,max:maxCount},shipments:staff?{active:Number(shipmentCount[0]?.count??0n),latest:shipments[0]?{order:String(shipments[0].order_id),status:shipments[0].status,tracking:shipments[0].tracking_ref}:null}:null,tickets:staff?tickets.map(x=>({id:String(x.id),title:x.title,client:name(x.client_id),status:x.status,at:x.updated})):null,openTickets,cloudSnapshots};
  },{isolationLevel:Prisma.TransactionIsolationLevel.RepeatableRead});
 }
}
