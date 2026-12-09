import {BadRequestException,Controller,ForbiddenException,Get,NotFoundException,Param,Req,UseGuards} from '@nestjs/common';
import {Database} from './db';
import {AuthGuard,Request} from './auth';
import {id,transport} from '../../../packages/core';
import {logisticsScope} from '../../../packages/core/cdek';
import {logisticsDetail} from './cdek';
@Controller('api/pilot/logistics') @UseGuards(AuthGuard)
export class LogisticsController{
 constructor(private db:Database){}
 @Get('orders/:id') async detail(@Req() r:Request,@Param('id') raw:string){if(r.actor.role==='viewer')throw new ForbiddenException();let oid:bigint;try{oid=id(raw)}catch{throw new BadRequestException('Некорректный ID заказа')}
  return transport(await this.db.$transaction(async t=>{const order=await t.order.findUnique({where:{id:oid},select:{id:true,owner_id:true,delivery_fee:true,shipping:true,total:true}});if(!order||!logisticsScope(r.actor,order.owner_id))throw new NotFoundException();return {order,...await logisticsDetail(t,oid)}}));
 }
}
