import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,NotFoundException,Param,Patch,Post,Query,Req,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {pageNumber} from '../../../packages/contracts';
import {allowed,id,obj,txt,choice,leadInput,dealInput,quoteInput,discountLine,quoteStatus,totalPrice,terminal,transport,ownedObjectScope} from '../../../packages/core';
import {Database} from './db';
import {AuthGuard,Request} from './auth';
import {verifyWriteActor} from './domain-authority';
const now=()=>new Date().toISOString();
const today=()=>now().slice(0,10);
function val<T>(f:()=>T):T{try{return f()}catch(e){throw new BadRequestException(e instanceof Error?e.message:'Некорректные данные')}}
function write(r:Request){if(!allowed(r.actor.role,'write'))throw new ForbiddenException()}
function open(stage:string){if(terminal(stage))throw new ConflictException('Сделка закрыта')}
async function audit(tx:Prisma.TransactionClient,r:Request,action:string,entity_id:bigint){await tx.pilotAudit.create({data:{actor_id:r.actor.id,action,entity_id}})}
async function client(tx:Prisma.TransactionClient,r:Request,cid:bigint){const c=await tx.client.findFirst({where:{id:cid,merged_into:null,...ownedObjectScope(r.actor)}});if(!c)throw new BadRequestException('Клиент не найден');return c}
async function deal(tx:Prisma.TransactionClient,r:Request,did:bigint){const d=await tx.deal.findFirst({where:{id:did,...ownedObjectScope(r.actor)}});if(!d)throw new NotFoundException();return d}
async function nextTask(tx:Prisma.TransactionClient,r:Request,d:Awaited<ReturnType<typeof deal>>){if(terminal(d.stage))return;const links=await tx.dealTask.findMany({where:{deal_id:d.id},select:{task_id:true}});const t=await tx.task.findFirst({where:{id:{in:links.map(x=>x.task_id)},title:d.next_action,due:d.next_due,owner_id:d.owner_id,status:{in:['Открыта','В работе']}}});if(t)return;const task=await tx.task.create({data:{title:d.next_action,client_id:d.client_id,owner_id:d.owner_id,due:d.next_due,status:'Открыта',created:now(),updated:now()}});await tx.dealTask.create({data:{deal_id:d.id,task_id:task.id}});await audit(tx,r,'sales.task.create',task.id)}
@Controller('api/pilot/sales') @UseGuards(AuthGuard)
export class SalesController {
 constructor(private db:Database){}
 private page(p:unknown){return val(()=>({skip:(pageNumber(p,1,100000)-1)*50,take:50}))}
 private async transaction<T>(r:Request,fn:(tx:Prisma.TransactionClient)=>Promise<T>){try{return transport(await this.db.$transaction(async tx=>{await verifyWriteActor(tx,r);return fn(tx)},{isolationLevel:Prisma.TransactionIsolationLevel.Serializable}))}catch(e){if(e instanceof Prisma.PrismaClientKnownRequestError&&['P2002','P2034','P2003'].includes(e.code))throw new ConflictException('Конфликт данных. Повторите после обновления.');throw e}}
 @Get('summary') async summary(@Req() r:Request){const scope=ownedObjectScope(r.actor);const data=await this.db.$queryRaw<{count:bigint;amount:bigint;weighted:bigint}[]>`SELECT count(*)::bigint AS count,coalesce(sum(amount),0)::bigint AS amount,coalesce(sum(floor((amount::numeric*probability+50)/100)),0)::bigint AS weighted FROM saures_pilot.deals WHERE stage NOT IN ('Успешна','Проиграна') AND (${r.actor.role==='admin'} OR owner_id=${scope.owner_id ?? null})`;return transport(data[0])}
 @Get('leads') async leads(@Req() r:Request,@Query('page') p?:string){return transport(await this.db.lead.findMany({where:ownedObjectScope(r.actor),orderBy:{id:'desc'},...this.page(p)}))}
 @Get('deals') async deals(@Req() r:Request,@Query('page') p?:string,@Query('q') raw?:string){
  const q=val(()=>txt(raw??'',100,false));
  const {skip,take}=this.page(p);
  const scope=ownedObjectScope(r.actor);
  if(!q)return transport(await this.db.deal.findMany({where:scope,orderBy:{id:'desc'},skip,take}));
  const did=/^[1-9][0-9]{0,17}$/.test(q)?BigInt(q):null;
  return transport(await this.db.$queryRaw`
   SELECT * FROM saures_pilot.deals
   WHERE (${scope.owner_id===undefined} OR owner_id=${scope.owner_id??null})
    AND (id=${did} OR strpos(lower(title),lower(${q}))>0
      OR strpos(lower(pipeline),lower(${q}))>0 OR strpos(lower(stage),lower(${q}))>0)
   ORDER BY id DESC OFFSET ${skip} LIMIT ${take}`);
 }
 @Get('deals/:id') async detail(@Req() r:Request,@Param('id') raw:string){
  const did=val(()=>id(raw));
  const scope=ownedObjectScope(r.actor);
  return transport(await this.db.$transaction(async tx=>{
   const d=await deal(tx,r,did);
   const [quotes,links,drafts]=await Promise.all([
    tx.quote.findMany({where:{deal_id:d.id},orderBy:{version:'desc'},take:50}),
    tx.dealTask.findMany({where:{deal_id:d.id},take:50,orderBy:{task_id:'desc'}}),
    tx.salesDraft.findMany({where:{deal_id:d.id,...scope},orderBy:{id:'desc'},take:50}),
   ]);
   const tasks=await tx.task.findMany({where:{id:{in:links.map(x=>x.task_id)},...scope}});
   return {deal:d,quotes,drafts,tasks,limit:50};
  },{isolationLevel:Prisma.TransactionIsolationLevel.RepeatableRead}));
 }
 @Get('quotes/:id') async quote(@Req() r:Request,@Param('id') raw:string){
  const qid=val(()=>id(raw));
  return transport(await this.db.$transaction(async tx=>{
   const quote=await tx.quote.findUnique({where:{id:qid}});
   if(!quote)throw new NotFoundException();
   await deal(tx,r,quote.deal_id);
   const items=await tx.quoteItem.findMany({where:{quote_id:quote.id},orderBy:{id:'asc'}});
   return {quote,items};
  },{isolationLevel:Prisma.TransactionIsolationLevel.RepeatableRead}));
 }
 @Post('leads') async createLead(@Req() r:Request,@Body() body:unknown){write(r);const input=val(()=>leadInput(body));return this.transaction(r,async tx=>{await client(tx,r,input.client_id);const l=await tx.lead.create({data:{...input,owner_id:r.actor.id,status:'Новый',reason:'',created:now(),updated:now()}});await audit(tx,r,'lead.create',l.id);return l})}
 @Post('leads/:id/status') async leadStatus(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){write(r);const lid=val(()=>id(raw));const input=val(()=>{const x=obj(body,['status','reason']);const status=choice(x.status,['Квалифицирован','Отклонён']),reason=txt(x.reason,1000,false);if(status==='Отклонён'&&!reason)throw Error('Укажите причину');return{status,reason}});return this.transaction(r,async tx=>{const l=await tx.lead.findFirst({where:{id:lid,...ownedObjectScope(r.actor)}});if(!l)throw new NotFoundException();if(!['Новый','Квалифицирован'].includes(l.status))throw new ConflictException('Лид закрыт');const updated=await tx.lead.update({where:{id:lid},data:{...input,updated:now()}});await audit(tx,r,'lead.status',lid);return updated})}
 @Post('leads/:id/convert') async convert(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){write(r);const lid=val(()=>id(raw)),data=val(()=>dealInput(body));if(terminal(data.stage))throw new BadRequestException('Новая сделка должна быть открытой');return this.transaction(r,async tx=>{const l=await tx.lead.findFirst({where:{id:lid,...ownedObjectScope(r.actor)}});if(!l)throw new NotFoundException();const previous=await tx.deal.findUnique({where:{lead_id:lid}});if(previous)return deal(tx,r,previous.id);if(!['Новый','Квалифицирован'].includes(l.status))throw new ConflictException('Лид закрыт');await client(tx,r,l.client_id);const d=await tx.deal.create({data:{...data,client_id:l.client_id,owner_id:l.owner_id,lead_id:lid,created:now(),updated:now()}});await tx.lead.update({where:{id:lid},data:{status:'Конвертирован',updated:now()}});await nextTask(tx,r,d);await audit(tx,r,'lead.convert',lid);return d})}
 @Post('deals') async createDeal(@Req() r:Request,@Body() body:unknown){write(r);const {cid,data}=val(()=>{const x=obj(body,['client_id','deal']);return{cid:id(x.client_id),data:dealInput(x.deal)}});if(terminal(data.stage))throw new BadRequestException('Новая сделка должна быть открытой');return this.transaction(r,async tx=>{await client(tx,r,cid);const d=await tx.deal.create({data:{...data,client_id:cid,owner_id:r.actor.id,created:now(),updated:now()}});await nextTask(tx,r,d);await audit(tx,r,'deal.create',d.id);return d})}
 @Patch('deals/:id') async editDeal(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){write(r);const did=val(()=>id(raw)),data=val(()=>dealInput(body));return this.transaction(r,async tx=>{const old=await deal(tx,r,did);open(old.stage);const d=await tx.deal.update({where:{id:did},data:{...data,updated:now()}});await nextTask(tx,r,d);await audit(tx,r,'deal.update',did);return d})}
 @Post('deals/:id/quotes') async createQuote(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){write(r);const did=val(()=>id(raw)),input=val(()=>quoteInput(body,today()));return this.transaction(r,async tx=>{const d=await deal(tx,r,did);open(d.stage);const c=await client(tx,r,d.client_id);const items: {product_id:bigint;sku:string;name:string;quantity:bigint;unit_price:bigint;discount_bp:bigint;line_total:bigint}[]=[];for(const i of input.items){const p=await tx.product.findUnique({where:{id:i.product_id}});if(!p||p.active!==1n)throw new BadRequestException('Товар недоступен');const unit_price=input.tier==='dealer'?p.dealer:p.retail;items.push({...i,sku:p.sku,name:p.name,unit_price,line_total:val(()=>discountLine(unit_price,i.quantity,i.discount_bp))})}const total=val(()=>totalPrice(items.map(i=>i.line_total),0n));const version=(await tx.quote.aggregate({where:{deal_id:did},_max:{version:true}}))._max.version??0n;const q=await tx.quote.create({data:{deal_id:did,version:version+1n,client_snapshot:c.name,title:input.title,tier:input.tier,total,valid_until:input.valid_until,terms:input.terms,status:quoteStatus(items.map(i=>i.discount_bp)),owner_id:r.actor.id,created:now(),updated:now()}});await tx.quoteItem.createMany({data:items.map(i=>({...i,quote_id:q.id}))});await audit(tx,r,'quote.create',q.id);return q})}
 @Post('quotes/:id/decision') async decision(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){if(r.actor.role!=='admin')throw new ForbiddenException();const qid=val(()=>id(raw)),status=val(()=>choice(obj(body,['status']).status,['Готово','Отклонено']));return this.transaction(r,async tx=>{const q=await tx.quote.findUnique({where:{id:qid}});if(!q)throw new NotFoundException();if(q.owner_id===r.actor.id)throw new ForbiddenException('Нельзя согласовать собственное коммерческое предложение');open((await deal(tx,r,q.deal_id)).stage);if(q.status!=='На согласовании'||q.valid_until<today())throw new ConflictException('КП не ожидает решения или истекло');const updated=await tx.quote.update({where:{id:qid},data:{status,updated:now()}});await audit(tx,r,'quote.decision',qid);return updated})}
 @Post('quotes/:id/order') async order(@Req() r:Request,@Param('id') raw:string){write(r);const qid=val(()=>id(raw));return this.transaction(r,async tx=>{const q=await tx.quote.findUnique({where:{id:qid}});if(!q)throw new NotFoundException();const d=await deal(tx,r,q.deal_id);if(q.order_id)return{order_id:q.order_id,reused:true};open(d.stage);if(q.status!=='Готово'||q.valid_until<today())throw new ConflictException('КП не согласовано или истекло');await client(tx,r,d.client_id);const items=await tx.quoteItem.findMany({where:{quote_id:qid}});if(!items.length||val(()=>totalPrice(items.map(i=>i.line_total),0n))!==q.total)throw new ConflictException('Состав КП не совпадает с итогом');for(const i of items){const p=await tx.product.findUnique({where:{id:i.product_id}});if(!p||p.active!==1n)throw new ConflictException('Товар отключён')}const order=await tx.order.create({data:{client_id:d.client_id,owner_id:d.owner_id,source:'manual-pilot',external_id:'quote-'+qid,status:'Новый',payment:'Не оплачен',shipping:'Не отправлен',delivery_fee:0n,total:q.total,created:now()}});await tx.orderItem.createMany({data:items.map(({id:_id,quote_id:_qid,...i})=>({...i,order_id:order.id}))});await tx.quote.update({where:{id:qid},data:{order_id:order.id,status:'Заказ создан',updated:now()}});await audit(tx,r,'quote.order',qid);return{order_id:order.id,reused:false}})}
 @Post('deals/:id/drafts') async draft(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){write(r);const did=val(()=>id(raw)),data=val(()=>{const x=obj(body,['channel','subject','body']);return{channel:choice(x.channel,['email','messenger']),subject:txt(x.subject),body:txt(x.body,10000)}});return this.transaction(r,async tx=>{const d=await deal(tx,r,did);open(d.stage);const result=await tx.salesDraft.create({data:{...data,deal_id:did,owner_id:r.actor.id,created:now(),updated:now()}});await audit(tx,r,'draft.create',result.id);return result})}
}
