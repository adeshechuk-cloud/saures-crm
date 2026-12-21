import {BadRequestException,ConflictException,HttpException} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {obj,snapshotMatches} from '../../../packages/core';

export type EditConflictCode='CLIENT_EDIT_CONFLICT'|'TASK_EDIT_CONFLICT'|'LEAD_EDIT_CONFLICT'|'DEAL_EDIT_CONFLICT';
export function editConflict(code:EditConflictCode){return new ConflictException({statusCode:409,code,message:'Запись изменилась. Обновите карточку.'})}
export function editSerializationConflict(e:unknown,code:EditConflictCode){if(e instanceof Prisma.PrismaClientKnownRequestError&&e.code==='P2034')throw editConflict(code)}
function checked<T>(parse:()=>T):T{try{return parse()}catch(e){throw new BadRequestException(e instanceof Error?e.message:'Invalid edit payload')}}
// Invoke only after the authorized scoped record was loaded. Check its original
// values before domain validation; the subsequent conditional update is the CAS.
export function editSnapshot<E extends object,D>(body:unknown,row:object,expectedInput:(v:unknown)=>E,dataInput:(v:unknown)=>D,code:EditConflictCode){
 if(body&&typeof body==='object'&&!Array.isArray(body)&&!Object.prototype.hasOwnProperty.call(body,'expected'))throw new HttpException('Требуется исходный снимок.',428);
 const wrapper=checked(()=>obj(body,['expected','data']));
 const expected=checked(()=>expectedInput(wrapper.expected));
 if(!snapshotMatches(row,expected))throw editConflict(code);
 return {expected,data:checked(()=>dataInput(wrapper.data))};
}
