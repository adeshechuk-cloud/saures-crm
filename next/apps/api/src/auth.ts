import {BadRequestException,Body,CanActivate,Controller,ExecutionContext,ForbiddenException,Get,NotFoundException,Param,HttpCode,Injectable,Post,Req,UnauthorizedException,UseGuards,HttpException} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Database} from './db';
import {Actor,Role,allowed,bearer,loginName,newToken,tokenHash,passwordHash,verifyPassword,obj,id,sessionScope,sessionHandle} from '../../../packages/core';
export type Request = {headers: Record<string, unknown>; actor: Actor; digest: string};

async function activeActor(store: Prisma.TransactionClient, digest: string): Promise<Actor> {
  const session = await store.pilotSession.findUnique({where: {digest}});
  if (!session || session.expires_at <= new Date()) throw new UnauthorizedException('Сессия истекла');

  const user = await store.user.findUnique({where: {id: session.user_id}});
  if (!user || user.active !== 1n || !allowed(user.role, 'read')) {
    throw new UnauthorizedException('Доступ закрыт');
  }
  return {id: user.id, name: user.name, role: user.role as Role};
}

async function lockAndAuthorize(tx: Prisma.TransactionClient, request: Request, target: bigint) {
  // Login and all pilot credential/session mutations use this credential-row lock.
  // Order actor and target by id so two administrators cannot deadlock one another.
  await tx.$queryRaw`
    SELECT user_id FROM pilot_credentials
    WHERE user_id IN (${Prisma.join([...new Set([request.actor.id, target])])})
    ORDER BY user_id FOR UPDATE`;
  const actor = await activeActor(tx, request.digest);
  if (actor.id !== request.actor.id) throw new UnauthorizedException('Доступ закрыт');
  if (!sessionScope(actor, target)) throw new ForbiddenException();
  return actor;
}

@Injectable()
export class AuthGuard implements CanActivate {
  constructor(private db: Database) {}

  async canActivate(ctx: ExecutionContext) {
    const req = ctx.switchToHttp().getRequest<Request>();
    let digest: string;
    try {
      digest = bearer(req.headers.authorization);
    } catch {
      throw new UnauthorizedException('Требуется вход');
    }
    req.actor = await activeActor(this.db, digest);
    req.digest = digest;
    return true;
  }
}
const dummy=passwordHash(newToken());
// Simple global local-instance limit; not a production distributed rate limiter.
let windowStart=0,attempts=0;
@Controller('api/pilot/auth')
export class AuthController {
 constructor(private db:Database){}
 @Post('login') @HttpCode(200) async login(@Body() raw:unknown){
  const now=Date.now();
  if(now-windowStart>=60000){windowStart=now;attempts=0}
  if(++attempts>30)throw new HttpException('Слишком много попыток',429);
  let data:Record<string,unknown>,login:string;
  try{data=obj(raw,['login','password']);login=loginName(data.login)}
  catch{throw new BadRequestException('Некорректные данные')}
  const credential=await this.db.pilotCredential.findUnique({where:{login}});
  if(!verifyPassword(data.password,credential?.digest??dummy)||!credential)throw new UnauthorizedException('Неверные данные');
  const token=newToken();
  return this.db.$transaction(async tx=>{
   const [current]=await tx.$queryRaw<{digest:string}[]>`
    SELECT digest FROM pilot_credentials WHERE user_id=${credential.user_id} FOR UPDATE`;
   const u=await tx.user.findUnique({where:{id:credential.user_id}});
   if(current?.digest!==credential.digest||!u||u.active!==1n||!allowed(u.role,'read'))throw new UnauthorizedException('Неверные данные');
   await tx.pilotSession.deleteMany({where:{expires_at:{lte:new Date()}}});
   await tx.pilotSession.create({data:{digest:tokenHash(token),user_id:u.id,expires_at:new Date(Date.now()+8*3600000)}});
   await tx.pilotAudit.create({data:{actor_id:u.id,action:'login'}});
   return {token,user:{id:String(u.id),name:u.name,role:u.role}};
  });
 }
 @Post('password') @HttpCode(200) @UseGuards(AuthGuard)
 async password(@Req() r:Request,@Body() raw:unknown){
  let oldPassword:unknown,digest:string;
  try{
   const data=obj(raw,['current_password','new_password']);
   oldPassword=data.current_password;
   if(oldPassword===data.new_password)throw Error();
   digest=passwordHash(data.new_password as string);
  }catch{throw new BadRequestException('Новый пароль должен отличаться от текущего и содержать 12–128 символов')}
  const uid=r.actor.id;
  const previous=await this.db.pilotCredential.findUnique({where:{user_id:uid}});
  if(!previous||!verifyPassword(oldPassword,previous.digest))throw new UnauthorizedException('Неверный текущий пароль');
  return this.db.$transaction(async t=>{
   await lockAndAuthorize(t, r, uid);
   const updated=await t.pilotCredential.updateMany({where:{user_id:uid,digest:previous.digest},data:{digest}});
   if(!updated.count)throw new UnauthorizedException('Учётные данные изменились');
   await t.pilotSession.deleteMany({where:{user_id:uid}});
   await t.pilotAudit.create({data:{actor_id:uid,action:'credential.change'}});
   return {ok:true};
  });
 }
 @Get('me') @UseGuards(AuthGuard) me(@Req() r:Request){return{...r.actor,id:String(r.actor.id)}}
 @Post('logout') @HttpCode(200) @UseGuards(AuthGuard)
 async logout(@Req() r: Request) {
  return this.db.$transaction(async tx => {
   const actor = await lockAndAuthorize(tx, r, r.actor.id);
   await tx.pilotSession.deleteMany({where: {digest: r.digest}});
   await tx.pilotAudit.create({data: {actor_id: actor.id, action: 'logout'}});
   return {ok: true};
  });
 }
}

@Controller('api/pilot/security') @UseGuards(AuthGuard)
export class SecurityController {
 constructor(private db:Database){}
 private async target(r:Request,raw:string){let uid:bigint;try{uid=id(raw)}catch{throw new BadRequestException('Некорректный ID')};if(!sessionScope(r.actor,uid))throw new ForbiddenException();if(!await this.db.user.findUnique({where:{id:uid}}))throw new NotFoundException();return uid}
 @Post('users/:id/disable') @HttpCode(200) async disable(@Req() r:Request,@Param('id') raw:string){
  if(r.actor.role!=='admin')throw new ForbiddenException();
  const uid=await this.target(r,raw);
  if(uid===r.actor.id)throw new BadRequestException('Нельзя отключить свой аккаунт');
  return this.db.$transaction(async t=>{
   const actor = await lockAndAuthorize(t, r, uid);
   if (actor.role !== 'admin') throw new ForbiddenException();
   await t.user.update({where:{id:uid},data:{active:0n}});
   await t.pilotSession.deleteMany({where:{user_id:uid}});
   await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'credential.disable',entity_id:uid}});
   return {ok:true};
  });
 }
 @Get('users/:id/sessions') async list(@Req() r:Request,@Param('id') raw:string){const uid=await this.target(r,raw);const sessions=await this.db.pilotSession.findMany({where:{user_id:uid,expires_at:{gt:new Date()}},select:{digest:true,expires_at:true},orderBy:{expires_at:'desc'},take:200});return sessions.map(s=>({handle:sessionHandle(s.digest),expires_at:s.expires_at,current:s.digest===r.digest}))}
 @Post('users/:id/revoke') @HttpCode(200)
 async revoke(@Req() r: Request, @Param('id') raw: string, @Body() body: unknown) {
  const uid = await this.target(r, raw);
  let handle: unknown;
  try {
   handle = obj(body, ['handle']).handle;
   if (handle !== 'all-other' && (typeof handle !== 'string' || !/^[a-f0-9]{64}$/.test(handle))) throw Error();
  } catch {
   throw new BadRequestException('Некорректная сессия');
  }
  return this.db.$transaction(async tx => {
   const actor = await lockAndAuthorize(tx, r, uid);
   const sessions = await tx.pilotSession.findMany({
    where: {user_id: uid, expires_at: {gt: new Date()}},
    select: {digest: true},
   });
   const digests = sessions.filter(session =>
    handle === 'all-other' ? session.digest !== r.digest : sessionHandle(session.digest) === handle,
   ).map(session => session.digest);
   const result = await tx.pilotSession.deleteMany({where: {user_id: uid, digest: {in: digests}}});
   await tx.pilotAudit.create({data: {actor_id: actor.id, action: 'session.revoke', entity_id: uid}});
   return {revoked: result.count};
  });
 }
}
