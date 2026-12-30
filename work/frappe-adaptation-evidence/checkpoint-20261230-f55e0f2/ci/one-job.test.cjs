'use strict';
const assert = require('node:assert/strict');
const { verify, plan, repo, sha, runId, jobId } = require('./one-job.cjs');
const label = 'saures-e0-' + sha;
const origin = { id: 1490004428, full_name: repo, private: true };
function fixture() {
  const run = { id: runId, run_attempt: 1, status: 'queued', event: 'push',
    head_sha: sha, head_branch: 'dev/frappe-crm', path: '.github/workflows/frappe-checks.yml',
    repository: origin, head_repository: origin };
  const job = { id: jobId, name: 'offline', run_id: runId, run_attempt: 1, head_sha: sha,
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
console.log('Queue and scope checks passed.');
