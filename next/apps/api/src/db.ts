import {Injectable,OnModuleInit,OnModuleDestroy,Optional} from '@nestjs/common';
import {PrismaClient} from '@prisma/client';
import {demoDatabaseUrl} from '../../../packages/core/demo-db';
import {traceDatabaseOperation} from './request-evidence';
import {assertRuntimePolicy} from '../../../packages/core/runtime-policy';
export function requireDemo(){assertRuntimePolicy(process.env);if(process.env.SAURES_PILOT_DEMO!=='1')throw Error('Set SAURES_PILOT_DEMO=1 for synthetic demo only');demoDatabaseUrl(process.env.DATABASE_URL)}
@Injectable()
export class Database extends PrismaClient implements OnModuleInit,OnModuleDestroy {
 constructor(@Optional() options?: ConstructorParameters<typeof PrismaClient>[0]) {
  super(options);
  this.$use((parameters, next) => traceDatabaseOperation(() => next(parameters)));
 }
 private async requireAuthRestoreFence() {
  try {
   const [state] = await this.$queryRaw<{hasAuth:boolean; hasFence:boolean}[]>`
    SELECT to_regclass('saures_pilot.pilot_auth_challenges') IS NOT NULL AS "hasAuth",
           to_regprocedure('saures_pilot.auth_restore_ready()') IS NOT NULL AS "hasFence"`;
   if (state && !state.hasAuth && !state.hasFence && process.env.SAURES_SYNTHETIC_AUTH_REQUIRE_FENCE !== '1') return;
   if (state?.hasFence) {
    const [fence] = await this.$queryRaw<{ready:boolean}[]>`
     SELECT saures_pilot.auth_restore_ready() AS ready`;
    if (fence?.ready) return;
   }
  } catch {
   // Keep DB internals and secrets out of the public process error.
  }
  throw Error('Synthetic Auth restore quarantine is unresolved');
 }
 async onModuleInit(){requireDemo();await this.$connect();const mode=await this.meta.findUnique({where:{key:'mode'}});if(mode?.value!=='demo'){await this.$disconnect();throw Error('Only synthetic demo data allowed')}try{await this.requireAuthRestoreFence()}catch(error){await this.$disconnect();throw error}await this.pilotCredential.count();await this.lead.count();await this.quote.count();await this.partnerCredential.count();await this.partnerAssignment.count();await this.serviceTicket.count();await this.serviceRma.count();await this.call.count();await this.analyticsPlan.count();await this.pilotCallResult.count();await this.customerAccount.count();await this.customerSession.count();await this.integrationEvent.count();await this.integrationAttempt.count();await this.unfMapping.count();await this.unfProductSnapshot.count();await this.unfFinanceSnapshot.count();await this.bitrixMapping.count();await this.bitrixOrderSnapshot.count();await this.cloudMapping.count();await this.cloudTelemetry.count();await this.cloudEvent.count();await this.telephonyMapping.count();await this.telephonyCall.count();await this.mailMapping.count();await this.mailMessage.count();await this.mailDraft.count();await this.messengerMapping.count();await this.messengerMessage.count();await this.messengerDraft.count();await this.cdekQuote.count();await this.cdekShipment.count();await this.cdekShipmentEvent.count();await this.aiReview.count();await this.clientContact.count();await this.clientRequisite.count();await this.internalAction.count();}
 async onModuleDestroy(){await this.$disconnect()}
}
