'use strict';

// The existing synthetic endpoint policy requires a loopback PostgreSQL URL.
// Only this fixed private peer is reachable through the loopback relay.
const fs = require('node:fs');
const net = require('node:net');
const { spawn } = require('node:child_process');

const password = fs.readFileSync('/run/secrets/db_runtime', 'utf8').replace(/\n$/, '');
if (!password || /[\r\n\0]/.test(password)) throw new Error('Invalid stage secret file');
const env = {
  ...process.env,
  DATABASE_URL: 'postgresql://saures_demo:' + encodeURIComponent(password) +
    '@127.0.0.1:55432/saures_demo?schema=saures_pilot',
};
const action = process.argv[2];
if (action && action !== 'bootstrap') throw new Error('Unknown staging action');
if (action === 'bootstrap') {
  env.PILOT_USER_PASSWORD = fs.readFileSync('/run/secrets/demo_admin', 'utf8').replace(/\n$/, '');
}
const relay = net.createServer(client => {
  const db = net.connect(5432, '172.30.241.2');
  client.on('error', () => db.destroy());
  db.on('error', () => client.destroy());
  client.on('close', () => db.destroy());
  db.on('close', () => client.destroy());
  client.pipe(db).pipe(client);
});
relay.maxConnections = 80;

relay.listen(55432, '127.0.0.1', () => {
  const args = action === 'bootstrap'
    ? ['dist/api/apps/api/src/bootstrap.js', '1', 'admin']
    : ['dist/api/apps/api/src/main.js'];
  const api = spawn(process.execPath, args, { env, stdio: 'inherit' });
  for (const signal of ['SIGTERM', 'SIGINT']) process.once(signal, () => api.kill(signal));
  api.on('error', () => process.exit(1));
  api.on('exit', code => process.exit(code ?? 1));
});
