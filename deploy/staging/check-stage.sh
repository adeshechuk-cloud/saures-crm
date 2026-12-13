#!/bin/sh
# Synthetic B01 checks. No container, database or credentials leave this host.
set -eu
cd "$(dirname "$0")"
: "${SAURES_STAGE_SECRETS:?Set stage secret directory}"
port=${SAURES_STAGE_PORT:-18443}
compose() { docker compose -f compose.yaml "$@"; }
web() {
  curl --noproxy '*' --silent --show-error --max-time 8 \
    --cacert "$SAURES_STAGE_SECRETS/tls-cert.pem" \
    --resolve "stage.saures.invalid:$port:127.0.0.1" "$@"
}
url="https://stage.saures.invalid:$port"
web --fail --retry 5 --retry-connrefused --retry-delay 1 "$url/api/v1/ready" | python3 -c 'import json,sys; assert json.load(sys.stdin)=={"ok":True}'
web --fail "$url/" | python3 -c 'import sys; assert "<html" in sys.stdin.read().lower()'
for route in /api/v1/docs /api/v1/docs/swagger-ui.css /api/v1/openapi.json; do
  [ "$(web -o /dev/null -w '%{http_code}' "$url$route")" = 404 ]
done
[ "$(web -o /dev/null -w '%{http_code}' "$url/api/pilot/clients")" = 401 ]
[ "$(web -H "Origin: $url" -o /dev/null -w '%{http_code}' "$url/api/pilot/clients")" = 401 ]
[ "$(web -H "Origin: https://untrusted.invalid" -o /dev/null -w '%{http_code}' "$url/api/pilot/clients")" = 403 ]
stage_token=$(python3 -c 'import json, pathlib, sys; print(json.dumps({"login":"admin","password":pathlib.Path(sys.argv[1]).read_text().strip()}))' "$SAURES_STAGE_SECRETS/demo-admin" |
  web --fail -H "Origin: $url" -H 'Content-Type: application/json' --data-binary @- "$url/api/pilot/auth/login" |
  python3 -c 'import json,sys; reply=json.load(sys.stdin); assert reply["user"]["role"]=="admin" and reply["token"]; print(reply["token"])')
for protocol in tls1_2 tls1_3; do
  timeout 8 openssl s_client -"$protocol" -connect "127.0.0.1:$port" \
    -servername stage.saures.invalid -verify_hostname stage.saures.invalid -verify_return_error \
    -CAfile "$SAURES_STAGE_SECRETS/tls-cert.pem" </dev/null >/dev/null
done
if timeout 8 openssl s_client -tls1_1 -cipher DEFAULT:@SECLEVEL=0 \
  -connect "127.0.0.1:$port" </dev/null >/dev/null 2>&1; then exit 1; fi

[ -z "$(compose ps --format json db | python3 -c 'import json,sys; print([p for p in (json.loads(s) for s in sys.stdin) if p.get("Publishers")] or "")')" ]
api="$(compose ps -q api)"
for network in $(docker inspect -f '{{range $key, $value := .NetworkSettings.Networks}}{{$key}} {{end}}' "$api"); do
  [ "$(docker network inspect -f '{{.Internal}}' "$network")" = true ]
done
[ "$(docker inspect -f '{{len .NetworkSettings.Networks}}' "$api")" = 2 ]
if compose exec -T db bash -ec 'timeout 2 bash -c "</dev/tcp/172.30.241.3/8443"'; then
  printf '%s\n' 'TLS unexpectedly reachable from data network' >&2
  exit 1
fi
compose exec -T -e SAURES_STAGE_HOST_GUARD_TEST="${SAURES_STAGE_HOST_GUARD_TEST:-0}" api node - <<'NODE'
const fs = require('node:fs');
const net = require('node:net');
const dns = require('node:dns').promises;

function assertUnreachable(host, port, errors) {
  return new Promise((resolve, reject) => {
    const socket = net.connect(port, host);
    socket.setTimeout(1200, () => socket.destroy(Object.assign(new Error('Probe timed out'), {code: 'ETIMEDOUT'})));
    socket.once('error', error => {
      if (errors.includes(error.code)) resolve();
      else reject(new Error(`Unexpected network result at ${host}:${port}: ${error.code}`));
    });
    socket.once('connect', () => {
      socket.destroy();
      reject(new Error(`Unexpected connection to ${host}:${port}`));
    });
  });
}
async function check() {
  const routeTable = fs.readFileSync('/proc/net/route', 'utf8');
  if (routeTable.split('\n').slice(1).some(line => line.split(/\s+/)[1] === '00000000')) {
    throw new Error('IPv4 default route present');
  }
  const ipv6Routes = fs.readFileSync('/proc/net/ipv6_route', 'utf8');
  if (ipv6Routes.split('\n').some(line => /^0{32} 00 /.test(line) && !line.trim().endsWith(' lo'))) {
    throw new Error('IPv6 default route present');
  }
  // Existing public DNS canary, no outbound HTTP or provider contact.
  const resolver = new dns.Resolver({timeout: 1000, tries: 1});
  try {
    await resolver.resolve4('example.com.');
    throw new Error('Public DNS unexpectedly available');
  } catch (error) {
    if (!['ETIMEOUT', 'EREFUSED', 'ESERVFAIL', 'ENOTFOUND', 'ECONNREFUSED'].includes(error.code)) throw error;
  }
  if (fs.existsSync('/var/run/docker.sock') || fs.existsSync('/run/docker.sock')) {
    throw new Error('Docker socket mounted');
  }
  if (Object.keys(process.env).some(key => /^(?:https?_proxy|all_proxy|node_use_env_proxy)$/i.test(key))) {
    throw new Error('Proxy transport configured');
  }
  const unreachable = ['ENETUNREACH', 'EHOSTUNREACH', 'EACCES', 'EPERM'];
  await Promise.all([
    assertUnreachable('192.0.2.10', 443, unreachable),
    assertUnreachable('2001:db8::10', 443, unreachable),
    assertUnreachable('192.0.2.11', 3128, unreachable),
    assertUnreachable('172.30.242.2', 8790, ['ECONNREFUSED']),
  ]);
  if (process.env.SAURES_STAGE_HOST_GUARD_TEST === '1') {
    await assertUnreachable('172.30.242.1', 18880, [...unreachable, 'ETIMEDOUT']);
  }
  const http = require('node:http');
  const server = http.createServer((_, reply) => reply.writeHead(302, {Location: 'http://192.0.2.12/'}).end());
  try {
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const url = `http://127.0.0.1:${server.address().port}/`;
    const first = await fetch(url, {redirect: 'manual'});
    if (first.status !== 302) throw new Error('Synthetic redirect not reached');
    try {
      const followed = await fetch(url, {signal: AbortSignal.timeout(1800)});
      await followed.body?.cancel();
      throw new Error('Unexpected routable redirect');
    } catch (error) {
      if (!unreachable.includes(error.cause?.code)) throw error;
    }
  } finally {
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  }
}
check().catch(error => { console.error(error.message); process.exitCode = 1; });
NODE
compose exec -T db psql -X -v ON_ERROR_STOP=1 -U saures_stage_admin -d saures_demo <<'SQL'
DO $verify$
BEGIN
 IF has_database_privilege('saures_demo', 'saures_demo', 'CREATE,TEMPORARY')
    OR has_schema_privilege('saures_demo', 'saures_pilot', 'CREATE')
    OR has_table_privilege('saures_demo', 'saures_pilot.meta', 'UPDATE')
    OR NOT has_column_privilege('saures_demo', 'saures_pilot.users', 'active', 'UPDATE')
    OR has_column_privilege('saures_demo', 'saures_pilot.users', 'role', 'UPDATE')
    OR has_table_privilege('saures_demo', 'saures_pilot.users', 'UPDATE')
    OR has_table_privilege('saures_demo', 'saures_pilot.pilot_audit', 'DELETE,UPDATE')
    OR pg_has_role('saures_demo', 'saures_stage_owner', 'MEMBER')
    OR NOT pg_has_role('saures_stage_migrator', 'saures_stage_owner', 'MEMBER')
    OR has_schema_privilege('saures_stage_backup', 'saures_pilot', 'USAGE')
    OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'saures_stage_backup' AND rolreplication)
    OR NOT EXISTS (
      SELECT 1 FROM pg_namespace n JOIN pg_roles r ON r.oid=n.nspowner
      WHERE n.nspname='saures_pilot' AND r.rolname='saures_stage_owner'
    ) THEN RAISE EXCEPTION 'Unexpected staging role privileges';
 END IF;
END
$verify$;
SQL
if compose exec -T db psql -X -v ON_ERROR_STOP=1 -U saures_stage_admin -d saures_demo >/dev/null 2>&1 <<'SQL'
BEGIN;
SET LOCAL ROLE saures_demo;
CREATE TABLE saures_pilot.stage_ddl_probe(id integer);
ROLLBACK;
SQL
then exit 1; fi
# Probe the policy directly using name-only synthetic inputs, without booting another API.
compose exec -T api node - <<'NODE'
const { assertRuntimePolicy } = require('./dist/api/packages/core/runtime-policy.js');
const assert = require('node:assert/strict');
for (const key of ['OPENAI_API_KEY', 'CHATGPT_TOKEN', 'AZURE_OPENAI_ENDPOINT', 'N8N_URL', 'GENERIC_HTTP_URL', 'SAURES_OLLAMA_ENABLED']) {
  assert.throws(() => assertRuntimePolicy({[key]: 'stage-probe'}));
}
NODE
if [ "${SAURES_STAGE_CORE_WORKER:-0}" = 1 ]; then
  sh ./check-core-worker.sh
  [ "$(web -o /dev/null -w '%{http_code}' "$url/api/v1/admin/core")" = 401 ]
  printf 'Authorization: Bearer %s\n' "$stage_token" |
    web --fail -H @- "$url/api/v1/admin/core" |
    python3 -c 'import json,sys; r=json.load(sys.stdin); assert r["queue"]["state"]=="polling" and any(v["state"]=="done" and v["events"]>=1 for v in r["queue"]["counts"]); assert r["featureFlags"]["externalDispatch"] is False; assert r["monitoring"]["postgres"]["connections"] > 0 and r["monitoring"]["process"]["rssBytes"] > 0 and r["monitoring"]["http"]["routes"]'
fi
printf '%s\n' 'Closed staging TLS, React, API, Swagger, PostgreSQL ACL and egress checks passed'
