import {BadRequestException,Body,CanActivate,ConflictException,Controller,ExecutionContext,ForbiddenException,Get,HttpCode,HttpException,Injectable,NotFoundException,Param,Post,Query,Req,UnauthorizedException,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Database} from './db';
import {AuthGuard,Request} from './auth';
import {verifyWriteActor} from './domain-authority';
import {bearer,customerScope,id,loginName,newToken,obj,passwordHash,tokenHash,transport,verifyPassword} from '../../../packages/core';
import {pageNumber} from '../../../packages/contracts';
function val<T>(fn:()=>T):T{try{return fn()}catch{throw new BadRequestException('Некорректные данные')}}
function admin(r:Request){if(r.actor.role!=='admin')throw new ForbiddenException()}
function page(raw:unknown){return val(()=>({skip:(pageNumber(raw,1,100000)-1)*50,take:50}))}
const selectAccount={id:true,client_id:true,login:true,active:true} as const;
@Controller('api/pilot/admin/customers') @UseGuards(AuthGuard)
export class CustomerAdminController {
 constructor(private db:Database){}
 @Get() async list(@Req() r:Request,@Query('page') p?:string){admin(r);return transport(await this.db.customerAccount.findMany({select:selectAccount,orderBy:{id:'asc'},...page(p)}))}
 @Post() async create(@Req() r:Request,@Body() body:unknown){admin(r);const d=val(()=>{const x=obj(body,['client_id','login','password']);return{client_id:id(x.client_id),login:loginName(x.login),digest:passwordHash(x.password as string)}});try{return transport(await this.db.$transaction(async t=>{await verifyWriteActor(t,r);if(!await t.client.findFirst({where:{id:d.client_id,merged_into:null}}))throw new NotFoundException('Клиент не найден');const a=await t.customerAccount.create({data:d,select:selectAccount});await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'customer.create',entity_id:a.id}});return a}))}catch(e){if(e instanceof Prisma.PrismaClientKnownRequestError&&e.code==='P2002')throw new ConflictException('Логин занят');throw e}}
 @Get('migrated') async migrated(@Req() r:Request,@Query('page') rawPage?:string){
  admin(r);
  const {skip,take}=page(rawPage);
  return transport(await this.db.$queryRaw`
   SELECT a.id,a.client_id,c.name
   FROM client_accounts a JOIN clients c ON c.id=a.client_id
   WHERE a.active=1 AND c.merged_into IS NULL
     AND NOT EXISTS (SELECT 1 FROM pilot_customer_accounts p WHERE p.legacy_account_id=a.id)
   ORDER BY a.id OFFSET ${skip} LIMIT ${take}`);
 }
 @Post('migrated/:id') async restoreMigrated(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  admin(r);
  const legacy_account_id=val(()=>id(raw));
  const credential=val(()=>{
   const input=obj(body,['login','password']);
   return {login:loginName(input.login),digest:passwordHash(input.password as string)};
  });
  try{
   return transport(await this.db.$transaction(async t=>{
    await verifyWriteActor(t,r);
    const legacy=await t.legacyClientAccount.findFirst({where:{id:legacy_account_id,active:1n}});
    if(!legacy||!await t.client.findFirst({where:{id:legacy.client_id,merged_into:null}})){
     throw new NotFoundException('Активная перенесённая запись не найдена');
    }
    const account=await t.customerAccount.create({
     data:{...credential,legacy_account_id,client_id:legacy.client_id},select:selectAccount,
    });
    await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'customer.restore-migrated',entity_id:account.id}});
    return account;
   },{isolationLevel:Prisma.TransactionIsolationLevel.Serializable}));
  }catch(error){
   if(error instanceof Prisma.PrismaClientKnownRequestError&&['P2002','P2034'].includes(error.code)){
    throw new ConflictException('Логин занят или доступ уже выдан. Обновите список.');
   }
   throw error;
  }
 }
 @Post(':id/disable') @HttpCode(200) async disable(@Req() r:Request,@Param('id') raw:string){admin(r);const aid=val(()=>id(raw));return this.db.$transaction(async t=>{await verifyWriteActor(t,r);if(!(await t.customerAccount.updateMany({where:{id:aid},data:{active:0n}})).count)throw new NotFoundException();await t.customerSession.deleteMany({where:{account_id:aid}});await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'customer.disable',entity_id:aid}});return{ok:true}})}
}
type CustomerRequest={headers:Record<string,unknown>;actor:{id:bigint;client_id:bigint;active:bigint};digest:string};
@Injectable()
export class CustomerGuard implements CanActivate {
 constructor(private db:Database){}
 async canActivate(ctx:ExecutionContext){const r=ctx.switchToHttp().getRequest<CustomerRequest>();let digest:string;try{digest=bearer(r.headers.authorization)}catch{throw new UnauthorizedException()};const s=await this.db.customerSession.findUnique({where:{digest}});if(!s||s.expires_at<=new Date())throw new UnauthorizedException();const a=await this.db.customerAccount.findUnique({where:{id:s.account_id},select:{id:true,client_id:true,active:true}});if(!a)throw new UnauthorizedException();const c=await this.db.client.findUnique({where:{id:a.client_id},select:{merged_into:true}});if(!c)throw new UnauthorizedException();try{customerScope(a,c.merged_into)}catch{throw new UnauthorizedException()};r.actor=a;r.digest=digest;return true}
}
const dummy=passwordHash(newToken());let windowStart=0,attempts=0;
@Controller('api/pilot/customer/auth')
export class CustomerAuthController {
 constructor(private db:Database){}
 @Post('login') @HttpCode(200) async login(@Body() body:unknown){const time=Date.now();if(time-windowStart>=60000){windowStart=time;attempts=0}if(++attempts>30)throw new HttpException('Слишком много попыток',429);const d=val(()=>{const x=obj(body,['login','password']);return{login:loginName(x.login),password:x.password}});const a=await this.db.customerAccount.findUnique({where:{login:d.login}});const ok=verifyPassword(d.password,a?.digest??dummy);if(!ok||!a||a.active!==1n)throw new UnauthorizedException('Неверные данные');const c=await this.db.client.findFirst({where:{id:a.client_id,merged_into:null},select:{name:true}});if(!c)throw new UnauthorizedException('Неверные данные');const token=newToken();await this.db.$transaction(async t=>{await t.customerSession.deleteMany({where:{expires_at:{lte:new Date()}}});await t.customerSession.create({data:{digest:tokenHash(token),account_id:a.id,expires_at:new Date(time+8*3600000)}})});return{token,name:c.name}}
 @Post('logout') @HttpCode(200) @UseGuards(CustomerGuard) async logout(@Req() r:CustomerRequest){await this.db.customerSession.deleteMany({where:{digest:r.digest}});return{ok:true}}
}
@Controller('api/pilot/customer') @UseGuards(CustomerGuard)
export class CustomerController {
 constructor(private db:Database){}
 // No client ID accepted from the request; all lists and detail queries use authenticated identity.
 @Get('orders') async orders(@Req() r:CustomerRequest,@Query('page') p?:string){return transport(await this.db.order.findMany({where:{client_id:r.actor.client_id},select:{id:true,status:true,payment:true,shipping:true,total:true,created:true},orderBy:{id:'desc'},...page(p)}))}
 @Get('orders/:id') async order(@Req() r:CustomerRequest,@Param('id') raw:string){const o=await this.db.order.findFirst({where:{id:val(()=>id(raw)),client_id:r.actor.client_id},select:{id:true,status:true,payment:true,shipping:true,total:true,created:true}});if(!o)throw new NotFoundException();return transport(o)}
 @Get('installations') async installations(@Req() r:CustomerRequest,@Query('page') p?:string){return transport(await this.db.partnerRequest.findMany({where:{client_id:r.actor.client_id},select:{id:true,title:true,status:true,created:true},orderBy:{id:'desc'},...page(p)}))}
 @Get('tickets') async tickets(@Req() r:CustomerRequest,@Query('page') p?:string){return transport(await this.db.serviceTicket.findMany({where:{client_id:r.actor.client_id},select:{id:true,title:true,status:true,created:true},orderBy:{id:'desc'},...page(p)}))}
 @Get('devices') async devices(@Req() r:CustomerRequest,@Query('page') p?:string){return transport(await this.db.serviceDevice.findMany({where:{client_id:r.actor.client_id},select:{id:true,serial:true,model:true,installed:true},orderBy:{id:'desc'},...page(p)}))}
}
