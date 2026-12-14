import 'reflect-metadata';
import {ClientProfileController} from './client-profile';
import {OutboxLifecycle} from './outbox-lifecycle';
import {installShutdown,syntheticGraceMs} from './shutdown';
import {CoreDiagnosticsController} from './core-diagnostics';
import {ModuleFlagsController} from './module-flags';
import {requestEvidence} from './request-evidence';
import {ApiDocumentationController} from './openapi';
import {HealthService,PilotHealthController,PlatformHealthController} from './health';
import {existsSync} from "node:fs";
import {resolve} from "node:path";
import {AutomationController} from "./automation";
import {DashboardController} from './dashboard';
import {AiController} from './ai-controller';
import {LogisticsController} from './logistics-controller';
import {MessengerController} from './messenger-controller';
import {MailController} from './mail-controller';
import {IntegrationController} from './integration';
import {CustomerAdminController,CustomerAuthController,CustomerController,CustomerGuard} from './customer';
import {CommunicationController} from './communication';
import {AnalyticsController} from './analytics';
import {ServiceController} from './service';
import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,Injectable,Module,NotFoundException,Param,Patch,Post,Query,Req,UseGuards} from '@nestjs/common';
import {NestExpressApplication} from '@nestjs/platform-express';
import {DispatchController,PartnerGuard,PartnerAuthController,PartnerController} from './partner';
import {NestFactory} from '@nestjs/core';
import {Prisma} from '@prisma/client';
import {pageNumber,decimal,Summary} from '../../../packages/contracts';
import {allowed,clientInput,productInput,taskInput,orderInput,orderHash,priceLine,totalPrice,id,transport,choice,obj,orderStatus,ownedObjectScope,taskReadScope,taskClientUnchanged,calendarMonth} from '../../../packages/core';
import {Database,requireDemo} from './db';
import {AuthController,AuthGuard,SecurityController,Request} from './auth';
import {verifyWriteActor} from './domain-authority';
import {canReadOrderDelivery, orderListFields, orderLineFields} from './order-access';
import {OrderExportController} from './order-export';
import {SalesController} from './sales';
function validate<T>(fn:()=>T):T{try{return fn()}catch(e){throw new BadRequestException(e instanceof Error?e.message:'Некорректные данные')}}
function permit(r:Request,operation:'write'|'catalog'){if(!allowed(r.actor.role,operation))throw new ForbiddenException('Недостаточно прав')}
function dbConflict(e:unknown):never{if(e instanceof Prisma.PrismaClientKnownRequestError&&['P2002','P2034','P2003'].includes(e.code))throw new ConflictException('Конфликт данных. Обновите список и повторите запрос.');throw e}
const timestamp=()=>new Date().toISOString();
@Controller('api/pilot') @UseGuards(AuthGuard)
class Pilot {
 constructor(private readonly db:Database){}
 private page(raw:unknown){return validate(()=>({skip:(pageNumber(raw,1,100000)-1)*50,take:50}))}
 @Get('summary') async summary(@Req() r:Request):Promise<Summary>{const [clients,products,orders]=await this.db.$transaction([this.db.client.count({where:{merged_into:null,...ownedObjectScope(r.actor)}}),this.db.product.count(),this.db.order.aggregate({where:ownedObjectScope(r.actor),_count:true,_sum:{total:true}})]);return {mode:'demo',clients:String(clients),products:String(products),orders:String(orders._count),orderTotal:decimal(orders._sum.total??0n)}}
 @Get('clients') async clients(@Req() r:Request,@Query('page') p?:string,@Query('q') raw?:string){
  const q=validate(()=>{
   if(raw===undefined)return '';
   if(typeof raw!=='string'||raw.length>100)throw Error('Некорректный поиск');
   return raw.trim();
  });
  const digits=q.replace(/[^0-9]/g,'');
  // The SQLite register treats Russian trunk prefix 8 as country code 7.
  const alternate=/^[78][0-9]{10}$/.test(digits)?(digits[0]==='7'?'8':'7')+digits.slice(1):digits;
  const id=/^[1-9][0-9]{0,17}$/.test(q)?BigInt(q):null;
  const {skip,take}=this.page(p);
  const scope=ownedObjectScope(r.actor);
  if(r.actor.role!=='viewer'&&/^[+0-9 ()-]+$/.test(q)&&digits.length>=7&&digits.length<=15){
   return transport(await this.db.$queryRaw`
    SELECT c.* FROM clients c
    WHERE c.merged_into IS NULL AND (${r.actor.role==='admin'} OR c.owner_id=${scope.owner_id ?? null})
      AND (c.id=${id} OR strpos(lower(c.name),lower(${q}))>0
       OR strpos(lower(c.city),lower(${q}))>0 OR strpos(lower(c.kind),lower(${q}))>0
       OR EXISTS (SELECT 1 FROM legacy_client_details d WHERE d.id=c.id AND
         (d.inn=${digits} OR regexp_replace(d.phone,'[^0-9]','','g') IN (${digits},${alternate})))
       OR EXISTS (SELECT 1 FROM pilot_client_contacts cc WHERE cc.client_id=c.id AND cc.archived=0 AND
         regexp_replace(cc.phone,'[^0-9]','','g') IN (${digits},${alternate}))
       OR EXISTS (SELECT 1 FROM pilot_client_requisites pr WHERE pr.client_id=c.id AND pr.inn=${digits}))
    ORDER BY c.id OFFSET ${skip} LIMIT ${take}`);
  }
  const filters:Prisma.ClientWhereInput[]=q?[
   {name:{contains:q,mode:'insensitive'}},{city:{contains:q,mode:'insensitive'}},{kind:{contains:q,mode:'insensitive'}},
  ]:[];
  if(id!==null)filters.push({id});
  return transport(await this.db.client.findMany({
   where:{merged_into:null,...scope,...(filters.length?{OR:filters}:{})},orderBy:{id:'asc'},skip,take,
  }));
 }
 @Get('products') async products(@Query('page') p?:string,@Query('q') raw?:string,@Query('active') active?:string){const q=validate(()=>{if(raw===undefined)return '';if(typeof raw!=='string'||raw.length>100)throw Error('Некорректный поиск');return raw.trim()});if(active!==undefined&&active!=='1')throw new BadRequestException('Некорректный фильтр активности');const where:Prisma.ProductWhereInput={...(active==='1'?{active:1n}:{}),...(q?{OR:[{name:{contains:q,mode:'insensitive' as const}},{sku:{contains:q,mode:'insensitive' as const}},{category:{contains:q,mode:'insensitive' as const}}]}:{})};return transport(await this.db.product.findMany({where,orderBy:{id:'asc'},...this.page(p)}))}
 @Get('orders') async orders(@Req() r:Request,@Query('page') p?:string,@Query('q') raw?:string){
  const q=validate(()=>{
   if(raw===undefined)return '';
   if(typeof raw!=='string'||raw.length>100)throw Error('Некорректный поиск');
   return raw.trim();
  });
  const {skip,take}=this.page(p);
  const scope=ownedObjectScope(r.actor);
  const number=/^[1-9][0-9]{0,17}$/.test(q)?BigInt(q):null;
  return transport(await this.db.$queryRaw`
   SELECT o.id, c.id AS client_id, o.source, o.owner_id, o.status, o.payment, o.total, o.created
   FROM orders o
   LEFT JOIN clients c ON c.id=o.client_id AND c.merged_into IS NULL
    AND (${scope.owner_id===undefined} OR c.owner_id=${scope.owner_id??null})
   WHERE (${scope.owner_id===undefined} OR o.owner_id=${scope.owner_id??null})
     AND (${q===''} OR o.id=${number}
      OR strpos(lower(o.status),lower(${q}))>0
      OR strpos(lower(o.payment),lower(${q}))>0
      OR strpos(lower(o.source),lower(${q}))>0
      OR (${canReadOrderDelivery(r.actor)} AND lower(o.external_id)=lower(${q})))
   ORDER BY o.id DESC OFFSET ${skip} LIMIT ${take}`);
 }
 @Get('tasks') async tasks(@Req() r:Request,@Query('page') p?:string){return transport(await this.db.task.findMany({where:taskReadScope(r.actor),orderBy:{id:'desc'},...this.page(p)}))}
 @Get('tasks/calendar') async calendar(@Req() r:Request,@Query('month') raw?:string,@Query('page') p?:string){const due=validate(()=>calendarMonth(raw));const where={...taskReadScope(r.actor),due};const page=validate(()=>pageNumber(p,1,100000)),size=200;const [count,rows]=await this.db.$transaction([this.db.task.count({where}),this.db.task.findMany({where,orderBy:[{due:'asc'},{id:'asc'}],skip:(page-1)*size,take:size})]);return transport({month:raw,count,page,pageSize:size,rows})}
 @Get('clients/:id/360') async client360(@Req() r:Request,@Param('id') raw:string){
  const cid=validate(()=>id(raw));
  const scope=ownedObjectScope(r.actor);
  return transport(await this.db.$transaction(async tx=>{
   const client=await tx.client.findFirst({where:{id:cid,merged_into:null,...scope}});
   if(!client)throw new NotFoundException();
   const owned={client_id:cid,...scope};
   const latest={orderBy:{id:'desc'} as const,take:50};
   const [orders,tasks,leads,deals]=await Promise.all([
    tx.order.findMany({where:owned,...latest,select:{id:true,status:true,total:true,created:true}}),
    tx.task.findMany({where:owned,...latest}),
    tx.lead.findMany({where:owned,...latest}),
    tx.deal.findMany({where:owned,...latest}),
   ]);
   const staff=r.actor.role!=='viewer';
   const service=staff?{
    objects:await tx.serviceObject.findMany({where:{client_id:cid},...latest}),
    devices:await tx.serviceDevice.findMany({where:{client_id:cid},...latest}),
    tickets:await tx.serviceTicket.findMany({where:owned,...latest}),
   }:{};
   const calls=staff?await tx.call.findMany({where:owned,...latest,
    select:{id:true,occurred:true,direction:true,outcome:true,status:true}}):[];
   const mail=staff?await tx.mailMessage.findMany({where:owned,...latest,
    select:{id:true,subject:true,received_at:true,task_id:true}}):[];
   const messenger=staff?await tx.messengerMessage.findMany({where:owned,...latest,
    select:{id:true,channel:true,received_at:true,task_id:true}}):[];
   const commercial=staff?{
    quotes:await tx.quote.findMany({where:{deal_id:{in:deals.map(d=>d.id)}},...latest,
     select:{id:true,deal_id:true,title:true,version:true,total:true,status:true,valid_until:true,order_id:true}}),
    dealerProfile:await tx.dealer.findUnique({where:{client_id:cid},
     select:{id:true,work:true,discount:true,on_site:true,status:true,notes:true}}),
   }:{};
   const finance=r.actor.role==='admin'?{
    finance:await tx.unfFinanceSnapshot.findMany({where:{order_id:{in:orders.map(o=>o.id)}},
     select:{order_id:true,revision:true,invoiced:true,paid:true,realized:true},orderBy:{order_id:'desc'}}),
   }:{};
   return {client,orders,tasks,leads,deals,...service,...commercial,...finance,calls,mail,messenger,limit:50};
  },{isolationLevel:Prisma.TransactionIsolationLevel.RepeatableRead}));
 }
 @Get('orders/:id') async order(@Req() r:Request,@Param('id') raw:string){
  const oid=validate(()=>id(raw));
  const scope=ownedObjectScope(r.actor);
  return transport(await this.db.$transaction(async tx=>{
   const order=await tx.order.findFirst({
    where:{id:oid,...scope},
    select:{...orderListFields,shipping:true,delivery_fee:true,address:true,delivery_method:true,notes:true,updated:true},
   });
   if(!order)throw new NotFoundException();
   const {owner_id,client_id,address,delivery_method,notes,updated,...summary}=order;
   const client=await tx.client.findFirst({where:{id:client_id,merged_into:null,...scope},select:{id:true}});
   const mayViewDelivery=canReadOrderDelivery(r.actor);
   const delivery=mayViewDelivery?Object.fromEntries(Object.entries({address,delivery_method,notes,updated}).filter(([,value])=>value)):{};
   const history=mayViewDelivery?await tx.orderHistory.findMany({where:{order_id:oid},orderBy:{id:'desc'},take:50,
    select:{id:true,actor_id:true,action:true,detail:true,created:true}}):undefined;
   const items=await tx.orderItem.findMany({where:{order_id:oid},orderBy:{id:'asc'},select:orderLineFields});
   return {order:{...summary,client_id:client?.id??null,...delivery},items,...(history?.length?{history}:{})};
  },{isolationLevel:Prisma.TransactionIsolationLevel.RepeatableRead}));
 }
 @Post('clients') async createClient(@Req() r:Request,@Body() raw:unknown){permit(r,'write');const data=validate(()=>clientInput(raw));return transport(await this.db.$transaction(async tx=>{await verifyWriteActor(tx,r);const c=await tx.client.create({data:{...data,owner_id:r.actor.id}});await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'client.create',entity_id:c.id}});return c}))}
 @Patch('clients/:id') async editClient(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){permit(r,'write');const cid=validate(()=>id(raw)),data=validate(()=>clientInput(body));try{return transport(await this.db.$transaction(async tx=>{await verifyWriteActor(tx,r);const scope=ownedObjectScope(r.actor);const previous=await tx.client.findFirst({where:{id:cid,merged_into:null,...scope}});if(!previous)throw new NotFoundException();if(previous.kind!==data.kind&&await tx.clientRequisite.findUnique({where:{client_id:cid}}))throw new ConflictException('Изменение типа клиента с реквизитами требует отдельной процедуры');const result=await tx.client.updateMany({where:{id:cid,merged_into:null,...scope},data});if(!result.count)throw new NotFoundException();await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'client.update',entity_id:cid}});return tx.client.findUnique({where:{id:cid}})},{isolationLevel:Prisma.TransactionIsolationLevel.Serializable}))}catch(e){dbConflict(e)}}
 @Post('products') async createProduct(@Req() r:Request,@Body() body:unknown){permit(r,'catalog');const data=validate(()=>productInput(body));try{return transport(await this.db.$transaction(async tx=>{await verifyWriteActor(tx,r);const p=await tx.product.create({data});await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'product.create',entity_id:p.id}});return p}))}catch(e){dbConflict(e)}}
 @Patch('products/:id') async editProduct(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){permit(r,'catalog');const pid=validate(()=>id(raw)),data=validate(()=>productInput(body));try{return transport(await this.db.$transaction(async tx=>{await verifyWriteActor(tx,r);if(!(await tx.product.updateMany({where:{id:pid},data})).count)throw new NotFoundException();await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'product.update',entity_id:pid}});return tx.product.findUnique({where:{id:pid}})}))}catch(e){dbConflict(e)}}
 @Post('tasks') async createTask(@Req() r:Request,@Body() body:unknown){permit(r,'write');const data=validate(()=>taskInput(body));return transport(await this.db.$transaction(async tx=>{await verifyWriteActor(tx,r);if(data.client_id!==null&&!await tx.client.findFirst({where:{id:data.client_id,merged_into:null,...ownedObjectScope(r.actor)}}))throw new BadRequestException('Клиент не найден');const t=await tx.task.create({data:{...data,owner_id:r.actor.id,created:timestamp(),updated:timestamp()}});await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'task.create',entity_id:t.id}});return t}))}
 @Patch('tasks/:id') async editTask(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){permit(r,'write');const tid=validate(()=>id(raw)),data=validate(()=>taskInput(body));return transport(await this.db.$transaction(async tx=>{await verifyWriteActor(tx,r);if(data.client_id!==null&&!await tx.client.findFirst({where:{id:data.client_id,merged_into:null}}))throw new BadRequestException('Клиент не найден');const where={id:tid,...taskReadScope(r.actor)};const old=await tx.task.findFirst({where});if(!old)throw new NotFoundException();if(!taskClientUnchanged(old.client_id,data.client_id))throw new ConflictException('Нельзя изменить клиента существующей задачи');if(!(await tx.task.updateMany({where:{...where,client_id:old.client_id},data:{...data,updated:timestamp()}})).count)throw new ConflictException('Задача изменилась');await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'task.update',entity_id:tid}});return tx.task.findUnique({where:{id:tid}})}))}
 @Post('orders') async createOrder(@Req() r:Request,@Body() body:unknown){
  permit(r,'write');
  const input=validate(()=>orderInput(body));
  const hash=orderHash(input);
  const key=`${r.actor.id}-${input.request_id}`;
  try{
   return transport(await this.db.$transaction(async tx=>{
    await verifyWriteActor(tx,r);
    // Serialize replays of this key. ReadCommitted lets the waiter see the winner's commit.
    await tx.$queryRaw`SELECT pg_advisory_xact_lock(hashtextextended(${`manual-order:${key}`}, 0))::text`;
    if(!await tx.client.findFirst({where:{id:input.client_id,merged_into:null,...ownedObjectScope(r.actor)}}))throw new BadRequestException('Клиент не найден');
    const old=await tx.order.findUnique({where:{source_external_id:{source:'manual-pilot',external_id:key}}});
    if(old){
     if(old.request_hash!==hash)throw new ConflictException('Ключ запроса уже использован для другого заказа');
     return {id:old.id,total:old.total,reused:true};
    }
    const products=await tx.product.findMany({where:{id:{in:input.items.map(i=>i.product_id)},active:1n}});
    const byId=new Map(products.map(product=>[product.id,product]));
    const items=input.items.map(item=>{
     const product=byId.get(item.product_id);
     if(!product)throw new BadRequestException('Товар недоступен');
     return {product_id:product.id,sku:product.sku,name:product.name,quantity:item.quantity,unit_price:product.retail,
      discount_bp:0n,line_total:validate(()=>priceLine(product.retail,item.quantity))};
    });
    const total=validate(()=>totalPrice(items.map(i=>i.line_total),input.delivery_fee));
    const order=await tx.order.create({data:{client_id:input.client_id,owner_id:r.actor.id,source:'manual-pilot',external_id:key,
     request_hash:hash,status:'Новый',payment:'Не оплачен',shipping:'Не отправлен',delivery_fee:input.delivery_fee,total,created:timestamp()}});
    await tx.orderItem.createMany({data:items.map(item=>({...item,order_id:order.id}))});
    await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'order.create',entity_id:order.id}});
    return {id:order.id,total,reused:false};
   },{isolationLevel:Prisma.TransactionIsolationLevel.ReadCommitted}));
  }catch(e){dbConflict(e)}
 }
 @Patch('orders/:id') async editOrder(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){permit(r,'write');const oid=validate(()=>id(raw)),status=validate(()=>choice(obj(body,['status']).status,orderStatus));return transport(await this.db.$transaction(async tx=>{await verifyWriteActor(tx,r);const old=await tx.order.findUnique({where:{id:oid}});if(!old)throw new NotFoundException();if(old.source!=='manual-pilot'||(old.owner_id!==r.actor.id&&r.actor.role!=='admin'))throw new ForbiddenException('Импортированные и чужие заказы недоступны для изменений');if(old.status==='Отменён'&&status!=='Отменён')throw new ConflictException('Заказ отменён');const changed=await tx.order.updateMany({where:{id:oid,status:old.status,source:'manual-pilot',...ownedObjectScope(r.actor)},data:{status}});if(!changed.count)throw new ConflictException('Статус изменился');await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'order.status',entity_id:oid}});return{id:oid,status}}))}
}
@Module({controllers:[OrderExportController,ApiDocumentationController,CoreDiagnosticsController,ModuleFlagsController,PilotHealthController,PlatformHealthController,ClientProfileController,AutomationController,DashboardController,AiController,LogisticsController,MessengerController,MailController,IntegrationController,SecurityController,CustomerAdminController,CustomerAuthController,CustomerController,CommunicationController,AnalyticsController,ServiceController,Pilot,AuthController,SalesController,DispatchController,PartnerAuthController,PartnerController],providers:[Database,OutboxLifecycle,HealthService,AuthGuard,PartnerGuard,CustomerGuard]}) class AppModule{}
async function main(){requireDemo();
const graceMs = syntheticGraceMs();
const port = process.env.SAURES_PILOT_PORT === '8791' && process.env.SAURES_SYNTHETIC_OUTBOX === '1' ? 8791 : 8790;
const hosts = [`127.0.0.1:${port}`,`localhost:${port}`,'127.0.0.1:5173','localhost:5173'];
const app=await NestFactory.create<NestExpressApplication>(AppModule,{bodyParser:false,logger:['error','warn']});app.use(requestEvidence);app.use((req:{headers:Record<string,unknown>},res:{setHeader:(name:string,value:string)=>void;statusCode:number;end:(body:string)=>void},next:()=>void)=>{res.setHeader('Cache-Control','no-store');res.setHeader('X-Content-Type-Options','nosniff');const host=req.headers.host,origin=req.headers.origin;if(typeof host!=='string'||!hosts.includes(host)||(origin!==undefined&&!hosts.some(allowed => origin === 'http://' + allowed))){res.statusCode=403;res.end('Forbidden');return}next()});
const outbox = app.get(OutboxLifecycle);
app.use((req: { method: string }, res: { statusCode: number; setHeader: (name: string, value: string) => void; end: (body: string) => void }, next: () => void) => {
  if (outbox.draining && !['GET', 'HEAD', 'OPTIONS'].includes(req.method)) {
    res.statusCode = 503;
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify({ message: 'Service is shutting down' }));
    return;
  }
  next();
});
app.useBodyParser('json',{limit:'3mb'});if(process.env.SAURES_PILOT_WEB==='1'){const web=resolve(__dirname,'../../../../web');if(!existsSync(resolve(web,'index.html')))throw Error('Build the web pilot before enabling static serving');app.use((_req:unknown,res:{setHeader:(name:string,value:string)=>void},next:()=>void)=>{res.setHeader('X-Frame-Options','DENY');res.setHeader('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'");next()});app.useStaticAssets(web,{index:'index.html',dotfiles:'deny',fallthrough:true})}installShutdown(app,outbox,graceMs);if(port===8791)await app.listen(8791,'127.0.0.1');else await app.listen(8790,'127.0.0.1')}
main().catch(()=>{console.error('Pilot startup failed. Check local PostgreSQL, schema and demo mode.');process.exit(1)});
