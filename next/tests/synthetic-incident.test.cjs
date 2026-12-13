const assert = require('node:assert/strict');
const { test } = require('node:test');
const { transitionSyntheticIncident } = require('../dist/core/synthetic-incident.js');

const opened = {
  id: 'synthetic-incident', scope: 'synthetic-security', state: 'OPEN', version: 1,
  evidence: [], responsePlan: null, resolution: null,
};
const responder = { actorId: 'operator', scope: opened.scope, mayRespond: true, mayContain: true };
const digest = 'a'.repeat(64);
const triage = { expectedVersion: 1, state: 'TRIAGED', responsePlan: 'synthetic internal plan' };

test('incident lifecycle requires a plan and evidence and emits only an ID and state', () => {
  const triaged = transitionSyntheticIncident(opened, responder, triage);
  assert.deepEqual(triaged.notice, { incidentId: opened.id, state: 'TRIAGED' });
  const contained = transitionSyntheticIncident(triaged.incident, responder, {
    expectedVersion: 2, state: 'CONTAINED', evidenceSha256: digest,
  });
  assert.throws(() => transitionSyntheticIncident(contained.incident, responder, {
    expectedVersion: 3, state: 'RESOLVED', resolution: 'synthetic outcome',
  }), /result and evidence/);
  const resolved = transitionSyntheticIncident(contained.incident, responder, {
    expectedVersion: 3, state: 'RESOLVED', resolution: 'synthetic outcome', evidenceSha256: digest,
  });
  assert.deepEqual(resolved.notice, { incidentId: opened.id, state: 'RESOLVED' });
  assert.deepEqual(resolved.incident.evidence, [digest]);
  assert.throws(() => transitionSyntheticIncident(resolved.incident, responder, {
    expectedVersion: 4, state: 'REVIEWED', resolution: 'overwrite',
  }), /immutable/);
  assert.equal(transitionSyntheticIncident(resolved.incident, responder, {
    expectedVersion: 4, state: 'REVIEWED',
  }).incident.version, 5);
  assert.equal(opened.state, 'OPEN');
});

test('incident transitions reject foreign scope, unauthorized containment and stale versions', () => {
  for (const authorization of [null, { ...responder, scope: 'foreign' }, { ...responder, mayRespond: false }]) {
    assert.throws(() => transitionSyntheticIncident(opened, authorization, triage), /denied/);
  }
  assert.throws(() => transitionSyntheticIncident(opened, responder, {
    ...triage, evidenceSha256: 'invalid',
  }), /digest/);
  assert.throws(() => transitionSyntheticIncident(opened, responder, {
    ...triage, responsePlan: ' ',
  }), /plan required/);
  assert.throws(() => transitionSyntheticIncident(opened, responder, {
    ...triage, state: 'REVIEWED',
  }), /transition/);
  const { incident } = transitionSyntheticIncident(opened, responder, triage);
  assert.throws(() => transitionSyntheticIncident(incident, responder, triage), /version/);
  assert.throws(() => transitionSyntheticIncident(incident, { ...responder, mayContain: false }, {
    expectedVersion: 2, state: 'CONTAINED',
  }), /denied/);
});
