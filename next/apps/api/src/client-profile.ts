import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,NotFoundException,Param,Patch,Post,Put,Req,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Database} from './db';
import {AuthGuard,Request} from './auth';
import {verifyWriteActor} from './domain-authority';
import {extractCustomFields,lockCustomFieldEntities,applyRequiredCustomFields} from './custom-fields';
import {id,transport,obj} from '../../../packages/core';
import {profileScope,contactInput,contactUpdate,requisiteInput,revision,revisionMatches} from '../../../packages/core/client-profile';
function validate<T>(fn:()=>T):T{try{return fn()}catch(e){throw new BadRequestException(e instanceof Error?e.message:'Некорректные данные')}}
async function client(tx:Prisma.TransactionClient,r:Request,cid:bigint){if(r.actor.role==='viewer')throw new ForbiddenException();const c=await tx.client.findFirst({where:{id:cid,merged_into:null,...profileScope(r.actor)}});if(!c)throw new NotFoundException();return c}
function conflict(){return new ConflictException('Запись изменена. Обновите карточку и повторите действие.')}
@Controller('api/pilot/clients/:clientId/profile') @UseGuards(AuthGuard)
export class ClientProfileController{
 constructor(private readonly db:Database){}
 private async transaction<T>(fn:(tx:Prisma.TransactionClient)=>Promise<T>){try{return await this.db.$transaction(fn,{isolationLevel:Prisma.TransactionIsolationLevel.Serializable})}catch(e){if(e instanceof Prisma.PrismaClientKnownRequestError&&(['P2002','P2034','P2003'].includes(e.code)||(e.code==='P2010'&&['40001','40P01'].includes(String(e.meta?.code)))))throw conflict();throw e}}
 @Get() async read(@Req() r:Request,@Param('clientId') raw:string){
  const cid=validate(()=>id(raw));
  return transport(await this.transaction(async tx=>{
   const c=await client(tx,r,cid);
   const [contacts,details,dealer,requisites]=await Promise.all([
    tx.clientContact.findMany({where:{client_id:cid,archived:0n},orderBy:{id:'desc'},take:101}),
    tx.legacyClientDetail.findUnique({where:{id:cid},select:{
     country:true,region:true,address:true,phone:true,email:true,messenger:true,website:true,source:true,notes:true,
    }}),
    tx.dealer.findUnique({where:{client_id:cid},select:{id:true}}),
    c.kind==='Физлицо'?null:tx.clientRequisite.findUnique({where:{client_id:cid}}),
   ]);
   const dealerDetails=dealer?await tx.legacyDealerDetail.findUnique({where:{id:dealer.id},select:{messenger:true,website:true}}):null;
   return {contacts:contacts.slice(0,100),truncated:contacts.length>100,kind:c.kind,requisites,details,dealerDetails};
  }));
 }
 @Get('duplicates') async duplicates(@Req() r:Request,@Param('clientId') raw:string){
  const cid=validate(()=>id(raw));
  return transport(await this.transaction(async tx=>{
   await client(tx,r,cid);
   const rows=await tx.$queryRaw<{id:bigint;name:string;city:string;reasons:string[]}[]>`
    WITH visible AS (
     SELECT id,name,city FROM clients
     WHERE merged_into IS NULL AND (${r.actor.role==='admin'} OR owner_id=${r.actor.id})
    ), phones AS (
     SELECT v.id,regexp_replace(d.phone,'[^0-9]','','g') AS digits FROM visible v JOIN legacy_client_details d USING(id)
     UNION ALL
     SELECT v.id,regexp_replace(c.phone,'[^0-9]','','g') FROM visible v
     JOIN pilot_client_contacts c ON c.client_id=v.id AND c.archived=0
    ), evidence AS (
     SELECT id,'phone' AS reason,CASE WHEN digits ~ '^8[0-9]{10}$'
       THEN '7'||substr(digits,2) ELSE digits END AS value
     FROM phones WHERE length(digits) BETWEEN 7 AND 15
     UNION ALL
     SELECT v.id,'email',lower(btrim(d.email)) FROM visible v JOIN legacy_client_details d USING(id)
      WHERE btrim(d.email)<>''
     UNION ALL
     SELECT v.id,'email',lower(btrim(c.email)) FROM visible v
      JOIN pilot_client_contacts c ON c.client_id=v.id AND c.archived=0 WHERE btrim(c.email)<>''
     UNION ALL
     SELECT v.id,'inn',COALESCE(p.inn,d.inn) FROM visible v
      LEFT JOIN pilot_client_requisites p ON p.client_id=v.id
      LEFT JOIN legacy_client_details d ON d.id=v.id
      WHERE COALESCE(p.inn,d.inn) ~ '^([0-9]{10}|[0-9]{12})$'
    ), source AS (
     SELECT DISTINCT reason,value FROM evidence WHERE id=${cid}
    )
    SELECT v.id,v.name,v.city,array_agg(DISTINCT e.reason ORDER BY e.reason) AS reasons
    FROM evidence e JOIN source s USING(reason,value) JOIN visible v ON v.id=e.id
    WHERE v.id<>${cid}
    GROUP BY v.id,v.name,v.city ORDER BY cardinality(array_agg(DISTINCT e.reason)) DESC,v.id LIMIT 51
   `;
   return {candidates:rows.slice(0,50),truncated:rows.length>50};
  }));
 }
 @Post('contacts') async create(@Req() r:Request,@Param('clientId') raw:string,@Body() body:unknown){
  if(!['admin','manager'].includes(r.actor.role))throw new ForbiddenException();const cid=validate(()=>id(raw));return transport(await this.transaction(async tx=>{
   await verifyWriteActor(tx,r);await lockCustomFieldEntities(tx,'contact');await client(tx,r,cid);
   const {body:base,fields}=extractCustomFields(body),data=validate(()=>contactInput(base));
   if(await tx.clientContact.count({where:{client_id:cid,archived:0n}})>=100)throw new ConflictException('Лимит: 100 активных контактов');
   const row=await tx.clientContact.create({data:{...data,client_id:cid,revision:1n,archived:0n}});
   await applyRequiredCustomFields(tx,r,'contact',row.id,fields);await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'client.contact.create',entity_id:row.id}});return row;
  }));
 }
 @Patch('contacts/:id') async update(@Req() r:Request,@Param('clientId') raw:string,@Param('id') rawId:string,@Body() body:unknown){
  if(!['admin','manager'].includes(r.actor.role))throw new ForbiddenException();const cid=validate(()=>id(raw)),contactId=validate(()=>id(rawId));return transport(await this.transaction(async tx=>{
   await verifyWriteActor(tx,r);await lockCustomFieldEntities(tx,'contact');await client(tx,r,cid);
   const where={id:contactId,client_id:cid,archived:0n};const old=await tx.clientContact.findFirst({where});if(!old)throw new NotFoundException();
   const {body:base,fields}=extractCustomFields(body),p=validate(()=>contactUpdate(base));if(!revisionMatches(old.revision,p.revision))throw conflict();
   const row=await tx.clientContact.update({where:{id:contactId},data:{...p.contact,revision:{increment:1n},updated_at:new Date()}});
   await applyRequiredCustomFields(tx,r,'contact',contactId,fields);await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'client.contact.update',entity_id:contactId}});return row;
  }));
 }
 @Post('contacts/:id/archive') async archive(@Req() r:Request,@Param('clientId') raw:string,@Param('id') rawId:string,@Body() body:unknown){const cid=validate(()=>id(raw)),contactId=validate(()=>id(rawId)),rev=validate(()=>revision(obj(body,['revision']).revision));return transport(await this.transaction(async tx=>{await verifyWriteActor(tx,r);await client(tx,r,cid);const old=await tx.clientContact.findFirst({where:{id:contactId,client_id:cid}});if(!old)throw new NotFoundException();if(old.archived===1n)return {id:contactId,archived:true};if(!revisionMatches(old.revision,rev))throw conflict();await tx.clientContact.update({where:{id:contactId},data:{archived:1n,revision:{increment:1n},updated_at:new Date()}});await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'client.contact.archive',entity_id:contactId}});return {id:contactId,archived:true}}))}
 @Put('requisites') async save(@Req() r:Request,@Param('clientId') raw:string,@Body() body:unknown){const cid=validate(()=>id(raw));return transport(await this.transaction(async tx=>{await verifyWriteActor(tx,r);const c=await client(tx,r,cid);const {revision:rev,...data}=validate(()=>requisiteInput(body,c.kind));const old=await tx.clientRequisite.findUnique({where:{client_id:cid}});if(!revisionMatches(old?.revision,rev))throw conflict();const row=await tx.clientRequisite.upsert({where:{client_id:cid},create:{client_id:cid,...data,revision:1n},update:{...data,revision:{increment:1n},updated_at:new Date()}});await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'client.requisite.save',entity_id:cid}});return row}))}
}
