'use strict';
const assert = require('node:assert/strict');
const { verify, plan, repo, sha, runId, jobId, attempt, once, checkDocker } = require('./one-job.cjs');
const label = 'saures-e0-' + sha;
const origin = { id: 1490004428, full_name: repo, private: true };
function fixture() {
  const run = { id: runId, run_attempt: attempt, status: 'queued', event: 'push',
    head_sha: sha, head_branch: 'dev/frappe-crm', path: '.github/workflows/frappe-checks.yml',
    repository: origin, head_repository: origin };
  const job = { id: jobId, name: 'offline', run_id: runId, run_attempt: attempt, head_sha: sha,
    status: 'queued', labels: [label], runner_id: null };
  return { branch: { commit: { sha } }, runs: { total_count: 1, workflow_runs: [run] },
    jobs: { total_count: 1, jobs: [job] }, runners: {total_count: 0, runners: []} };
}
verify(fixture());
assert.deepEqual(plan(1).labels, [label]);
assert.throws(() => plan(0));
const wrong = [
  x => x.branch.commit.sha = 'changed',
  x => x.runs.total_count = 2,
  x => x.runs.workflow_runs[0].event = 'workflow_dispatch',
  x => x.runs.workflow_runs[0].head_repository = {id: 1497742960},
  x => x.runs.workflow_runs[0].run_attempt++,
  x => x.jobs.jobs[0].run_attempt = 1,
  x => x.jobs.jobs[0].id = 163549178314,
  x => x.runs.workflow_runs[0].head_branch = 'main',
  x => x.runs.workflow_runs[0].head_sha = 'new',
  x => x.jobs.jobs[0].id++,
  x => x.jobs.jobs[0].labels.push('linux'),
  x => x.jobs.jobs[0].runner_id = 123,
  x => x.jobs.jobs[0].status = 'in_progress',
  x => x.runners = { total_count: 1, runners: [{labels: [{name: label}]}] },
  x => x.runners.total_count = 101,
];
for (const mutate of wrong) {
  const input = fixture();
  mutate(input);
  assert.throws(() => verify(input));
}
const network = 'saures-ci-test';
const bridge = {Name: network, Driver:'bridge', Internal:false, Containers:{}};
checkDocker(bridge, network, '');
assert.throws(() => checkDocker({...bridge, Internal:true}, network, ''));
assert.throws(() => checkDocker(bridge, network, 'saures-once-' + jobId));

function simulate(mode) {
  let posts = 0, polls = 0, starts = 0;
  const report = [];
  const call = (path, body) => {
    if (body) {
      posts++;
      assert.equal(path, 'actions/runners/generate-jitconfig');
      if (mode === 'unknown') throw Error('API timed out');
      return { runner: {id: 55, name: body.name, labels: [{name: label}]}, encoded_jit_config: 'testonly' };
    }
    const input = fixture();
    if (path === 'actions/runners?per_page=100') {
      polls++;
      if (mode === 'registered' || (mode === 'delayed' && polls < 3))
        return {total_count:1, runners:[{id:55}]};
      return input.runners;
    }
    if (path === 'actions/runs/' + runId) return {...input.runs.workflow_runs[0],
      status: 'completed', conclusion: mode === 'workflow' ? 'failure' : 'success'};
    assert.equal(path, 'actions/runs/' + runId + '/attempts/' + attempt + '/jobs');
    const job = input.jobs.jobs[0];
    job.status = 'completed';
    job.conclusion = 'success';
    job.runner_id = mode === 'other' ? 77 : 55;
    job.steps = ['Run actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683',
      'Check trace, Compose, regressions and gate refusals'].map(name => ({name, conclusion:'success'}));
    if (mode === 'skipped') job.steps[1].conclusion = 'skipped';
    return input.jobs;
  };
  const launch = () => once(plan(1), () => {
    starts++;
    if (mode === 'docker') throw Error('Docker failed');
  }, call, () => {}, s => report.push(s));
  if (mode === 'pass' || mode === 'delayed') launch();
  else assert.throws(launch);
  assert.equal(posts, 1);
  assert.equal(starts, mode === 'unknown' ? 0 : 1);
  assert.ok(polls > 0 && polls <= 6);
  if (mode === 'delayed') assert.equal(polls, 3);
  assert.ok(!report.join(' ').includes('testonly'));
}
for (const mode of ['pass','delayed','registered','docker','unknown','other','workflow','skipped']) simulate(mode);
console.log('Queue, isolation, JIT and completion checks passed.');
