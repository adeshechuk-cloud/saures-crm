import {BadRequestException,ConflictException,Body,CanActivate,Controller,ExecutionContext,ForbiddenException,Get,NotFoundException,Param,HttpCode,Injectable,Post,Req,UnauthorizedException,UseGuards,HttpException} from '@nestjs/common';
import type {Prisma} from '@prisma/client';
import {Database} from './db';
import {Actor,Role,allowed,bearer,loginName,newToken,tokenHash,passwordHash,verifyPassword,obj,id,sessionScope,sessionHandle} from '../../../packages/core';
import {
  activeUser, attemptChallenge, authFactor, authorizedChallengeUser, consumeChallenge, createPilotSession,
  issueChallenge, limitRequests, locateChallenge, lockCredentialAccounts, newFactor, refused, replaceRecoveryCodes,
  requireSyntheticAuth, syntheticAuthEnabled, tokenInput, verifyFactor, verifyLoginFactor,
} from './auth-challenges';
import { FactorKeyring } from './auth-factors';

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

export async function lockAndAuthorize(tx: Prisma.TransactionClient, request: Request, target: bigint) {
  await lockCredentialAccounts(tx, [request.actor.id, target]);
  // A locking read rejects a revoked row even when a Serializable domain
  // command established its snapshot before revocation acquired the account.
  let sessions: {digest: string}[];
  try {
    sessions = await tx.$queryRaw<{digest: string}[]>`
      SELECT digest FROM pilot_sessions WHERE digest=${request.digest} FOR SHARE`;
  } catch (error) {
    if (error instanceof Prisma.PrismaClientKnownRequestError &&
        error.code === 'P2010' && error.meta?.code === '40001') {
      throw new ConflictException('Сессия изменилась. Повторите вход.');
    }
    throw error;
  }
  if (!sessions.length) throw new UnauthorizedException('Сессия истекла');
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
@Controller('api/pilot/auth')
export class AuthController {
 constructor(private db: Database) {
  if (syntheticAuthEnabled()) FactorKeyring.fromEnvironment(process.env);
 }

 @Get('capabilities')
 capabilities() {
  return {syntheticAuth: syntheticAuthEnabled()};
 }

 @Post('login') @HttpCode(200)
 async login(@Body() raw: unknown) {
  limitRequests('login', 30);
  let data: Record<string, unknown>, login: string;
  try {
   data = obj(raw, ['login', 'password']);
   login = loginName(data.login);
  } catch {
   throw new BadRequestException('Некорректные данные');
  }
  const credential = await this.db.pilotCredential.findUnique({where: {login}});
  if (!verifyPassword(data.password, credential?.digest ?? dummy) || !credential) {
   throw new UnauthorizedException('Неверные данные');
  }
  return this.db.$transaction(async tx => {
   await lockCredentialAccounts(tx, [credential.user_id]);
   const current = await tx.pilotCredential.findUnique({where: {user_id: credential.user_id}});
   const user = await tx.user.findUnique({where: {id: credential.user_id}});
   if (current?.digest !== credential.digest || !activeUser(user)) {
    throw new UnauthorizedException('Неверные данные');
   }
   const enabled = syntheticAuthEnabled();
   // Disabling the prototype or losing its configuration cannot bypass an
   // existing account's MFA. Legacy fixture schemas legitimately lack factors.
   const [state] = await tx.$queryRaw<[{installed: boolean}]>`
     SELECT to_regclass('pilot_auth_factors') IS NOT NULL AS installed`;
   if (enabled || state.installed) {
    if (await authFactor(tx, user.id)) {
     if (!enabled) refused();
     const issue = await issueChallenge(tx, 'mfa-login', user, {credentialDigest: credential.digest});
     if (!issue) throw new HttpException('Слишком много попыток', 429);
     return {challenge: issue.token, expires_at: issue.expires_at};
    }
   }
   return createPilotSession(tx, user);
  });
 }

 @Post('invitations') @HttpCode(201) @UseGuards(AuthGuard)
 async invite(@Req() request: Request, @Body() raw: unknown) {
  requireSyntheticAuth();
  if (request.actor.role !== 'admin') throw new ForbiddenException();
  let target: bigint, login: string;
  try {
    const data = obj(raw, ['user_id', 'login']);
    target = id(data.user_id);
    login = loginName(data.login);
  } catch {
    throw new BadRequestException('Некорректное приглашение');
  }
  return this.db.$transaction(async tx => {
    const issuer = await lockAndAuthorize(tx, request, target);
    if (issuer.role !== 'admin') throw new ForbiddenException();
    const user = await tx.user.findUnique({where: {id: target}});
    if (!activeUser(user) || user.role === 'admin' ||
        await tx.pilotCredential.findFirst({where: {OR: [{user_id: target}, {login}]}})) refused();
    const issue = await issueChallenge(tx, 'invite', user, {issuerId: issuer.id, login});
    await tx.pilotAudit.create({data: {actor_id: issuer.id, action: 'invitation.issue', entity_id: target}});
    return issue;
  });
 }

 @Post('invite/accept') @HttpCode(200)
 async acceptInvite(@Body() raw: unknown) {
  requireSyntheticAuth();
  limitRequests('accept', 20);
  const {token, password} = this.passwordTransition(raw);
  const result = await this.db.$transaction(async tx => {
    const pending = await locateChallenge(tx, 'invite', token);
    if (!pending?.issuer_id) return false;
    await lockCredentialAccounts(tx, [pending.user_id, pending.issuer_id]);
    const challenge = await attemptChallenge(tx, 'invite', token);
    if (!challenge?.login) return false;
    const user = await authorizedChallengeUser(tx, challenge);
    if (!user || user.role === 'admin') return false;
    const created = await tx.pilotCredential.createMany({
      data: {user_id: user.id, login: challenge.login, digest: password}, skipDuplicates: true,
    });
    if (!created.count) return false;
    await consumeChallenge(tx, challenge);
    await tx.pilotAudit.create({data: {actor_id: user.id, action: 'invitation.accept'}});
    return true;
  });
  if (!result) refused();
  return {ok: true};
 }

 @Post('reset/request') @HttpCode(200)
 async requestReset(@Body() raw: unknown) {
  requireSyntheticAuth();
  limitRequests('reset', 15);
  let login: string;
  try {
    login = loginName(obj(raw, ['login']).login);
  } catch {
    throw new BadRequestException('Некорректный логин');
  }
  const issued = await this.db.$transaction(async tx => {
    const credential = await tx.pilotCredential.findUnique({where: {login}});
    if (!credential) return null;
    await lockCredentialAccounts(tx, [credential.user_id]);
    const current = await tx.pilotCredential.findUnique({where: {user_id: credential.user_id}});
    const user = await tx.user.findUnique({where: {id: credential.user_id}});
    if (!current || current.login !== login || !activeUser(user)) return null;
    return issueChallenge(tx, 'reset', user, {credentialDigest: current.digest});
  });
  if (issued) this.deliverSyntheticReset(login, issued.token);
  return {ok: true};
 }

 // No live provider or in-app retrieval endpoint. Test doubles can capture
 // the one-time value without introducing recoverable token storage.
 protected deliverSyntheticReset(_login: string, _token: string) {}

 @Post('reset/confirm') @HttpCode(200)
 async confirmReset(@Body() raw: unknown) {
  requireSyntheticAuth();
  limitRequests('confirm', 20);
  const {token, password} = this.passwordTransition(raw);
  const result = await this.db.$transaction(async tx => {
    const pending = await locateChallenge(tx, 'reset', token);
    if (!pending) return false;
    await lockCredentialAccounts(tx, [pending.user_id]);
    const challenge = await attemptChallenge(tx, 'reset', token);
    if (!challenge) return false;
    const user = await authorizedChallengeUser(tx, challenge);
    if (!user) return false;
    await tx.pilotCredential.update({where: {user_id: user.id}, data: {digest: password}});
    await tx.pilotSession.deleteMany({where: {user_id: user.id}});
    await consumeChallenge(tx, challenge);
    await tx.pilotAudit.create({data: {actor_id: user.id, action: 'credential.reset'}});
    return true;
  });
  if (!result) refused();
  return {ok: true};
 }

 private passwordTransition(raw: unknown) {
  try {
    const data = obj(raw, ['token', 'password']);
    return {token: tokenInput(data.token), password: passwordHash(data.password as string)};
  } catch {
    throw new BadRequestException('Некорректный запрос');
  }
 }

 @Post('mfa/setup') @HttpCode(200) @UseGuards(AuthGuard)
 async setupMfa(@Req() request: Request, @Body() raw: unknown) {
  requireSyntheticAuth();
  limitRequests('verify', 35);
  const password = this.fields(raw, ['password']).password;
  const userId = request.actor.id;
  return this.db.$transaction(async tx => {
    const actor = await lockAndAuthorize(tx, request, userId);
    const user = await tx.user.findUnique({where: {id: actor.id}});
    const credential = await tx.pilotCredential.findUnique({where: {user_id: actor.id}});
    if (!user || !verifyPassword(password, credential?.digest ?? dummy) ||
        !credential || await authFactor(tx, actor.id)) refused();
    const factor = newFactor(actor.id);
    const issue = await issueChallenge(tx, 'mfa-enroll', user, {
      sessionDigest: request.digest, credentialDigest: credential.digest, factor: factor.encrypted,
    });
    if (!issue) refused();
    return {challenge: issue.token, expires_at: issue.expires_at, secret: factor.secret};
  });
 }

 @Post('mfa/enroll') @HttpCode(200) @UseGuards(AuthGuard)
 async enrollMfa(@Req() request: Request, @Body() raw: unknown) {
  requireSyntheticAuth();
  limitRequests('verify', 35);
  const {challenge: token, code} = this.mfaInput(raw);
  const userId = request.actor.id;
  const result = await this.db.$transaction(async tx => {
    await lockAndAuthorize(tx, request, userId);
    const pending = await locateChallenge(tx, 'mfa-enroll', token);
    if (!pending || pending.session_digest !== request.digest || pending.user_id !== userId) return null;
    const challenge = await attemptChallenge(tx, 'mfa-enroll', token);
    if (!challenge || !challenge.key_version || !challenge.encrypted_factor ||
        !await authorizedChallengeUser(tx, challenge) || await authFactor(tx, userId)) return null;
    const step = verifyFactor(userId, {
      key_version: challenge.key_version, encrypted_factor: challenge.encrypted_factor,
    }, code, -1n);
    if (step === null) return null;
    await tx.$executeRaw`
      INSERT INTO pilot_auth_factors (user_id,key_version,encrypted_factor,last_step)
      VALUES (${userId},${challenge.key_version},${challenge.encrypted_factor},${step})`;
    await consumeChallenge(tx, challenge);
    await tx.pilotSession.deleteMany({where: {user_id: userId, digest: {not: request.digest}}});
    await tx.pilotAudit.create({data: {actor_id: userId, action: 'mfa.enroll'}});
    return replaceRecoveryCodes(tx, userId);
  });
  if (!result) refused();
  return {recovery_codes: result};
 }

 @Post('mfa/verify') @HttpCode(200)
 async verifyMfa(@Body() raw: unknown) {
  requireSyntheticAuth();
  limitRequests('verify', 35);
  const {challenge: token, code} = this.mfaInput(raw);
  const result = await this.db.$transaction(async tx => {
    const pending = await locateChallenge(tx, 'mfa-login', token);
    if (!pending) return null;
    await lockCredentialAccounts(tx, [pending.user_id]);
    const challenge = await attemptChallenge(tx, 'mfa-login', token);
    if (!challenge) return null;
    const user = await authorizedChallengeUser(tx, challenge);
    if (!user || !await verifyLoginFactor(tx, user.id, code)) return null;
    await consumeChallenge(tx, challenge);
    await tx.pilotAudit.create({data: {actor_id: user.id, action: 'mfa.verify'}});
    return createPilotSession(tx, user);
  });
  if (!result) refused();
  return result;
 }

 @Post('mfa/recovery-codes') @HttpCode(200) @UseGuards(AuthGuard)
 async regenerateRecovery(@Req() request: Request, @Body() raw: unknown) {
  requireSyntheticAuth();
  limitRequests('verify', 35);
  const {password, code} = this.fields(raw, ['password', 'code']);
  if (typeof code !== 'string' || !/^\d{6}$/.test(code)) throw new BadRequestException('Некорректный код');
  const userId = request.actor.id;
  return this.db.$transaction(async tx => {
    await lockAndAuthorize(tx, request, userId);
    const credential = await tx.pilotCredential.findUnique({where: {user_id: userId}});
    if (!credential || !verifyPassword(password, credential.digest) ||
        !await verifyLoginFactor(tx, userId, code)) refused();
    await tx.pilotAudit.create({data: {actor_id: userId, action: 'mfa.recovery.regenerate'}});
    return {recovery_codes: await replaceRecoveryCodes(tx, userId)};
  });
 }

 @Post('session/rotate') @HttpCode(200) @UseGuards(AuthGuard)
 async rotateSession(@Req() request: Request) {
  requireSyntheticAuth();
  const userId = request.actor.id;
  return this.db.$transaction(async tx => {
    await lockAndAuthorize(tx, request, userId);
    const token = newToken();
    await tx.pilotSession.update({where: {digest: request.digest}, data: {digest: tokenHash(token)}});
    await tx.pilotAudit.create({data: {actor_id: userId, action: 'session.rotate'}});
    return {token};
  });
 }

 private fields(raw: unknown, keys: string[]) {
  try { return obj(raw, keys); } catch { throw new BadRequestException('Некорректный запрос'); }
 }

 private mfaInput(raw: unknown) {
  const data = this.fields(raw, ['challenge', 'code']);
  if (typeof data.code !== 'string' || !/^(?:[0-9]{6}|[a-f0-9]{64})$/.test(data.code)) {
    throw new BadRequestException('Некорректный код');
  }
  return {challenge: tokenInput(data.challenge, 'challenge'), code: data.code};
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
