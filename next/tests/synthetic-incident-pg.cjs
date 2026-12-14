// Prisma adapter for the disposable incident fixture. No live security roles or routes.
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { randomUUID } = require('node:crypto');
const { Database, requireDemo } = require('../dist/api/apps/api/src/db');
const { registerSyntheticIncident, readSyntheticIncident, changeSyntheticIncident } =
  require('../dist/api/packages/core/synthetic-incident-store');

const context = { actorId: 'operator', scope: 'security-a', session: 'fixture-session', correlationId: randomUUID() };
const initial = 'a'.repeat(64), resultHash = 'b'.repeat(64);
const command = { id: 'incident-1', severity: 'high', systems: ['auth','db'], eventSha256: initial };
const triage = { expectedVersion: 1, state: 'TRIAGED', responsePlan: 'private fixture plan' };

function adapter(db, controls) {
  return { transaction(work) {
    return db.$transaction(async tx => {
      async function append(row, audit, notice) {
        await tx.$executeRaw`INSERT INTO saures_incident_dev.audit(scope,id,version,body)
          VALUES (${row.scope},${row.id},${row.version}::int,${JSON.stringify(audit)}::jsonb)`;
        if (controls.failNotice) throw Error('Fixture notice failure');
        await tx.$executeRaw`INSERT INTO saures_incident_dev.notice(scope,id,version,body)
          VALUES (${row.scope},${row.id},${row.version}::int,${JSON.stringify(notice)}::jsonb)`;
      }
      return work({
        async authorize(ctx) {
          const [row] = await tx.$queryRaw`SELECT actor AS "actorId",scope,may_read AS "mayRead",
            may_respond AS "mayRespond",may_contain AS "mayContain" FROM saures_incident_dev.grant_row
            WHERE scope=${ctx.scope} AND actor=${ctx.actorId} AND session_id=${ctx.session} AND active FOR SHARE`;
          return row ?? null;
        },
        async mayReadEvidence(ctx, hash) {
          const rows = await tx.$queryRaw`SELECT digest FROM saures_incident_dev.evidence_acl
            WHERE scope=${ctx.scope} AND actor=${ctx.actorId} AND digest=${hash} AND allowed FOR SHARE`;
          return rows.length === 1;
        },
        async load(scope, id) {
          const [row] = await tx.$queryRaw`SELECT body,version FROM saures_incident_dev.incident
            WHERE scope=${scope} AND id=${id} FOR UPDATE`;
          if (!row) return null;
          assert.equal(row.body.version, row.version);
          return row.body;
        },
        async insert(row, audit, notice) {
          const n = await tx.$executeRaw`INSERT INTO saures_incident_dev.incident(scope,id,version,body)
            VALUES (${row.scope},${row.id},${row.version}::int,${JSON.stringify(row)}::jsonb)
            ON CONFLICT(scope,id) DO NOTHING`;
          if (n !== 1) return false;
          await append(row,audit,notice);
          return true;
        },
        async replace(expected, row, audit, notice) {
          const n = await tx.$executeRaw`UPDATE saures_incident_dev.incident SET version=${row.version}::int,body=${JSON.stringify(row)}::jsonb
            WHERE scope=${row.scope} AND id=${row.id} AND version=${expected}::int`;
          if (n !== 1) return false;
          await append(row,audit,notice);
          return true;
        },
      });
    });
  } };
}

test('incident lifecycle uses real PostgreSQL locks, current ACL and atomic audit/notice', { timeout: 30000 }, async () => {
  requireDemo();
  const db = new Database();
  const controls = { failNotice: false };
  const store = adapter(db, controls);
  try {
    await db.$connect();
    assert.deepEqual(await db.$queryRaw`SELECT current_user::text AS actor,current_database()::text AS database,
      (SELECT value FROM saures_pilot.meta WHERE key='mode') AS mode`,
      [{ actor:'saures_demo',database:'saures_demo',mode:'demo' }]);
    const counts = () => db.$queryRaw`SELECT
      (SELECT count(*)::int FROM saures_incident_dev.incident) AS incidents,
      (SELECT count(*)::int FROM saures_incident_dev.audit) AS audits,
      (SELECT count(*)::int FROM saures_incident_dev.notice) AS notices`;
    controls.failNotice = true;
    await assert.rejects(registerSyntheticIncident(store,context,command), /notice failure/);
    assert.deepEqual(await counts(), [{incidents:0,audits:0,notices:0}]);
    controls.failNotice = false;
    await registerSyntheticIncident(store,context,command);
    await assert.rejects(registerSyntheticIncident(store,context,command), /registration conflict/);
    const race = await Promise.allSettled([
      changeSyntheticIncident(store,context,command.id,triage),
      changeSyntheticIncident(store,context,command.id,{...triage,responsePlan:'competing private plan'}),
    ]);
    assert.equal(race.filter(r=>r.status==='fulfilled').length,1);
    assert.match(race.find(r=>r.status==='rejected').reason.message,/version conflict/);
    assert.deepEqual(await counts(),[{incidents:1,audits:2,notices:2}]);
    await db.$executeRaw`UPDATE saures_incident_dev.evidence_acl SET allowed=false WHERE digest=${initial}`;
    assert.deepEqual((await readSyntheticIncident(store,context,command.id)).evidence,[]);
    await assert.rejects(readSyntheticIncident(store,{...context,scope:'foreign'},command.id),/access denied/);
    await db.$executeRaw`UPDATE saures_incident_dev.grant_row SET may_contain=false`;
    const contain={expectedVersion:2,state:'CONTAINED'};
    await assert.rejects(changeSyntheticIncident(store,context,command.id,contain),/access denied/);
    await db.$executeRaw`UPDATE saures_incident_dev.grant_row SET may_contain=true`;
    controls.failNotice=true;
    await assert.rejects(changeSyntheticIncident(store,context,command.id,contain),/notice failure/);
    assert.equal((await readSyntheticIncident(store,context,command.id)).version,2);
    assert.deepEqual(await counts(),[{incidents:1,audits:2,notices:2}]);
    controls.failNotice=false;
    await changeSyntheticIncident(store,context,command.id,contain);
    await db.$executeRaw`UPDATE saures_incident_dev.evidence_acl SET allowed=false WHERE digest=${resultHash}`;
    const resolve={expectedVersion:3,state:'RESOLVED',resolution:'private result',evidenceSha256:resultHash};
    await assert.rejects(changeSyntheticIncident(store,context,command.id,resolve),/evidence access denied/);
    await db.$executeRaw`UPDATE saures_incident_dev.evidence_acl SET allowed=true WHERE digest=${resultHash}`;
    await changeSyntheticIncident(store,context,command.id,resolve);
    await changeSyntheticIncident(store,context,command.id,{expectedVersion:4,state:'REVIEWED'});
    const row=await readSyntheticIncident(store,context,command.id);
    assert.equal(row.version,5);
    assert.deepEqual(row.evidence,[resultHash]);
    const notices=await db.$queryRaw`SELECT body FROM saures_incident_dev.notice ORDER BY version`;
    assert.deepEqual(notices.map(r=>r.body),['OPEN','TRIAGED','CONTAINED','RESOLVED','REVIEWED'].map(state=>({incidentId:command.id,state})));
    const audits=await db.$queryRaw`SELECT body FROM saures_incident_dev.audit ORDER BY version`;
    assert.deepEqual(audits.map(r=>[r.body.fromVersion,r.body.toVersion]),[[0,1],[1,2],[2,3],[3,4],[4,5]]);
    assert(audits.every(r=>r.body.correlationId===context.correlationId));
    assert(!JSON.stringify(audits).includes('private'));
    await db.$executeRaw`UPDATE saures_incident_dev.grant_row SET active=false`;
    await assert.rejects(readSyntheticIncident(store,context,command.id),/access denied/);
    await assert.rejects(changeSyntheticIncident(store,context,command.id,{expectedVersion:5,state:'REVIEWED'}),/access denied/);
    assert.deepEqual(await counts(),[{incidents:1,audits:5,notices:5}]);
  } finally { await db.$disconnect(); }
});
