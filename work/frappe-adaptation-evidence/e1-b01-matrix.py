"""Bind the 100 trace rows and 33 additional regressions to one candidate.

Input is local evidence, never a gate verdict. Re-read Git's candidate files,
the official trace exporter, image comparison and one isolated rehearsal.
"""
import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
FILES = ("frappe-e1-plan.json", "frappe-candidate.json", "frappe-environment.json", "frappe-offline.zip")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def coverage(plan, candidate, trace, catalog):
    gate = candidate["G-E1"]
    pairs = {x["id"]: x["test"] for x in gate["w1"]}
    extra = set(gate["early_contracts"])
    tests = set(gate["test_ids"])
    linked = {k for x in gate["w1"] for k in x["related"]}
    expected = tests | extra | linked
    require(len(pairs) == 85 and len(tests) == 95 and len(extra) == 5 and len(expected) == 133
            and expected == set(catalog) and set(pairs.values()) <= tests
            and plan["revision"] == candidate["revision"] and plan["tree"] == candidate["tree"]
            and plan["cases"] == [dict(x, status="EVIDENCE_REQUIRED") for x in gate["w1"]]
            and set(plan["early_contracts"]) == extra and set(plan["additional"]) == tests - set(pairs.values()),
            "Inconsistent coverage")
    cases = {}
    for row in trace:
        require(len(row) == 13 and row[0] == plan["revision"] and row[9] in {"PARTIAL", "NOT_TESTED"}
                and row[12] == "REVIEW_PENDING", "Unexpected trace")
        code = pairs.get(row[2], row[2])
        require(code in (tests | extra) and code not in cases and (row[2] not in pairs or row[4] == code)
                and catalog[code].get("fr", row[2]) == row[2], "Invalid trace ID")
        cases[code] = dict(title=row[3], implementation=row[6], test=row[4], expected=row[7], actual=row[8],
                           status=row[9], evidence=row[10], remaining=row[11], independent=row[12])
    require(set(cases) == tests | extra, "Incomplete trace")
    for code in sorted(expected - cases.keys()):
        item = catalog[code]
        parents = sorted(x["test"] for x in gate["w1"] if code in x["related"])
        require(parents and item["category"] == "related_regression", "Unlinked regression")
        cases[code] = dict(title=item["expected"], implementation="Связанные проверки " + ", ".join(parents),
                           test=code, expected=item["expected"], actual="Нет самостоятельного протокола регрессии",
                           evidence="frappe-candidate.json / G-E1 / w1", status="NOT_TESTED",
                           remaining="Проверить при каждом связанном сценарии. Полная приёмка " + item["full_acceptance"],
                           independent="REVIEW_PENDING")
    return cases


def rehearsal(folder, revision):
    require((folder / "exit-status.txt").read_text().strip() == "0" and
            (folder / "revision").read_text().strip() == revision, "Failed or unrelated rehearsal")
    events = [json.loads(s) for s in (folder / "history.jsonl").read_text().splitlines()]
    result = events[-1]
    require(result["event"] == "trial_verified" and result["trial"] is True and result["promoted"] is False
            and all(result[k] is True for k in ("starts_unchanged", "copy_stopped", "queue_idle", "https"))
            and result["groups"] == 24 and result["services"] == 8 and result["backend_http"] == 200
            and result["transactions"] > 0 and result["final_sequence"] > result["transactions"]
            and 0 < result["snapshot"] <= result["cutoff"] < result["snapshot"] + 900
            and set(result["backup_sha256"]) == {"files", "rdb", "dump"}
            and all(isinstance(s, str) and len(s) == 64 and set(s) <= set("0123456789abcdef")
                    for s in (*result["backup_sha256"].values(), result["journal_sha256"])), "Incomplete restore")
    return {k: result[k] for k in ("snapshot", "cutoff", "transactions", "final_sequence", "backup_sha256",
            "journal_sha256", "groups", "services", "backend_http", "seconds", "trial", "promoted",
            "starts_unchanged", "copy_stopped", "queue_idle", "https")}


def returned_check(folder, revision, baseline):
    events = baseline["backup"]["restore"]["events"]
    capture, = [e for e in events if e["event"] == "verified_backup"]
    applied, = [e for e in events if e["event"] == "journal_applied"]
    require((folder / "exit-status.txt").read_text().strip() == "0"
            and (folder / "revision").read_text().strip() == revision, "Incomplete return")
    result = json.loads((folder / "history.jsonl").read_bytes())
    require(result["event"] == "returned_verified" and result["trial"] is True and result["promoted"] is False
            and all(result[k] == baseline["offsite"][k] for k in ("sha256", "bytes", "snapshot", "cutoff"))
            and all(result[k] == capture[k] for k in ("snapshot", "cutoff", "transactions"))
            and result["final_sequence"] == applied["final_sequence"] and result["parts"] == 5
            and result["groups"] == 24 and result["backend_http"] == 200 and result["queue_idle"] is True
            and result["copy_stopped"] is True and result["reference_stopped"] is True
            and type(result["live_differences"]) is int and 0 <= result["live_differences"] <= 24,
            "Incomplete same-generation restore")
    return result


def compile_evidence(ci, build, trial, returned=None):
    plan = json.loads((ci / FILES[0]).read_bytes())
    candidate = json.loads((ci / FILES[1]).read_bytes())
    revision = plan["revision"]
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=REPO)
    require(len(revision) == 40 and all(c in "0123456789abcdef" for c in revision)
            and git("rev-parse", revision + "^{tree}").decode().strip() == plan["tree"], "Wrong source")
    for filename in ("pre-stage11-trace.py", "e1-b01-coverage.json", "e1-b01-closure-20261230.json"):
        require(git("show", revision + ":work/frappe-adaptation-evidence/" + filename) == (HERE / filename).read_bytes(),
                "Changed baseline")
    trace = subprocess.check_output([sys.executable, "-B", str(HERE / "pre-stage11-trace.py"), str(ci / FILES[0]),
                                     "--build", str(build / "build.json")], cwd=REPO, text=True)
    catalog = json.loads((HERE / "e1-b01-coverage.json").read_bytes())["cases"]
    cases = coverage(plan, candidate, list(csv.reader(io.StringIO(trace), delimiter="\t"))[1:], catalog)
    result = rehearsal(trial, revision)
    old = json.loads((HERE / "e1-b01-closure-20261230.json").read_bytes())
    cmp = json.loads((build / "compare.json").read_bytes())
    require(cmp["revision"] == revision and cmp["active"] == old["image"] and cmp["inputs"] == 215
            and not cmp["changed_layers"] and not cmp["config_diff"]
            and cmp["rootfs_equal"] and cmp["same_platform"] and cmp["versions_equal"], "Different image")
    identity = json.loads((trial / "owner-check.json").read_bytes())
    require(identity["image"] == cmp["active"] and identity["project"] == "saures-frappe-0400619c11ae"
            and identity["port"] == 18811 and identity["verified"] is True
            and identity["history_sha256"] == digest(trial / "history.jsonl")
            and all(identity[k] == result[k] for k in ("snapshot", "cutoff", "backup_sha256", "journal_sha256",
                                                       "transactions", "final_sequence")), "Trial binding mismatch")
    result.update(image=identity["image"], project=identity["project"])
    checked = returned_check(returned, revision, old) if returned else None

    def record(ids, text, source):
        for key in ids.split():
            require(cases[key]["status"] == "NOT_TESTED", "Conflicting evidence")
            cases[key].update(status="PARTIAL", actual=text, evidence=source)

    record("B01 AT-33-04 AT-33-07 AT-33-08 RES-02 NFR-07",
           f"Пробная копия MariaDB и Redis, {result['transactions']} транзакций журнала. "
           "Совпали 24 группы. HTTP 200 в копии, восемь служб источника не перезапускались. "
           "Штатное расписание и целевой RPO этим не подтверждены.", "e1-b01-run-20261231.json / rehearsal")
    record("NFR-12 SUP-02", "Сопоставлены 215 входных файлов, конфигурация и слои пересобранного образа.",
           "compare.json / rootfs_equal")
    window = old["obs"]["window"]
    if window["completed"] and window["total"] == 57 and window["errors_5xx"] == 0 and window["tls"] == "TLSv1.3":
        record("AT-01-10 AT-32-07 AT-34-01 AT-34-07 AT-34-10 OBS-01 NFR-10",
               "Предыдущий замер 18811 за пять минут, 57 ответов, TLS 1.3, READY. "
               "Алерты проверены локально. Получение дежурным не подтверждено.",
               "e1-b01-closure-20261230.json / obs")
    if checked:
        record("AT-33-06", "У файла с Диска совпал SHA-256. В двух копиях на одну точку совпали все 24 группы. "
               "Проверка использовала локальный оригинал и ключ. Восстановление после потери Mac не проверено.",
               "e1-b01-run-20261231.json / returned")
    elif all(old["offsite"][k] for k in ("sealed", "authenticated", "owner_only", "google_drive_sha256_matches", "local_key_only")):
        record("AT-33-06", "Проверены шифрование, доступ владельца и SHA-256 копии на Google Диске. "
               "Восстановление с Диска не проверено.", "e1-b01-closure-20261230.json / offsite")
    if old["lab_cards"]["transaction"]["role_policy"]["role_applied"]:
        record("OWN-11 AT-32-01 NFR-11", "Политика OTP распознана у тестовой роли. "
               "Обязательный второй фактор для обычной учётной записи в опыте выключен.",
               "e1-b01-closure-20261230.json / lab_cards / transaction / role_policy")
    return dict(revision=revision, tree=plan["tree"], port=18811, status="OPEN", review="REVIEW_PENDING",
                promotion_allowed=False, import_allowed=False, deployment_allowed=False, rehearsal=result, returned=checked,
                files={x: digest(ci / x) for x in FILES}, build_sha256=digest(build / "build.json"),
                image_comparison_sha256=digest(build / "compare.json"), history_sha256=digest(trial / "history.jsonl"),
                counts=dict(Counter(x["status"] for x in cases.values())), cases=cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("ci", "build", "trial"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--returned", type=Path)
    args = parser.parse_args()
    print(json.dumps(compile_evidence(args.ci.resolve(), args.build.resolve(), args.trial.resolve(), args.returned),
                     ensure_ascii=False, indent=2))
