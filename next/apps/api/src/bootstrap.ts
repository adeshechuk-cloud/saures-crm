import 'reflect-metadata';
import { Database, requireDemo } from './db';
import { id, loginName, passwordHash, allowed } from '../../../packages/core';
import { bootstrapFirstAdmin } from './auth-bootstrap';
import { lockCredentialAccounts } from './auth-challenges';

async function main() {
  requireDemo();
  const db = new Database();
  try {
    await db.onModuleInit();
    const [, , requestedUser, requestedLogin] = process.argv;
    if (requestedUser === 'first-admin') {
      await db.$transaction(tx => bootstrapFirstAdmin(tx, process.env, requestedLogin));
      console.log('Synthetic first administrator created');
      return;
    }

    const userId = id(requestedUser);
    const login = loginName(requestedLogin);
    const digest = passwordHash(process.env.PILOT_USER_PASSWORD ?? '');
    await db.$transaction(async tx => {
      await lockCredentialAccounts(tx, [userId]);
      const user = await tx.user.findUnique({where: {id: userId}});
      if (!user || user.active !== 1n || !allowed(user.role, 'read')) throw Error('Active imported user required');
      await tx.pilotCredential.create({data: {user_id: userId, login, digest}});
      await tx.pilotAudit.create({data: {actor_id: userId, action: 'credential-bootstrap'}});
    });
    console.log('Demo credential created for user ' + userId);
  } finally {
    await db.$disconnect();
  }
}

main().catch(() => {
  console.error('Bootstrap failed. Check demo mode, user, unique login and password.');
  process.exitCode = 1;
});
