import assert from 'node:assert/strict';
import { AuthController, AuthGuard, SecurityController } from '../dist/api/apps/api/src/auth.js';
import { Database } from '../dist/api/apps/api/src/db.js';

// Pause after the real guard has attached the actor. Revoke through the same
// controllers before proceeding, with no sleeps or timing assumptions.
export async function verifyRevocationDuringRequest({adminToken, adminPeerToken, userToken, userId, userPassword}) {
  const db = new Database();
  await db.onModuleInit();
  try {
    const guard = new AuthGuard(db);
    const auth = new AuthController(db);
    const security = new SecurityController(db);
    const authenticate = async token => {
      const request = {headers: {authorization: 'Bearer ' + token}};
      assert.equal(await guard.canActivate({
        switchToHttp: () => ({getRequest: () => request}),
      }), true);
      return request;
    };
    const admin = await authenticate(adminToken);
    const adminPeer = await authenticate(adminPeerToken);
    const user = await authenticate(userToken);
    const credential = await db.pilotCredential.findUniqueOrThrow({where: {user_id: user.actor.id}});

    const sessionHandle = async (owner, target) => {
      const sessions = await security.list(owner, target);
      const active = sessions.find(session => session.current);
      assert(active);
      return active.handle;
    };
    const userHandle = await sessionHandle(user, userId);
    const adminPeerHandle = await sessionHandle(adminPeer, String(adminPeer.actor.id));
    assert.deepEqual(await security.revoke(admin, userId, {handle: userHandle}), {revoked: 1});
    assert.deepEqual(await security.revoke(admin, String(adminPeer.actor.id), {handle: adminPeerHandle}),
      {revoked: 1});

    const auditCount = await db.pilotAudit.count();
    const unauthorized = {message: 'Сессия истекла'};
    await assert.rejects(() => auth.password(user, {
      current_password: userPassword, new_password: userPassword + '-must-not-change',
    }), unauthorized);
    await assert.rejects(() => auth.logout(user), unauthorized);
    await assert.rejects(() => security.revoke(adminPeer, userId, {handle: 'all-other'}), unauthorized);
    await assert.rejects(() => security.disable(adminPeer, userId), unauthorized);
    assert.equal(await db.pilotAudit.count(), auditCount);
    const current = await db.pilotCredential.findUniqueOrThrow({where: {user_id: user.actor.id}});
    assert.equal(current.digest, credential.digest, 'Blocked password change preserves the credential');
    const {active} = await db.user.findUniqueOrThrow({where: {id: user.actor.id}});
    assert.equal(active, 1n, 'Blocked disable preserves the active account');
  } finally {
    await db.$disconnect();
  }
}
