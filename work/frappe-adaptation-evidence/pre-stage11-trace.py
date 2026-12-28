"""Export E1 inventory as TSV. A build suite is only partial evidence, never an AT verdict.

python -B pre-stage11-trace.py plan.json [--build build.json] > trace.tsv
Paths below are relative to SAURES-CRM-frappe or app/saures_crm/saures_crm (bare .py).
Run with the project's CI Python and a checkout containing the candidate commit.
"""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "SAURES-CRM-frappe/gates"))
import check
import e1

# Each group shares a verification surface and a remaining prerequisite. The
# individual test and its required postcondition come from the original workbook.
SURFACES = {}


def group(ids, surface, limit, unit=None):
    for item in ids.split():
        key = "FR-" + item if item[0].isdigit() else item
        check.require(key not in SURFACES, "Duplicate control " + key)
        SURFACES[key] = surface, limit, unit


group("01-01 01-02 03-01 31-01", "infra/b01.py, infra/ops.py", "Нужны отказ запуска и повтор bootstrap без изменения данных")
group("01-03 34-03", "infra/compose.yaml, infra/ops.py", "Проверить пул и отказ MariaDB по критериям БД")
group("01-04", "install.py, infra/local.py", "Проверить конкурирующие миграции и несовместимую схему")
group("01-05 01-06 31-04", "hooks.py, install.py", "Нет протокола конфликтов версий и зависимостей модулей")
group("01-07", "integration_log.py, counterparty/timeline.py", "Сверить HTTP-коды и редактирование ошибок RPC", "interactions.bad_filter_rejected")
group("01-08", "messenger.py", "Проверить атомарность события и повтор в MariaDB", "bots.batch_failure_rolls_back_and_next_account_runs")
group("01-09 01-11", "mail.py, messenger.py", "Проверить остановку RQ между отправкой и фиксацией ответа", "bots.recovery_never_transmits")
group("01-10 34-01", "gates/monitoring.py", "Измерить HTTP readiness при остановке БД")
group("01-12 31-11", "gates/build.py, infra/verify_upstream.py", "Проверить состояние установленного релиза, включая отказ обновления")
group("02-01 02-03 02-04 02-10 02-11", "infra/frontend.patch, native_ui.py", "Нужна проверка в браузере со штатным API и ограниченным пользователем")
group("02-06", "counterparty/conversion.py, infra/frontend.patch", "Проверить UI и черновик при уходе", "conversion_retry.return_existing_checks_and_returns_matching_deal")
group("03-02 03-03 31-02", "users.py, hooks.py", "Нужны протоколы приглашения, повторной активации и MFA")
group("03-04 03-05 03-06 03-07 03-08 03-09 03-10 03-11", "Frappe Auth, User, Sessions", "Проверить штатную сессию и повтор недействительного действия")
group("03-12 28-14", "personal_telegram.py, hooks.py", "Проверить все активные сессии и коннекторы", "bots.user_revocation_survives_regrant_and_queued_poll")
group("04-01 04-03 04-05", "Frappe User", "Иерархия и история оргструктуры в текущем MVP не подтверждены")
group("04-04 04-07", "users.py, infra/frontend.patch", "Проверить персональные поля, экспорт и поиск")
group("04-06 31-03 32-01 OWN-11", "users.py, hooks.py, Frappe Role Permission Manager", "Проверить все пути назначения и немедленного отзыва в открытой сессии")
group("04-09 04-10", "tasks.py, Frappe User", "Проверить передачу задач и сохранение автора")
group("28-01 28-03", "qualification_limits.py, bots.py", "Нет допуска к реальным подключениям", "qualification_limits.simulation_never_enables_transport")
group("28-02", "bots.py, mail_accounts.py", "Проверить настройки всех каналов и адреса", "bots.no_secret_in_errors")
group("28-04", "catalog_import/line_policy.py, client_import.py", "Проверить конфликты источников без записи рабочих данных")
group("28-12", "messenger.py, mail_receive.py", "Проверить курсоры после аварии с реальной БД", "bots.marker_and_offset")
group("28-13", "messenger.py", "Проверить тайм-аут после принятия провайдером", "bots.retry_limit_and_provider_delay")
group("31-05 31-06", "fields.py, pipelines.py", "Проверить скрытые поля и историю после изменений", "fields.reject_lossy_changes")
group("31-07", "tasks.py, telephony.py", "Сверить UTC до и после смены часового пояса")
group("31-09 32-04 34-08", "integration_log.py, hooks.py", "Нужна проверка всех журналов, ротации и прав", "bots.no_secret_in_errors")
group("31-10", "Frappe maintenance_mode, messenger.py", "Проверить доступ и повторный запуск")
group("32-02", "counterparty/interactions.py, messenger.py", "Проверить подмену ссылок и недоступные события", "bots.lost_dialog_access_cancels_only_own_reservation")
group("32-03", "fields.py, counterparty/guards.py", "Проверить стоимость в экспорте и массовых изменениях")
group("32-05", "qualification_limits.py", "Проверить права сервисных аккаунтов", "qualification_limits.exact_scope")
group("32-06", "Frappe Password, mail_accounts.py", "Проверить Gitleaks и ротацию")
group("32-07", "infra/b01.yaml, gates/tls_probe.py", "Проверить сеть во время исполнения")
group("32-08 SEC-01 NFR-11", "integration_log.py, gates/access.md", "Требуются MFA, негативные ACL, сканирование и разбор рисков")
group("32-09 11-10 SUP-03", "messenger_files.py, attachment_validation.py", "Проверить карантин, антивирус и сроки доступа", "messenger_files.unavailable_decoder_blocks_files")
group("32-10 SUP-01", "gates/access.md, personal_telegram.py", "Нет полной проверки хранения и отзыва по источникам")
group("32-11", "infra/media.lock, gates/build.py", "Нужны разбор HIGH/CRITICAL, лицензий и независимое решение")
group("32-12", "gates/monitoring.py", "Требуется проверка процесса закрытия инцидента")
group("33-01 33-06 SUP-04", "infra/local.py, infra/ops.py", "Проверить независимость хранилища, ключи, fencing и аудит")
group("33-02 33-03", "gates/recovery.py, infra/b01.yaml", "Проверить полный набор MariaDB и непрерывность binlog")
group("33-04 33-07 33-08 RES-02 NFR-07", "infra/ops.py, infra/local.py", "Нужен полный PITR с файлами, ролями и очередями, измерение RPO и RTO")
group("33-09", "infra/ops.py, gates/design.md", "Рабочее переключение запрещено, нужна репетиция на копии")
group("33-10 34-05 34-07 34-10 OBS-01 NFR-10", "gates/monitoring.py, gates/tls_probe.py", "Проверить источник метрики, доставку и снятие сигнала")
group("34-02 34-04", "gates/monitoring.py", "Нужны реальные метрики и проверка порогов")
group("34-09", "qualification_journal.py", "Проверить сквозной ID и ACL диагностики")
group("B01", "infra/b01.py, infra/b01.yaml", "Нужны доступ, отзыв, TLS, перезапуск и восстановление на копии")
group("NFR-09", "messenger_files.py, Frappe Auth", "Проверить лимиты размера, частоты и входа по каждому маршруту")
group("NFR-12 SUP-02", "gates/build.py, infra/b01.py", "Проверить повторяемость среды и набора данных. Расширение n8n исключено")


def requirements(plan):
    check.baseline()
    revision = plan["revision"]
    check.require(re.fullmatch("[a-f0-9]{40}", revision)
                  and check.git("rev-parse", revision + "^{tree}") == plan["tree"]
                  and plan["baseline_sha256"] == check.PINNED_BASELINE_HASH
                  and not check.git("diff", "--name-only", revision, "--", "docs/spec"), "Candidate mismatch")
    graph = json.loads((check.SPEC / "dependency-222.json").read_bytes())
    scope, tests = check.required_gate_evidence(check.E1)
    scope = set(scope)
    rows = check.trace(graph, scope, tests)
    check.require(plan["cases"] == [dict(r, status="EVIDENCE_REQUIRED") for r in rows]
                  and set(plan["additional"]) == e1.SPECIAL and set(plan["early_contracts"]) == e1.EARLY
                  and scope | e1.SPECIAL | e1.EARLY == SURFACES.keys(), "E1 scope mismatch")
    spec = check.SPEC / "2.2.2-tech"
    book = load_workbook(next(spec.glob("*.xlsx")), read_only=True, data_only=True)
    try:
        result = {r[0]: (r[2], r[11], r[16]) for r in book["MVP"].values if r[0] in scope | e1.EARLY}
        own, = [r for r in book["DD_OWN"].values if r[1] == "E1"]
        check.require(own[0] == "OWN-11", "OWN registry mismatch")
        result[own[0]] = ("Единое назначение ролей", own[0], own[2])
    finally:
        book.close()
    for line in next(spec.glob("01_*.md")).read_text().splitlines():
        if not line.startswith("| "):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        key = cells[0].split(" ")[0]
        if key in e1.SPECIAL - {"OWN-11"} and key not in result:
            test = ("AT-NFR-07" if key == "NFR-07" else "AT-NFR-09–12") if key.startswith("NFR-") else key
            result[key] = cells[1], test, cells[2]
    check.require(result.keys() == SURFACES.keys() and all(result[r["id"]][1] == r["test"] for r in rows),
                  "Missing requirement or changed AT")
    return result, {r["id"]: r for r in rows}


def render(path, build):
    plan = json.loads(path.read_bytes())
    revision = plan["revision"]
    controls, rows = requirements(plan)
    if build:
        raw = build.read_bytes()
        data = json.loads(raw)
        report = data["local_build"]
        check.require(all(data[k] == plan[k] for k in ("revision", "tree", "baseline_sha256"))
                      and report["tests"]["passed"] > 0 and report["tests"]["skipped"] == 0
                      and sha256(json.dumps(data["inputs_sha256"], sort_keys=True).encode()).hexdigest()
                      == report["source_sha256"], "Build mismatch")
    out = [["SHA", "Граница", "ID", "Требование", "Тест", "DD/OWN", "Область проверки", "Ожидание",
            "Факт по переданным материалам", "Статус AT", "Свидетельство", "Ограничение", "Независимая проверка AT"]]
    for key, (name, test, expected) in sorted(controls.items()):
        surface, limit, unit = SURFACES[key]
        scope = "Ранний контракт" if key in e1.EARLY else rows.get(key, {}).get("package", "Дополнительно")
        related = ", ".join(rows.get(key, {}).get("related", []))
        status, fact, proof = "NOT_TESTED", "Нет индивидуального протокола в плане", path.name + " (состав)"
        if build and unit:
            module, method = unit.split(".")
            filename = "tests/test_" + module + ".py"
            source = subprocess.check_output(["git", "show", revision + ":SAURES-CRM-frappe/app/saures_crm/" + filename],
                                             cwd=check.ROOT, timeout=30)
            check.require(("def test_" + method + "(").encode() in source
                          and sha256(source).hexdigest() == data["inputs_sha256"].get("app/" + filename),
                          "Missing build test " + unit)
            status = "PARTIAL"
            fact = "В успешном модульном наборе без пропусков есть " + filename + "::test_" + method
            proof = build.name + " SHA256 " + sha256(raw).hexdigest()
        out.append([revision, scope, key, name, test, related, surface, expected, fact, status, proof, limit, "REVIEW_PENDING"])
    csv.writer(sys.stdout, delimiter="\t", lineterminator="\n").writerows(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--build", type=Path)
    args = parser.parse_args()
    render(args.plan, args.build)
