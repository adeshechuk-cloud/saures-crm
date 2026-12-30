'use strict';
// A single GitHub Actions job. Registration is opt-in and confined to a trusted Linux host.
const { spawnSync } = require('node:child_process');
const repo = 'adeshechuk-cloud/saures-crm';
const sha = 'f55e0f22dd7a119bda2e2d2548338e1f481762e6';
const runId = 52833579662, jobId = 163602172643, attempt = 2;
const label = 'saures-e0-' + sha;
const name = 'saures-once-' + jobId;
function need(ok, message) { if (!ok) throw new Error(message); }

const jobsPath = 'actions/runs/' + runId + '/attempts/' + attempt + '/jobs';
const inventory = 'actions/runners?per_page=100';
function correctRun(r) {
  return r.id === runId && r.run_attempt === attempt && r.event === 'push' &&
    r.head_branch === 'dev/frappe-crm' && r.head_sha === sha &&
    r.path === '.github/workflows/frappe-checks.yml' &&
    [r.repository, r.head_repository].every(x => x.id === 1490004428 && x.full_name === repo && x.private === true);
}
function correctJob(page) {
  const j = page.jobs[0];
  return page.total_count === 1 && page.jobs.length === 1 && j.name === 'offline' &&
    j.id === jobId && j.run_id === runId && j.run_attempt === attempt && j.head_sha === sha &&
    j.labels.length === 1 && j.labels[0] === label;
}
function verify({branch, runs, jobs, runners}) {
  const r = runs.workflow_runs[0], j = jobs.jobs[0];
  need(branch.commit.sha === sha && runs.total_count === 1 && runs.workflow_runs.length === 1 &&
    correctRun(r) && r.status === 'queued', 'Unexpected branch or run');
  need(correctJob(jobs) && j.status === 'queued' && j.runner_id === null,
    'Job is stale, assigned or has unexpected labels');
  need(runners.total_count === runners.runners.length &&
    !runners.runners.some(x => x.name === name || x.labels.some(l => l.name.toLowerCase() === label)),
    'Incomplete runner inventory or matching runner already exists');
}
function plan(group) {
  need(Number.isSafeInteger(group) && group > 0, 'Confirm the runner group ID');
  return {name, runner_group_id: group, labels: [label], work_folder: '_work'};
}
module.exports = {verify, plan, repo, sha, runId, jobId, attempt, once, checkDocker};

// Never relay raw subprocess streams or error objects to logs.
function exec(tool, args, input, runner = false) {
  const p = spawnSync(tool, args, {input, encoding: 'utf8', timeout: runner ? 780000 : 45000,
    maxBuffer: 8 * 1024 * 1024, stdio: ['pipe', runner ? 'ignore' : 'pipe', 'ignore']});
  need(!p.error && p.status === 0, tool + ' failed. Check the job and registration before retrying.');
  return p.stdout;
}
function api(path, body) {
  const args = ['api', '--hostname', 'github.com', 'repos/' + repo + '/' + path];
  if (body) args.push('--method', 'POST', '--input', '-');
  const raw = exec('gh', args, body ? JSON.stringify(body) : undefined);
  try { return JSON.parse(raw); } catch { throw new Error('Invalid API response'); }
}
function queue() {
  const branch = api('branches/dev/frappe-crm');
  const runners = api(inventory);
  const runs = api('actions/runs?head_sha=' + sha);
  const jobs = api(jobsPath);
  verify({branch, runs, jobs, runners});
}

function checkDocker(net, network, existing) {
  need(net.Name === network && net.Driver === 'bridge' && net.Internal === false &&
    net.Containers && !Object.keys(net.Containers).length, 'Expected empty dedicated bridge with approved egress');
  need(!existing.trim(), 'Runner container name already in use');
}

function confirmed(run, page, id) {
  if (!correctRun(run) || run.status !== 'completed' || run.conclusion !== 'success' || !correctJob(page)) return false;
  const job = page.jobs[0];
  const required = ['Run actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683',
    'Check trace, Compose, regressions and gate refusals'];
  return job.runner_id === id && job.status === 'completed' && job.conclusion === 'success' &&
    required.every(name => {
      const steps = job.steps.filter(s => s.name === name);
      return steps.length === 1 && steps[0].conclusion === 'success';
    });
}

// Never retry a registration, even when the response was lost. Poll only read endpoints.
function once(request, start, call = api, pause = () => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,5000),
              report = console.log) {
  let id, returned = false;
  try {
    const ticket = call('actions/runners/generate-jitconfig', request);
    const runner = ticket.runner;
    need(runner && Number.isSafeInteger(runner.id) && runner.id > 0 && runner.name === name,
      'Unconfirmed runner identity');
    id = runner.id;
    report('One-job runner ID ' + id);
    need(runner.labels.length === 1 && runner.labels[0].name === label &&
      typeof ticket.encoded_jit_config === 'string' && /^[a-zA-Z0-9+/=_-]+$/.test(ticket.encoded_jit_config),
      'Unexpected JIT scope. Inspect registration before continuing.');
    start(ticket.encoded_jit_config);
    returned = true;
  } finally {
    let absent = false, success = false;
    for (let i = 0; i < 6; i++) {
      if (i) pause();
      absent = success = false;
      try {
        const list = call(inventory);
        absent = list.total_count === list.runners.length &&
          !list.runners.some(x => x.id === id || x.name === name);
      } catch { /* Missing inventory cannot confirm deregistration. */ }
      try {
        const run = call('actions/runs/' + runId);
        const jobs = call(jobsPath);
        success = Boolean(id) && confirmed(run, jobs, id);
      } catch { /* Keep the result unconfirmed. */ }
      if (absent && (success || !returned)) break;
    }
    report(absent ? 'Runner absent from repository inventory.' : 'Check registration manually. Do not retry POST.');
    report(success ? 'Run, job and required steps succeeded.' : 'CI result not confirmed.');
    if (returned) need(absent && success, 'Review run and runner state before continuing.');
  }
}

function main() {
  need(process.platform === 'linux' && process.getuid() !== 0, 'Use an unprivileged user on a trusted Linux host');
  const mode = process.argv[2] || '--check';
  need(['--check','--run'].includes(mode) && process.argv.length <= 3, 'Expected --check or --run');
  const {SAURES_RUNNER_IMAGE: image, SAURES_RUNNER_NETWORK: network, SAURES_RUNNER_GROUP: group} = process.env;
  need(!process.env.DOCKER_HOST && !process.env.DOCKER_CONTEXT &&
    exec('docker', ['context','inspect','--format','{{.Endpoints.docker.Host}}']).trim().startsWith('unix:///'),
    'Expected a local Linux Docker socket on the approved host');
  need(/^sha256:[a-f0-9]{64}$/.test(image) && /^saures-ci-[a-zA-Z0-9_-]+$/.test(network), 'Review image ID and isolated network');
  const request = plan(Number(group));
  const [img] = JSON.parse(exec('docker', ['image','inspect',image]));
  need(img.Id === image && img.Os === 'linux' && img.Architecture === 'amd64' &&
    !Object.keys(img.Config.Volumes || {}).length, 'Unexpected image or volumes');
  const [net] = JSON.parse(exec('docker', ['network','inspect',network]));
  checkDocker(net, network, exec('docker', ['ps','-a','--filter','name=^/' + name + '$','--format','{{.Names}}']));
  const opts = ['run','--rm','--pull=never','--cap-drop=ALL','--security-opt=no-new-privileges',
    '--no-healthcheck','--user','runner','--workdir','/home/runner','--entrypoint','/bin/bash'];
  const deps = 'set -eu; test "$(id -u)" != 0; test -x ./run.sh; test -w .; test ! -e /var/run/docker.sock; ' +
    'git --version; command -v cmp; command -v timeout; command -v curl; docker compose version; ' +
    'echo "services: {probe: {image: unused}}" | docker compose --env-file /dev/null -p test -f - config --format json >/dev/null; ' +
    'python -I -c "import sys,openpyxl,et_xmlfile; assert sys.version_info[:2]==(3,12) and openpyxl.__version__==\'3.1.5\' and et_xmlfile.__version__==\'2.0.0\'"';
  exec('docker', [...opts,'--network','none',image,'-c',deps]);
  exec('docker', [...opts,'--network',network,image,'-c',
    'curl --fail --silent --max-time 12 https://api.github.com/ >/dev/null && ' +
    'curl --fail --silent --max-time 12 https://github.com/ >/dev/null']);
  queue();
  console.log('Preflight passed for job', jobId);
  if (mode === '--check') return;

  // The host retains GitHub administration access. Only the single-use JIT config enters stdin.
  const start = 'set -eu; IFS= read -r config; exec timeout --kill-after=20s 12m ./run.sh --jitconfig "$config"';
  once(request, config => exec('docker', [...opts,'--init','--name',name,'--network',network,'-i',image,'-c',start],
    config + '\n', true));
  console.log('CI completed. Logs, evidence and independent review remain mandatory for G-E1.');
}
if (require.main === module) {
  try { main(); }
  catch (err) {
    console.error('Stopped. Check the current run, isolated container and runner registration.');
    if (err.constructor === Error && !err.code) console.error(err.message);
    process.exitCode = 1;
  }
}
