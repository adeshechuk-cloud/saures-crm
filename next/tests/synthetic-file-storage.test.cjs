const assert = require('node:assert/strict');
const { test } = require('node:test');
const { createHash } = require('node:crypto');
const { readSyntheticFile, verifyStoredFile } = require('../dist/core/synthetic-file-storage.js');

const data = Buffer.from('synthetic versioned file');
const target = {
  id: 'document-1',
  version: 2,
  scope: 'synthetic-a',
  objectKey: 'opaque-object-key',
  storeVersion: 'store-version-2',
  bytes: data.length,
  sha256: createHash('sha256').update(data).digest('hex'),
  detectedType: 'text/plain',
  state: 'available',
};
const request = { id: target.id, version: target.version, scope: target.scope };
const policy = { types: ['text/plain'], maximumBytes: 64 };

test('file access rejects foreign scopes, stale versions and inaccessible state before reading storage', async () => {
  let reads = 0;
  const read = async () => { reads++; return data; };
  for (const [manifest, req] of [
    [target, { ...request, scope: 'synthetic-b' }],
    [target, { ...request, id: 'different-document' }],
    [target, { ...request, version: 1 }],
    [{ ...target, state: 'quarantine' }, request],
    [{ ...target, state: 'deleted' }, request],
    [{ ...target, detectedType: 'text/html' }, request],
  ]) {
    await assert.rejects(readSyntheticFile(manifest, req, policy, read), /^Error: File unavailable$/);
  }
  assert.equal(reads, 0);
});

test('file access reads the immutable storage version with an exact bound', async () => {
  const stored = Buffer.from(data);
  const result = await readSyntheticFile(target, request, policy, async (...args) => {
    assert.deepEqual(args, ['opaque-object-key', 'store-version-2', data.length]);
    return stored;
  });
  stored.fill(0);
  assert.deepEqual(result, data);
});

test('restore inspection refuses truncated or altered bytes and malformed manifests', async () => {
  await assert.rejects(verifyStoredFile(target, 64, async () => data.subarray(1)), /length/);
  await assert.rejects(verifyStoredFile(target, 64, async () => Buffer.alloc(data.length)), /checksum/);
  await assert.rejects(verifyStoredFile(target, 64, async () => Buffer.concat([data, data])), /length/);
  await assert.rejects(verifyStoredFile({ ...target, sha256: 'invalid' }, 64, async () => data), /manifest/);
  await assert.rejects(verifyStoredFile(target, data.length - 1, async () => data), /manifest/);
  await assert.rejects(verifyStoredFile({ ...target, storeVersion: '' }, 64, async () => data), /manifest/);
  assert.deepEqual(await verifyStoredFile({ ...target, state: 'quarantine' }, 64, async () => data), data);
});

const { validateSyntheticUpload, issueSyntheticFileLink, readSyntheticFileLink } =
  require('../dist/core/synthetic-file-storage.js');

test('synthetic upload accepts only bounded UTF-8 text with a content checksum', () => {
  assert.deepEqual(validateSyntheticUpload(data, 'text/plain', 64), {
    bytes: data.length, sha256: target.sha256, detectedType: 'text/plain',
  });
  assert.throws(() => validateSyntheticUpload(data, 'image/png', 64), /type/);
  assert.throws(() => validateSyntheticUpload(Buffer.from('<script>'), 'text/plain', 64), /type/);
  assert.throws(() => validateSyntheticUpload(Buffer.from([0xff]), 'text/plain', 64));
  assert.throws(() => validateSyntheticUpload(data, 'text/plain', 1), /size/);
});

test('signed access is scoped to a current owner, one version and expiry', async () => {
  const file = {...target, id: 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee', objectKey: 'a'.repeat(32)};
  const key = Buffer.alloc(32, 7);
  let available = true;
  let object = file;
  let reads = 0;
  const acl = async (actor, id, version) =>
    available && actor === '1' && id === file.id && version === file.version ? object : null;
  const read = async () => { reads++; return data; };
  const link = await issueSyntheticFileLink(key, '1', file.id, file.version, 100, 30, acl);
  const receive = (token, actor, now) => readSyntheticFileLink(key, token, actor, now, acl, policy, read);
  await assert.rejects(issueSyntheticFileLink(key, '2', file.id, file.version, 100, 30, acl), /unavailable/);
  await assert.rejects(issueSyntheticFileLink(key, '1', '../outside', file.version, 100, 30, acl), /unavailable/);
  await assert.rejects(receive(link, '2', 103), /unavailable/);
  await assert.rejects(receive(link, '1', 130), /unavailable/);
  await assert.rejects(receive(link.slice(0, -4) + 'aaaa', '1', 103), /unavailable/);
  available = false;
  await assert.rejects(receive(link, '1', 103), /unavailable/);
  available = true;
  object = {...file, objectKey: '../outside'};
  await assert.rejects(receive(link, '1', 103), /unavailable/);
  object = {...file, state: 'quarantine'};
  await assert.rejects(receive(link, '1', 103), /unavailable/);
  assert.equal(reads, 0);
  object = file;
  assert.deepEqual(await receive(link, '1', 103), data);
  assert.equal(reads, 1);
});
