const assert = require('node:assert/strict');
const { test } = require('node:test');
const { EventEmitter } = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const ts = require('typescript');

const work = fs.mkdtempSync(path.join(os.tmpdir(), 'saures-request-evidence-'));
let evidence;
try {
  const source = fs.readFileSync(path.join(__dirname, '../apps/api/src/request-evidence.ts'), 'utf8');
  const output = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
    reportDiagnostics: true,
  });
  assert.deepEqual(output.diagnostics, []);
  fs.writeFileSync(path.join(work, 'request-evidence.js'), output.outputText);
  evidence = require(path.join(work, 'request-evidence.js'));
} finally {
  fs.rmSync(work, { recursive: true, force: true });
}

function response() {
  const result = new EventEmitter();
  result.statusCode = 200;
  result.headers = {};
  result.setHeader = (key, value) => { result.headers[key] = value; };
  return result;
}

test('client request ID is ignored and correlation closes with the response', async () => {
  const clientRequestId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
  const request = {
    method: 'GET',
    url: '/api/v1/ready',
    headers: {'x-request-id': clientRequestId},
    route: {path: '/api/v1/ready'},
  };
  const reply = response();
  let activeRequestId;
  let afterClose;

  evidence.requestEvidence(request, reply, () => {
    activeRequestId = evidence.currentRequestCorrelationId();
    afterClose = new Promise(resolve => {
      setImmediate(() => resolve(evidence.currentRequestCorrelationId()));
    });
  });

  const responseRequestId = reply.headers['X-Request-Id'];
  assert.match(responseRequestId, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
  assert.equal(activeRequestId, responseRequestId);
  assert.notEqual(activeRequestId, clientRequestId);

  reply.emit('close');
  assert.equal(await afterClose, undefined);
});

test('HTTP traces redact request URLs and error text and remain bounded', async () => {
  const oldLog = process.env.SAURES_PILOT_HTTP_LOG;
  process.env.SAURES_PILOT_HTTP_LOG = '1';
  const output = [];
  const write = process.stdout.write;
  process.stdout.write = chunk => { output.push(String(chunk)); return true; };
  try {
    for (let index = 0; index < evidence.RECENT_TRACE_LIMIT + 1; index++) {
      const request = { method: 'GET', url: '/api/v1/ready?token=SYNTHETIC_SECRET',
        route: { path: '/api/v1/ready' } };
      const reply = response();
      let databaseOperation;
      evidence.requestEvidence(request, reply, () => {
        databaseOperation = evidence.traceDatabaseOperation(async () => {
          throw Error('SYNTHETIC_SECRET');
        });
      });
      await assert.rejects(databaseOperation, /SYNTHETIC_SECRET/);
      reply.emit('finish');
    }
  } finally {
    process.stdout.write = write;
    if (oldLog === undefined) delete process.env.SAURES_PILOT_HTTP_LOG;
    else process.env.SAURES_PILOT_HTTP_LOG = oldLog;
  }

  const traces = evidence.requestTraces();
  assert.equal(traces.recent.length, evidence.RECENT_TRACE_LIMIT);
  assert.equal(traces.recent[0].database.errors, 1);
  assert.equal(traces.recent[0].route, '/api/v1/ready');
  assert(!JSON.stringify(traces).includes('SYNTHETIC_SECRET'));
  assert(!output.join('').includes('SYNTHETIC_SECRET'));
  assert(!output.join('').includes('?token='));
  traces.recent[0].database.errors = 99;
  assert.equal(evidence.requestTraces().recent[0].database.errors, 1);
});
