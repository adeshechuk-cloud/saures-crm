import { ForbiddenException } from '@nestjs/common';
import type { Prisma } from '@prisma/client';
import { lockAndAuthorize, type Request } from './auth';

/** Keep authorization and a domain write in the same transaction. */
export async function verifyWriteActor(tx: Prisma.TransactionClient, request: Request) {
  const actor = await lockAndAuthorize(tx, request, request.actor.id);
  if (actor.role !== request.actor.role) {
    throw new ForbiddenException('Полномочия изменились. Обновите данные и повторите действие.');
  }
}
