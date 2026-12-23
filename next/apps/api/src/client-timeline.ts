import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,NotFoundException,Param,Post,Query,Req,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {AuthGuard,type Request} from './auth';
import {Database} from './db';
import {verifyWriteActor} from './domain-authority';
import {profileScope} from '../../../packages/core/client-profile';

type Kind='call'|'mail'|'max'|'telegram'|'comment';
type Cursor={at:string;kind:Kind;id:bigint};
type TimelineRow={id:bigint;kind:Kind;at:string;title:string;status:string;author_id:bigint|null;author:string|null;body:string|null};
const kinds:readonly Kind[]=['call','mail','max','telegram','comment'];
const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const maxId=9223372036854775807n;
function bad(){return new BadRequestException('Некорректные данные истории клиента')}
function staff(r:Request){if(r.actor.role!=='admin'&&r.actor.role!=='manager')throw new ForbiddenException()}
function canonicalId(v:unknown){if(typeof v!=='string'||!/^[1-9][0-9]{0,18}$/.test(v)||BigInt(v)>maxId)throw bad();return BigInt(v)}
function timelineLimit(v:unknown){if(v===undefined)return 50;if(typeof v!=='string'||!/^(?:[1-9]|[1-4][0-9]|50)$/.test(v))throw bad();return Number(v)}
function isCanonicalTime(v:unknown):v is string{
 if(typeof v!=='string'||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$/.test(v)||v.startsWith('0000'))return false;
 const millis=v.slice(0,23)+'Z';const d=new Date(millis);
 return Number.isFinite(d.getTime())&&d.toISOString()===millis;
}
function encodeCursor(cid:bigint,row:Cursor){return Buffer.from(JSON.stringify([1,String(cid),row.at,row.kind,String(row.id)]),'utf8').toString('base64url')}
function readCursor(raw:unknown,cid:bigint):Cursor|null{
 if(raw===undefined)return null;
 if(typeof raw!=='string'||raw.length>256||!/^[A-Za-z0-9_-]+$/.test(raw))throw bad();
 try{
  const data:unknown=JSON.parse(Buffer.from(raw,'base64url').toString('utf8'));
  if(!Array.isArray(data)||data.length!==5||data[0]!==1||data[1]!==String(cid)||!isCanonicalTime(data[2])||!kinds.includes(data[3]))throw bad();
  const row:Cursor={at:data[2],kind:data[3],id:canonicalId(data[4])};
  if(encodeCursor(cid,row)!==raw)throw bad();
  return row;
 }catch{throw bad()}
}
function commentInput(raw:unknown){
 if(!raw||typeof raw!=='object'||Array.isArray(raw)||Object.getPrototypeOf(raw)!==Object.prototype||Object.keys(raw).length!==2||!Object.hasOwn(raw,'body')||!Object.hasOwn(raw,'request_key'))throw bad();
 const {body,request_key}=raw as Record<string,unknown>;
 if(typeof body!=='string'||body.length>4096||/[\u0000\uD800-\uDFFF]/u.test(body)||!body.trim()||typeof request_key!=='string'||!uuid.test(request_key))throw bad();
 return {body:body.trim(),request_key};
}
function clip(s:string,max:number){const v=s.slice(0,max);return /[\uD800-\uDBFF]$/.test(v)?v.slice(0,-1):v}
function publicRow(x:TimelineRow){
 if(x.kind==='comment')return {id:String(x.id),kind:x.kind,at:x.at,title:x.title,status:x.status,author_id:String(x.author_id),author:clip(x.author?.trim()||('Сотрудник #'+x.author_id),500),body:x.body!};
 return {id:String(x.id),kind:x.kind,at:x.at,title:clip(x.title,500),status:clip(x.status,250)};
}
function commentConflict(){return new ConflictException({statusCode:409,code:'TIMELINE_COMMENT_CONFLICT',message:'Комментарий не создан повторно: запрос уже изменён или возник конфликт записи. Повторите исходный запрос без изменений либо обновите историю.'})}

@Controller('api/pilot/clients/:clientId/timeline') @UseGuards(AuthGuard)
export class ClientTimelineController {
 constructor(private readonly db:Database){}
 @Get() async list(@Req() r:Request,@Param('clientId') rawId:string,@Query('limit') rawLimit?:string,@Query('cursor') rawCursor?:string){
  staff(r);const cid=canonicalId(rawId),limit=timelineLimit(rawLimit),cursor=readCursor(rawCursor,cid),scope=profileScope(r.actor);
  return this.db.$transaction(async t=>{
   if(!await t.client.findFirst({where:{id:cid,merged_into:null,...scope},select:{id:true}}))throw new NotFoundException();
   // Preserve PostgreSQL's microsecond precision, avoiding lossy JS Date in the
   // cursor. Legacy calls have text dates; invalid/noncanonical dates do not
   // participate. Comments do not copy any legacy interaction or provider row.
   const rows=await t.$queryRaw<TimelineRow[]>`
    WITH args AS (SELECT ${cid}::bigint AS cid,${r.actor.role==='admin'}::boolean AS all_staff,${r.actor.id}::bigint AS actor_id,
     ${cursor?.at??null}::timestamptz AS after_at,${cursor?.kind??null}::text AS after_kind,${cursor?.id??null}::bigint AS after_id),
    events AS (
     SELECT c.id,'comment'::text AS kind,c.occurred_at AS occurred_at,'Комментарий'::text AS title,''::text AS status,c.author_id,u.name AS author,c.body
     FROM saures_pilot.pilot_client_timeline_comments c JOIN saures_pilot.users u ON u.id=c.author_id CROSS JOIN args a
     WHERE c.client_id=a.cid
     UNION ALL
     SELECT c.id,'call',CASE WHEN c.occurred ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]([.][0-9]{1,6})?Z$'
         AND pg_input_is_valid(c.occurred,'timestamptz') THEN c.occurred::timestamptz ELSE NULL END,
      (CASE c.direction WHEN 'incoming' THEN 'Входящий · ' WHEN 'outgoing' THEN 'Исходящий · ' ELSE '' END)||(CASE c.outcome WHEN 'answered' THEN 'Состоялся' WHEN 'missed' THEN 'Пропущен' ELSE 'Звонок' END),
      c.status,NULL::bigint,NULL::text,NULL::text
     FROM saures_pilot.calls c CROSS JOIN args a WHERE c.client_id=a.cid AND (a.all_staff OR c.owner_id=a.actor_id)
     UNION ALL
     SELECT m.id,'mail',m.received_at,m.subject,'',NULL::bigint,NULL::text,NULL::text
     FROM saures_pilot.pilot_mail_messages m CROSS JOIN args a WHERE m.client_id=a.cid AND (a.all_staff OR m.owner_id=a.actor_id)
     UNION ALL
     SELECT m.id,m.channel,m.received_at,'Входящее сообщение','',NULL::bigint,NULL::text,NULL::text
     FROM saures_pilot.pilot_messenger_messages m CROSS JOIN args a WHERE m.client_id=a.cid AND (a.all_staff OR m.owner_id=a.actor_id) AND m.channel IN ('max','telegram')
    )
    SELECT e.id,e.kind,to_char(e.occurred_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS at,e.title,e.status,e.author_id,e.author,e.body
    FROM events e CROSS JOIN args a
    WHERE e.occurred_at >= '0001-01-01T00:00:00Z'::timestamptz AND e.occurred_at < '10000-01-01T00:00:00Z'::timestamptz
     AND (a.after_at IS NULL OR (e.occurred_at,e.kind COLLATE "C",e.id)<(a.after_at,a.after_kind COLLATE "C",a.after_id))
    ORDER BY e.occurred_at DESC,e.kind COLLATE "C" DESC,e.id DESC LIMIT ${limit+1}`;
   const page=rows.slice(0,limit),last=page.at(-1);
   return {rows:page.map(publicRow),next_cursor:rows.length>limit&&last?encodeCursor(cid,last):null};
  },{isolationLevel:Prisma.TransactionIsolationLevel.RepeatableRead});
 }
 @Post() async create(@Req() r:Request,@Param('clientId') rawId:string,@Body() raw:unknown){
  staff(r);const cid=canonicalId(rawId),p=commentInput(raw),all=r.actor.role==='admin';
  try{return await this.db.$transaction(async t=>{
   await verifyWriteActor(t,r);
   // Lock actual client ownership and merge state until the write commits.
   const client=await t.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.clients WHERE id=${cid} AND merged_into IS NULL AND (${all} OR owner_id=${r.actor.id}) FOR SHARE`;
   if(client.length!==1)throw new NotFoundException();
   const previous=await t.$queryRaw<TimelineRow[]>`
    SELECT c.id,'comment'::text AS kind,to_char(c.occurred_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS at,'Комментарий'::text AS title,''::text AS status,c.author_id,u.name AS author,c.body
    FROM saures_pilot.pilot_client_timeline_comments c JOIN saures_pilot.users u ON u.id=c.author_id
    WHERE c.client_id=${cid} AND c.author_id=${r.actor.id} AND c.request_key=${p.request_key}::uuid`;
   if(previous.length>1)throw commentConflict();
   if(previous.length===1){if(previous[0].body!==p.body)throw commentConflict();return publicRow(previous[0])}
   const rows=await t.$queryRaw<TimelineRow[]>`
    WITH c AS (INSERT INTO saures_pilot.pilot_client_timeline_comments(client_id,author_id,body,request_key)
     VALUES(${cid},${r.actor.id},${p.body},${p.request_key}::uuid) RETURNING id,occurred_at,author_id,body)
    SELECT c.id,'comment'::text AS kind,to_char(c.occurred_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS at,'Комментарий'::text AS title,''::text AS status,c.author_id,u.name AS author,c.body
    FROM c JOIN saures_pilot.users u ON u.id=c.author_id`;
   if(rows.length!==1)throw commentConflict();
   await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'client.timeline.comment.create',entity_id:rows[0].id}});
   return publicRow(rows[0]);
  },{isolationLevel:Prisma.TransactionIsolationLevel.Serializable})}catch(e){
   if(e instanceof Prisma.PrismaClientKnownRequestError&&(['P2002','P2034','P2003'].includes(e.code)||(e.code==='P2010'&&['40001','40P01','23505','23503','23514','55P03'].includes(String(e.meta?.code)))))throw commentConflict();
   throw e;
  }
 }
}
