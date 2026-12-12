/** Exercise the real Database.onModuleInit boundary on the physical restore copy. */
const assert = require('node:assert/strict');
const { Database } = require('../dist/api/apps/api/src/db');

async function main() {
  const socket = process.argv[2];
  assert.match(socket, /^\//);
  // The synthetic runtime configuration policy stays enabled. This test client
  // connects over the rehearsal's private PostgreSQL Unix socket.
  const approved = 'postgresql://saures_demo:local-fixture@127.0.0.1:55432/saures_demo?schema=saures_pilot';
  process.env.DATABASE_URL = approved;
  process.env.SAURES_PILOT_DEMO = '1';
  process.env.SAURES_SYNTHETIC_AUTH_REQUIRE_FENCE = '1';
  const url = new URL(approved);
  url.port = '5432';
  url.searchParams.set('host', socket);
  const db = new Database({ datasourceUrl: url.href });
  try {
    await assert.rejects(() => db.onModuleInit(), { message: 'Synthetic Auth restore quarantine is unresolved' });
  } finally {
    await db.$disconnect();
  }
}

main().catch(() => {
  console.error('Auth PITR: NestJS database startup did not produce the expected fail-closed error');
  process.exitCode = 1;
});
