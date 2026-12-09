import {BadRequestException,Body,CanActivate,Controller,ExecutionContext,ForbiddenException,Get,NotFoundException,Param,HttpCode,Injectable,Post,Req,UnauthorizedException,UseGuards,HttpException} from '@nestjs/common';
import {Database} from './db';
import {Actor,Role,allowed,bearer,loginName,newToken,tokenHash,passwordHash,verifyPassword,obj,id,sessionScope,sessionHandle} from '../../../packages/core';
export type Request={headers:Record<string,unknown>;actor:Actor;digest:string};
@Injectable()
export class AuthGuard implements CanActivate {
 constructor(private db:Database){}
 async canActivate(ctx:ExecutionContext){const req=ctx.switchToHttp().getRequest<Request>();let digest:string;try{digest=bearer(req.headers.authorization)}catch{throw new UnauthorizedException('Требуется вход')};const session=await this.db.pilotSession.findUnique({where:{digest}});if(!session||session.expires_at<=new Date())throw new UnauthorizedException('Сессия истекла');const u=await this.db.user.findUnique({where:{id:session.user_id}});if(!u||u.active!==1n||!allowed(u.role,'read'))throw new UnauthorizedException('Доступ закрыт');req.actor={id:u.id,name:u.name,role:u.role as Role};req.digest=digest;return true}
}
const dummy=passwordHash(newToken());
// Simple global local-instance limit; not a production distributed rate limiter.
let windowStart=0,attempts=0;
@Controller('api/pilot/auth')
export class AuthController {
 constructor(private db:Database){}
 @Post('login') @HttpCode(200) async login(@Body() raw:unknown){const now=Date.now();if(now-windowStart>=60000){windowStart=now;attempts=0}if(++attempts>30)throw new HttpException('Слишком много попыток',429);let data:Record<string,unknown>,login:string;try{data=obj(raw,['login','password']);login=loginName(data.login)}catch{throw new BadRequestException('Некорректные данные')};const credential=await this.db.pilotCredential.findUnique({where:{login}});const ok=verifyPassword(data.password,credential?.digest??dummy);const u=credential?await this.db.user.findUnique({where:{id:credential.user_id}}):null;if(!ok||!u||u.active!==1n||!allowed(u.role,'read'))throw new UnauthorizedException('Неверные данные');const token=newToken();await this.db.$transaction(async tx=>{await tx.pilotSession.deleteMany({where:{expires_at:{lte:new Date()}}});await tx.pilotSession.create({data:{digest:tokenHash(token),user_id:u.id,expires_at:new Date(Date.now()+8*3600000)}});await tx.pilotAudit.create({data:{actor_id:u.id,action:'login'}})});return{token,user:{id:String(u.id),name:u.name,role:u.role}}}
 @Get('me') @UseGuards(AuthGuard) me(@Req() r:Request){return{...r.actor,id:String(r.actor.id)}}
 @Post('logout') @HttpCode(200) @UseGuards(AuthGuard) async logout(@Req() r:Request){await this.db.$transaction(async tx=>{await tx.pilotSession.deleteMany({where:{digest:r.digest}});await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'logout'}})});return{ok:true}}
}

@Controller('api/pilot/security') @UseGuards(AuthGuard)
export class SecurityController {
 constructor(private db:Database){}
 private async target(r:Request,raw:string){let uid:bigint;try{uid=id(raw)}catch{throw new BadRequestException('Некорректный ID')};if(!sessionScope(r.actor,uid))throw new ForbiddenException();if(!await this.db.user.findUnique({where:{id:uid}}))throw new NotFoundException();return uid}
 @Get('users/:id/sessions') async list(@Req() r:Request,@Param('id') raw:string){const uid=await this.target(r,raw);const sessions=await this.db.pilotSession.findMany({where:{user_id:uid,expires_at:{gt:new Date()}},select:{digest:true,expires_at:true},orderBy:{expires_at:'desc'},take:200});return sessions.map(s=>({handle:sessionHandle(s.digest),expires_at:s.expires_at,current:s.digest===r.digest}))}
 @Post('users/:id/revoke') @HttpCode(200) async revoke(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){const uid=await this.target(r,raw);let handle:unknown;try{handle=obj(body,['handle']).handle;if(handle!=='all-other'&&(typeof handle!=='string'||!/^[a-f0-9]{64}$/.test(handle)))throw Error()}catch{throw new BadRequestException('Некорректная сессия')};return this.db.$transaction(async t=>{const sessions=await t.pilotSession.findMany({where:{user_id:uid,expires_at:{gt:new Date()}},select:{digest:true}});const digests=sessions.filter(s=>handle==='all-other'?s.digest!==r.digest:sessionHandle(s.digest)===handle).map(s=>s.digest);const result=await t.pilotSession.deleteMany({where:{user_id:uid,digest:{in:digests}}});await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'session.revoke',entity_id:uid}});return{revoked:result.count}})}
}
