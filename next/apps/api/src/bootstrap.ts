import 'reflect-metadata';
import {Database,requireDemo} from './db';
import {id,loginName,passwordHash,allowed} from '../../../packages/core';
async function main(){requireDemo();const db=new Database();try{await db.onModuleInit();const user_id=id(process.argv[2]),login=loginName(process.argv[3]),digest=passwordHash(process.env.PILOT_USER_PASSWORD??'');const u=await db.user.findUnique({where:{id:user_id}});if(!u||u.active!==1n||!allowed(u.role,'read'))throw Error('Active imported user required');await db.$transaction(async tx=>{await tx.pilotCredential.create({data:{user_id,login,digest}});await tx.pilotAudit.create({data:{actor_id:user_id,action:'credential-bootstrap'}})});console.log('Demo credential created for user '+user_id)}finally{await db.$disconnect()}}
main().catch(()=>{console.error('Bootstrap failed. Check demo mode, user, unique login and password.');process.exitCode=1});
