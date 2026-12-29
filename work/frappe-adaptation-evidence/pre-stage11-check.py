"""Offline cross-check for the published dossier. Does not grant a gate or replace live CI checks."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile
import sys

if not __debug__:
    raise SystemExit("Enable assertions")
root = Path(__file__).resolve().parent
if sys.argv[1:] not in ([], ["--remediation"], ["--security2"], ["--security3"], ["--storage"], ["--runtime"]):
    raise SystemExit("Expected --remediation, --security2, --security3, --storage, --runtime or no argument")
current = bool(sys.argv[1:])
runtime = sys.argv[1:] == ["--runtime"]
integrated = runtime or sys.argv[1:] == ["--storage"]
final = integrated or sys.argv[1:] == ["--security3"]
security2 = final or sys.argv[1:] == ["--security2"]
base = root / ('e1-c6ed018' if current else 'e1-8478ddd')
if security2:
    base = root / ('e1-af77e5c' if final else 'e1-eb268f1')
if integrated:
    base = root / ("e1-bb8bfde" if runtime else "e1-1d50f4a")

def read(name):
    return json.loads((base / name).read_bytes())

def git(*args):
    return subprocess.check_output(['git', *args], cwd=root).decode().strip()

def rows(file):
    with (base / file).open() as src:
        return list(csv.reader(src, delimiter='\t'))[1:]

def matrix(text):
    data = [s.split('|') for s in text.splitlines() if s.startswith('| ') and not s.startswith('| ID ')]
    result = {r[1].strip():r[3].strip() for r in data}
    assert len(result) == len(data) == 100
    return result

def checksums(folder):
    files = {}
    for line in (folder / "checksums.sha256").read_text().splitlines():
        sha, name = line.split("  ")
        assert Path(name).name == name and name not in files
        assert hashlib.sha256((folder / name).read_bytes()).hexdigest() == sha
        files[name] = sha
    assert set(files) == {p.name for p in folder.iterdir() if p.name != 'checksums.sha256' and not p.name.startswith('.')}
    return files

files = checksums(base)
ci = read('github.json')
revision = "c6ed0189585bcf7cb626612a251f726399029e7a" if current else "8478ddd53b781b75c9901411693ab2ad41afa349"
expected_run = 52460050428 if current else 52389026664
if runtime:
    revision = "bb8bfdead20c1606b5a89d7da7b83ab4e96a36c7"
    expected_run = 52487462116
    assert ci["job_id"] == 162376956989
elif integrated:
    revision = "1d50f4abd8b5e764dbc1a6fc37c34aead21402c5"
    expected_run = 52479625224
    assert ci["job_id"] == 162350700684
elif final:
    revision = "af77e5cb3574cb1899a4696c358f8b0d2522eb10"
    expected_run = 52473426117
    assert ci["job_id"] == 162330320844
elif security2:
    revision = "eb268f1cb0815d12defc8687d7cb0da1fa925f3c"
    expected_run = 52470049994
    assert ci["job_id"] == 162319251726
assert ci["revision"] == revision and git('rev-parse',revision+'^{tree}') == ci['tree']
assert ci['run_id'] == expected_run and ci['attempt'] == 1
assert set(ci["sha256"]) == {"frappe-candidate.json", "frappe-e1-plan.json", "frappe-environment.json", "frappe-offline.zip"}
for name, digest in ci['sha256'].items():
    assert files[name] == digest
with zipfile.ZipFile(base/'frappe-offline.zip') as archive:
    assert sorted(archive.namelist()) == ['frappe-candidate.json','frappe-environment.json']
    for name in archive.namelist():
        assert archive.read(name) == (base / name).read_bytes()
for name in ('build.json','plan.json','frappe-candidate.json','frappe-environment.json','frappe-e1-plan.json'):
    entry = read(name)
    assert entry['revision'] == revision and entry['tree'] == ci['tree']
build = read('build.json')
assert dict(read('frappe-candidate.json'), inputs_sha256=build['inputs_sha256'],
            local_build=build['local_build']) == build
def blob(name):
    return subprocess.check_output(['git','show',revision+':'+name], cwd=root)

for key, digest in build['controls_sha256'].items():
    assert hashlib.sha256(blob(key)).hexdigest() == digest, key
prefix = 'SAURES-CRM-frappe/'
inputs = build['inputs_sha256']
assert len(inputs) == ((183 if current else 163) + 2 * security2 + 3 * runtime)
locked = {}
for name in ['messenger','decoder'] + (['renderer'] if runtime else []):
    for line in blob(prefix+'infra/'+name+'.lock').decode().splitlines():
        spec, digest = line.split(' --hash=sha256:')
        tag = 'cp314-cp314-manylinux_2_28_x86_64' if name == 'renderer' else 'py3-none-any'
        wheel = spec.replace('-','_').replace('==','-') + '-' + tag + '.whl'
        locked['infra/vendor/'+wheel] = digest
for line in blob(prefix+'infra/media.lock').decode().splitlines():
    digest, name = line.split()
    locked['infra/media/'+name] = digest
if current:
    groups = ['os-patches', 'js-patches', 'runtime-patches']
    if security2:
        groups.append('xml-patches')
    for group in groups:
        for line in blob(prefix + 'infra/' + group + '.lock').decode().splitlines():
            digest, name = line.split()
            locked['infra/' + group + '/' + name] = digest
assert len(locked) == ((32 if current else 17) + security2 + 2 * runtime) and locked.items() <= inputs.items()
for name, digest in inputs.items():
    if name not in locked:
        path = name.replace('app/', 'app/saures_crm/', 1) if name.startswith('app/') else name
        assert hashlib.sha256(blob(prefix + path)).hexdigest() == digest, name
assert hashlib.sha256(json.dumps(build['inputs_sha256'], sort_keys=True).encode()).hexdigest() == build['local_build']['source_sha256']
assert build['local_build']['tests'] == dict(passed=109,skipped=0)
if security2:
    image = build["local_build"]["image"]
    assert image == ("sha256:fb6277d5f1256428d90da95003a5417d40424fefc9177a05e4b50ab4accc56d0" if runtime
                     else "sha256:767f74533a0519dc88558a5496649d0f78a4e09045ac3a32e3390faa4e0d383d" if integrated
                     else "sha256:ff53a0a59e695280b93ae7b7d546cd2f1e7688663858e9d04370a89718563a40" if final
                     else "sha256:d16d05e5b087452689060bf8ead92ff8976bcf664909df52b6d250d91f0eadb4")
    assert build["local_build"]["pip_check"] and build["local_build"]["versions"]["verified_files"] == 1264
    plan = read("plan.json")
    assert plan["foundation"]["G-E0-FOUNDATION"] == "GATE_PASS_TECH"
    assert plan["G-E1"] == "OPEN" and plan["review"] == "REVIEW_PENDING"
    assert not any(plan[k] for k in ("deployment_allowed","promotion_allowed","import_allowed"))
    trace = rows("trace.tsv")
    assert len(trace) == len({r[2] for r in trace}) == 100 and all(r[0] == revision for r in trace)
    scans_meta = read("scans.json")["scans"]
    assert len(scans_meta) == (4 if final else 3) and scans_meta[1 if integrated else -1]["image"] == image
    previous_dir = root / ("e1-1d50f4a" if runtime else "e1-af77e5c" if integrated else "e1-c6ed018")
    with (previous_dir / "trivy.tsv").open() as f:
        previous = list(csv.reader(f, delimiter="\t"))[1:]
    def findings(table):
        assert all(r[-1] == "REVIEW_PENDING" for r in table)
        result = {(s, kind, pkg, cve): version for s, cve, kind, pkg, version, *_ in table}
        assert len(result) == len(table)
        return result
    old = findings(previous)
    scans = []
    for suffix, n in ((("",77 if runtime else 89 if integrated else 95),) if final else (("",107), ("-20261229",95))):
        table = rows("trivy" + suffix + ".tsv")
        assert Counter(r[0] for r in table) == dict(CRITICAL=1, HIGH=n)
        assert [r[1] for r in table if r[0] == "CRITICAL"] == ["CVE-2026-6653"]
        assert all(r[3] != "orjson" for r in table)
        assert Counter((r[0],r[2]) for r in table) == {
            (s,t):int(count) for img,s,t,count in rows("counts"+suffix+".tsv") if img == image}
        scans.append(findings(table))
    initial, latest = scans[0], scans[-1]
    review = rows('review.tsv')
    assert len(old) == len(review) == (90 if runtime else 96 if integrated else 129)
    assert old.keys() > initial.keys()
    assert {tuple(r[:4]): r[4] for r in review} == old
    assert {tuple(r[:4]): r[5] for r in review if r[5] != "-"} == initial
    if integrated:
        assert set(latest.items()) < set(old.items())
        removed = (dict.fromkeys(("libkrb5-3","libgssapi-krb5-2","libk5crypto3","libkrb5support0"), 3)
                   if runtime else {"libcurl4t64":2,"mount":4})
        assert Counter(k[2] for k in old.keys()-latest.keys()) == removed
        assert len({r["db_updated"] for r in scans_meta}) == 1
        assert scans_meta[0] == json.loads((previous_dir/"scans.json").read_bytes())["scans"][1 if runtime else -1]
        assert scans_meta[1]["counts"] == {"CRITICAL":1, "HIGH":77 if runtime else 89}
    elif final:
        with (root / "e1-eb268f1/trivy-20261229.tsv").open() as f:
            assert latest == findings(list(csv.reader(f, delimiter="\t"))[1:])
    else:
        assert initial.keys() - latest.keys() == {
            tuple(r[:4]) for r in review if r[6] == "mariadb" and r[7] == "resolved" and r[5] == r[8]}
        assert set(latest.items()) < set(initial.items())
    service = read("services.json")
    assert service["image"] == image and service["operator_notified"] is False
    probes = service["probes"].copy()
    if runtime:
        isolated = probes.pop(1)
        assert isolated["step"] == "worker-only" and not isolated["worker"] and isolated["scheduler"]
        assert isolated["readiness"] == "DEGRADED" and isolated["alerts"] == ["BACKGROUND"]
    assert [(p["step"],p["readiness"]) for p in probes] == [
        ("before","READY"), ("scheduler","DEGRADED"), ("worker","DEGRADED"),
        ("database","NOT_READY"), ("queue","NOT_READY"), ("after","READY")]
    assert all(flag in p["alerts"] for p,flag in zip(probes[1:5],
               ("BACKGROUND","BACKGROUND","DATABASE","QUEUE")))
    assert service["rq"]["finished"] and service["rq"]["queued_seconds_min"] >= 5
    assert len({k[3] for k in latest}) == (39 if runtime else 42 if integrated else 44)
    if final:
        rec, age, obs = read("recovery.json"), read("age.json"), read("obs.json")
        assert image == rec["image"] == age["image"] == obs["image"] == read("runtime.json")["image"]
        assert service["project"] == obs["project"] == rec["source"] != rec["target"]
        assert rec["corrupt_rejected"] and rec["pitr_rows"] == [1, 2] and rec["source_probe_finished"]
        assert rec["restored_queue"] == {"method":"frappe.ping", "pending":1, "consumers":0}
        assert len(rec["matched"]) == 23 and rec["matched"]["qa_events"] == 38
        assert rec["snapshot"] <= rec["cutoff"] <= age["now"] < age["backup_due"] == rec["snapshot"] + 900
        assert age["binlog_due"] == rec["cutoff"] + 900
        assert "Native TOTP login and session identity OK" in (base/"mfa-login.txt").read_text()
        assert {"PASS restart", "PASS restoredFiles", "HTTP 403 /saures"} <= set((base/"target-browser.txt").read_text().splitlines())
        assert obs["tls"]["websocket"] == 101 and obs["ping_status"] == 200
        end = obs["report"]["window_epoch"] // 60 * 60
        assert [m["end"] for m in obs["minutes"]] == list(range(end-240, end+1, 60))
        assert sum(m["requests"] for m in obs["minutes"]) == 60
        assert not any(m["errors_5xx"] for m in obs["minutes"]) and not obs["report"]["transport_errors"]
        assert obs["report"]["assessment"]["readiness"] == "READY"
        logs = read("logs.json")
        assert len(logs) == 9 and all(all(r[k] == 0 for k in ("bot","authorization","session","private_key"))
                                      for r in logs.values())
        evidence = rows("observations.tsv")
        assert [r[:8] for r in evidence] == [r[:8] for r in trace]
        assert Counter(r[9] for r in evidence) == (dict(FAIL=3, PARTIAL=74, NOT_TESTED=23) if integrated
                                                   else dict(FAIL=3, PARTIAL=69, NOT_TESTED=28))
        assert {r[2] for r in evidence if r[9]=="FAIL"} == {"SEC-01", "FR-32-11", "NFR-11"}
        assert all(r[-1] == "REVIEW_PENDING" for r in evidence)
        stages = rows("matrix.tsv")
        with (root/"e1-c6ed018/matrix.tsv").open() as src:
            assert [r[:10] for r in stages] == list(csv.reader(src, delimiter="\t"))[1:]
        assert {r[0]:r[10] for r in stages if r[10]!="NOT_TESTED"} == {
            "MAX-12":"PASS", "TG-03":"PASS", "REC-04":"PASS", "ACL-06":"PARTIAL"}
    if integrated:
        with (previous_dir/"matrix.tsv").open() as src:
            assert [r[:14 if runtime else 12] for r in stages] == list(csv.reader(src, delimiter="\t"))[1:]
        assert {r[0]:r[12] for r in stages if r[12]!="NOT_TESTED"} == {
            "MAX-12":"PASS", "TG-03":"PASS", "REC-04":"PASS", "ACL-06":"PARTIAL"}
        if runtime:
            plan = read("plan.json")
            assert plan["G-E1"] == "OPEN" and plan["foundation"]["G-E0-FOUNDATION"] == "GATE_PASS_TECH"
            assert plan["foundation"]["revision"] == "cbfad811067dc4364cf16269276fb6e874148e7e"
            assert len(stages) == len({r[0] for r in stages}) == 100
            assert Counter(r[5] for r in stages) == dict(PASS=90,PARTIAL=1,BLOCKED=6,NOT_TESTED=2,NOT_SUPPORTED=1)
            assert (base/"queue-drained.txt").read_text().strip() == (
                "Original queue drained the pending probe after target shutdown")
            assert len(build["controls_sha256"]) == 64
            assert build["local_build"]["versions"]["frappe"] == "16.67.1+saures.2"
            assert {r[0]:r[14] for r in stages if r[14]!="NOT_TESTED"} == {
                "MAX-12":"PASS", "TG-03":"PASS", "REC-04":"PASS", "ACL-06":"PARTIAL"}
            proxy = read("proxy-after.json")
            assert proxy["connection"] == ["close"]*4 and proxy["upstream_connections"] == 4
            assert proxy["websocket_upgrade"] and obs["tls"]["tls"] == "TLSv1.3"
            first = root/"e1-debc9db"
            first_files = checksums(first)
            first_ci = json.loads((first/"github.json").read_bytes())
            assert first_ci["revision"] == "debc9db43d4a7efe273f837a6dd6d368385b1333"
            assert first_ci["tree"] == git("rev-parse", first_ci["revision"]+"^{tree}")
            assert first_ci["run_id"] == 52485923602 and first_ci["job_id"] == 162371768053
            assert first_ci["attempt"] == 1 and first_ci["sha256"].keys() == ci["sha256"].keys()
            assert first_ci["sha256"].items() <= first_files.items()
            prior = json.loads((first/"proxy-before.json").read_bytes())
            assert prior["requests"] == 4 and prior["upstream_connections"] == 1
            assert "PASS 6/6 notifications" in (base/"notifications.txt").read_text()
            assert files["notifications.txt"] == "5a03215c1c69a7312879f3dfdabcff2bad2cd0e54273109ca0c7569012d87ad3"
            assert files["browser.txt"] == "1474340e623bd10d2494d4b33539c3dc5293131e0bc5ded03ad17b43242f79a6"
            assert (base/"headers.txt").read_text().splitlines() == [
                path+" TLSv1.3 matched 5 of 5 {}" for path in (
                    "/api/method/ping 200", "/login 200", "/saures 302", "/assets/saures_crm/css/counterparties.css 200")]
            assert sum(row["lines"] for row in logs.values()) == 20841
            for name in ("res-real.json", "res-current.json"):
                result = read(name)
                assert result["segments"] == 2 and result["transactions"] == 3
                assert result["original_unchanged"] and result["copy_removed"]
                assert result["rejected"] == dict.fromkeys(("missing_second_segment","missing_transaction",
                                                            "missing_binlog","damaged_binlog"), True)
            assert read("res-real.json")["deadlines_after_copy"] == [0,0]
            assert result["image"] == image and result["snapshot"] == rec["snapshot"]
            assert result["cutoff"] == rec["cutoff"] and result["sizes"] == rec["sizes"]
            assert result["deadlines_after_copy"] == [age["backup_due"], age["binlog_due"]]
            before, expired = read("before.json"), read("expired.json")
            assert before["now"] < rec["snapshot"] <= age["now"] <= obs["report"]["window_epoch"]
            assert obs["report"]["window_epoch"] < age["backup_due"] <= age["binlog_due"] < expired["now"]
            for sample in (before, age, expired):
                assert sample["project"] == rec["source"] and sample["image"] == image
            assert all(t["backup_due"] == t["binlog_due"] == 0 for t in (before, expired))
            assert obs["health"]["worker_running"] and obs["health"]["scheduler_running"]
            assert obs["report"]["assessment"]["alerts"] == []
            outbox = read("outbox.json")
            assert outbox["elapsed_s"] >= 305 and outbox["delayed_s"] > 300
            assert outbox["after_rollback_s"] == 0 and not outbox["transport_enabled"]
            qa = read("obs-report.json")
            assert read("obs-window.json") == qa["local_503_window"]
            assert qa["image"] == scans_meta[0]["image"] and qa["live"]["stale_deadlines"] == [0,0]
            assert qa["qa_receiver"]["acknowledged"] == 34 and not qa["qa_receiver"]["operator_notified"]
            assert qa["qa_receiver"]["received"]["fixture_503"] == ["HTTP_5XX","LATENCY"]
            receipt = read("receiver.json")
            assert receipt["image"] == image and receipt["project"] == rec["source"] and receipt["replay"]
            assert receipt["acknowledged"] == len(receipt["received"]) == len(service["probes"]) + 3
            assert set(receipt["probes_sha256"]) == {
                "e1-outbox.py", "pre-stage11-obs.py", "e1-service-drill.py", "e1-obs-check.py",
                "e1-obs-receipt.py", "e1-res-check.py", "b01_archive.py"}
            for script, digest in receipt["probes_sha256"].items():
                # This receipt covers the probes used for bb8bfde, before the
                # separate read-only outbox path was introduced.
                original = subprocess.check_output(
                    ["git", "show", "543df1af31dd4a636f19e6db5ce701b11a5070be:work/frappe-adaptation-evidence/" + script],
                    cwd=root)
                assert hashlib.sha256(original).hexdigest() == digest
            assert receipt["probes_sha256"]["e1-obs-check.py"] == qa["script_sha256"]
            assert not receipt["operator_notified"] and receipt["received"]["pending"] == ["OUTBOX_LAG"]
            assert receipt["received"]["recovered"] == []
            assert receipt["received"]["before_backup"] == ["BACKUP_MISSING","BINLOG_MISSING"]
            assert all(receipt["received"][s["step"]] == s["alerts"] for s in service["probes"])
        else:
            assert len(build["controls_sha256"]) == 63
            repeat = read("rebuild.json")
            assert repeat["revision"] == revision and repeat["image"] == image
            assert repeat["repeated_image"] == "sha256:abf2544c1e557e672463bb6a63b9702e46828996c1fec31becc26242e27967c1"
            assert repeat["record_sha256"] == "9ab09035a00b8f1c13712540591f4a1ec277252b83da8e592d2c7fd4335206f4"
            assert repeat["layers"] == scans_meta[1]["layers"] == 45
            assert all(repeat[k] is True for k in ("cache", "same_except_image", "same_config", "same_rootfs"))
            assert sum(row["lines"] for row in logs.values()) == 20802
            assert obs["report"]["latency_ms"] == {"p50": 64, "p95": 132, "p99": 370}
        assert obs["report"]["operator_notified"] is False
        link = read("elf.json")
        assert image == link["image"] and link["sha256"] == locked["infra/xml-patches/"+link["package"]]
        assert link["libxml2_sha256"] == link["extracted_sha256"] and link["protected_login"]
        assert link["mount"] is False and link["system_curl"] is False
        source, target = read("storage-before.json"), read("storage-target.json")
        assert source == read("storage-after.json") and image == source["image"] == target["image"]
        assert source["project"] == rec["source"] and target["project"] == rec["target"]
        ids, data = set(), set()
        for project in (source, target):
            assert set(project["storage"]) == {"db", "redis-queue", "redis-cache"}
            for service, state in project["storage"].items():
                db = service == "db"
                key = "db" if db else "cache"
                scan = scans_meta[2 if db else 3]
                assert scan["service"] == key and scan["image"] == state["image"] and scan["counts"] == {}
                manifest = "work/frappe-adaptation-evidence/e1-af77e5c/"+key+"-derived.json"
                assert state["image"] == "sha256:" + build["controls_sha256"][manifest]
                assert state["user"] == ("mysql" if db else "redis") and state["healthy"]
                assert state["entrypoint"] == ["docker-entrypoint.sh"]
                flags = state["pid1"]
                assert flags["Name"] == ("mariadbd" if db else "redis-server")
                assert flags["Uid"].split() == ["999"]*4 and flags["NoNewPrivs"] == "1" and flags["Seccomp"] == "2"
                assert flags["CapBnd"] == flags["CapEff"] == "0"*16
                ids.add(state["id"])
                data.add(state["data"])
        assert len(ids) == len(data) == 6
        completed = (base/"browser.txt").read_text().splitlines()
        for scenario in "max records files create invite existing remove deals acl usability restart restoredFiles".split():
            assert "PASS "+scenario in completed
    elif final:
        pair = read("service-images.json")
        assert pair["candidate"] == revision and pair["active_changed"] is False
        assert pair["db_updated"] == scans_meta[-1]["db_updated"]
        for name, digest in pair["files"].items():
            assert Path(name).name == name
            assert hashlib.sha256((root/"e1-service-images"/name).read_bytes()).hexdigest() == digest
        service_rows = rows("service-findings.tsv")
        assert len(service_rows) == 45 and len({r[2] for r in service_rows}) == 36
        for key in ("db", "cache"):
            original, derived = pair[key]["original"], pair[key]["derived"]
            assert original["counts"] == Counter(r[1] for r in service_rows if r[0] == key)
            assert not derived["counts"] and len(pair[key]["checks"]) == 2
            index = key+"-index.json"
            assert original["ref"].split("@")[1] == "sha256:"+files[index]
            item, = [m for m in read(index)["manifests"] if m["platform"]["os"] == "linux"
                     and m["platform"]["architecture"] == "amd64"]
            for suffix, ref, info in (("original",item["digest"],original),("derived",derived["ref"],derived)):
                name = key+"-"+suffix+".json"
                assert ref == "sha256:"+files[name] and read(name)["config"]["digest"] == info["config"]
                assert len(read(name)["layers"]) == info["layers"]
    print("CI copies, build inputs, inventory and both SEC-01 scans consistent. G-E1 OPEN.")
    sys.exit(0)
if current:
    image = build['local_build']['image']
    assert read('plan.json')['foundation']['G-E0-FOUNDATION'] == 'GATE_PASS_TECH'
    assert image == read("recovery.json")["image"] and read("recovery.json")["corrupt_rejected"] is True
    assert read("recovery.json")["pitr_rows"] == [1, 2]
    assert read("recovery.json")["source"] != read("recovery.json")["target"]
    assert 0 < read("recovery.json")["snapshot"] <= read("recovery.json")["cutoff"] <= read("age.json")["now"]
    assert read("recovery.json")["matched"]["Saures Creation Receipt"] >= 2
    age = read("age.json")
    assert age["image"] == image and age["now"] < age["backup_due"]
    assert age["backup_due"] == read("recovery.json")["snapshot"] + 900
    assert age["binlog_due"] == read("recovery.json")["cutoff"] + 900
    obs = read("obs.json")
    assert obs["image"] == read("isolation.json")["image"] == image
    assert obs["project"] == read("recovery.json")["source"] == read("isolation.json")["project"]
    assert obs["ping_status"] == 200 and obs["tls"]["websocket"] == 101
    end = obs["report"]["window_epoch"] // 60 * 60
    assert [r["end"] for r in obs["minutes"]] == list(range(end-240,end+1,60))
    assert all(0 <= r["errors_5xx"] <= r["requests"] and r["p95_ms"] >= 0 for r in obs["minutes"])
    sources = {digest for path,digest in locked.items() if path.endswith(".tgz")}
    assert len(sources) == 7 and sources == {r[3] for r in rows("npm-licenses.tsv")}
    logs = read("logs.json")
    assert set(logs) == {"backend","frontend","db","worker","scheduler","websocket","redis-queue","redis-cache","local_files"}
    for row in logs.values():
        assert set(row) == {"lines","bot","authorization","session","private_key"}
        assert type(row["lines"]) == int and row["lines"] >= 0
        assert all(type(value) == int and value == 0 for key, value in row.items() if key != "lines")
else:
    assert build['local_build']['image'] == json.loads((root/'pre-stage11-ops.json').read_bytes())['switch']['image']
assert read('plan.json')['G-E1'] == 'OPEN'
trace = rows('trace.tsv')
assert len(trace) == len({r[2] for r in trace}) == 100 and all(r[0] == revision for r in trace)
gate = build['G-E1']
required = set(gate['test_ids'] + gate['early_contracts'])
related = {i for case in gate['w1'] for i in case['related']}
assert len(required | related) == 133 and {r[2] for r in trace} == {c['id'] for c in gate['w1']} | {k for k in required if not k.startswith('AT-')}
observations = rows('observations.tsv')
assert [r[:8] for r in observations] == [r[:8] for r in trace]
assert Counter(r[9] for r in observations) == (dict(PARTIAL=61, NOT_TESTED=39) if current else dict(PARTIAL=59, NOT_TESTED=41))
if current:
    assert all(r[7] == "REVIEW_PENDING" for r in rows("trivy.tsv"))
    assert sum(int(n) for sha, _, _, n in rows("counts.tsv") if sha == image) == len(rows("trivy.tsv"))
assert Counter(r[0] for r in rows("trivy.tsv")) == (dict(HIGH=127,CRITICAL=2) if current else dict(HIGH=348,CRITICAL=15))
stages = rows('matrix.tsv')
assert len(stages) == len({r[0] for r in stages}) == 100
if current:
    assert {r[0]:r[8] for r in stages if r[8] != "NOT_TESTED"} == {
        "MAX-12":"PASS", "TG-03":"PASS", "REC-04":"PASS", "ACL-06":"PARTIAL"}
    with (root/"e1-8478ddd"/"matrix.tsv").open() as src:
        assert [r[:8] for r in stages] == list(csv.reader(src, delimiter="\t"))[1:]
for col, sha in enumerate(('00f1170','eb564a8','e06ca9ce','899fc45'), 1):
    assert matrix(git('show',sha+':work/frappe-adaptation-evidence/stage10-matrix.md')) == {r[0]:r[col] for r in stages}
assert matrix((root/'stage10-matrix.md').read_text()) == {r[0]:r[5] for r in stages}
assert Counter(r[5] for r in stages) == dict(PASS=90,PARTIAL=1,BLOCKED=6,NOT_TESTED=2,NOT_SUPPORTED=1)
print("Local checksums, CI copies, build, E1 inventory and stage 10 history consistent. G-E1 OPEN.")
