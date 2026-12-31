"""Offline functional evidence. Default to the working tree or use --revision f55e0f2."""
import argparse
from contextlib import redirect_stdout
from datetime import datetime
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
APP = "SAURES-CRM-frappe/app/saures_crm/saures_crm/"
CAT = APP + "catalog_import/"
OBS = "work/frappe-adaptation-evidence/pre-stage11-obs.py"
MONITOR = "SAURES-CRM-frappe/gates/monitoring.py"
SPEC = "docs/spec/2.2.2-tech/02_Функциональный_каталог.md"


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=ROOT, timeout=30,
                                   env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"})


class Sources:
    def __init__(self, revision):
        if revision is not None and not re.fullmatch("[a-f0-9]{7,40}", revision):
            raise ValueError("Expected a local commit ID")
        self.revision = git("rev-parse", "--verify", (revision or "HEAD") + "^{commit}").decode().strip()
        self.worktree = revision is None
        self.hashes = {}

    def read(self, path):
        data = (ROOT / path).read_bytes() if self.worktree else git("cat-file", "blob", self.revision + ":" + path)
        self.hashes[path] = sha256(data).hexdigest()
        return data

    def load(self, path, name):
        module = ModuleType(name)
        module.__file__ = str(ROOT / path)
        module.__package__ = name.rpartition(".")[0]
        sys.modules[name] = module
        exec(compile(self.read(path), path, "exec"), vars(module))
        return module


def pricing(src):
    parser, tables, planner, policy = [src.load(CAT + m + ".py", "fixture." + m)
                                      for m in ("parser", "tables", "planner", "line_policy")]

    def feed(source, name, rate):
        data = dict(source_mode="synthetic", source_label=source, effective_date="2026-01-01",
                    proposed_columns=[dict(source_column=k, column_id=None, column_revision=None,
                                           currency="RUB", vat_mode="included", vat_rate="22") for k in tables.LABELS],
                    rows=[dict(sku="DEMO", name=name, category="A", source_status="LISTED", prices=[rate] * len(tables.LABELS))])
        return parser.parse_catalog(json.dumps(data).encode(), "json")

    first = feed("A", "Product", 100)
    change, = planner.build_plan(first, {}, "demo", first.sha256).changes
    existing = {**dict.fromkeys(planner.FIELDS), **change.fields}
    catalog = {existing["product_code"]: existing}
    before = existing.copy()
    conflict = feed("B", "Different product", 99)
    plan = planner.build_plan(conflict, catalog, "demo", conflict.sha256, partial=True)
    strict_refusal = False
    try:
        planner.build_plan(conflict, catalog, "demo", conflict.sha256)
    except parser.CatalogValidationError as exc:
        strict_refusal = str(exc) == "Product identity or price conflict"
    update = feed("B", "Product", 120)
    approved, = planner.build_plan(update, catalog, "demo", update.sha256).changes
    revised = existing | approved.fields
    line = dict(product_code=existing["product_code"], rate=100)
    line.update({policy.TYPE: tables.LABELS[0], planner.PRICE_HASH: first.sha256})
    policy.check_price(line, line.copy(), revised, "RUB")
    stale_refusal = False
    try:
        policy.check_price(line, None, revised, "RUB")
    except ValueError as exc:
        stale_refusal = str(exc) == "Price missing or changed; select it again"
    return dict(strict_refusal=strict_refusal, issues=[reason for _, reason in plan.issues],
                changes=len(plan.changes), original_unchanged=existing == before,
                approved_rate=revised["standard_rate"], historical_rate=line["rate"], stale_refusal=stale_refusal)


def timezone_change(src):
    # Frappe storage and provider are in memory. Execute the actual call-log methods.
    start = datetime(2026, 1, 1, 21, 30)
    zone = "Europe/Moscow"
    doc = SimpleNamespace(saures_audio=None)
    doc.get = lambda key: getattr(doc, key, None)
    doc.set = lambda key, value: setattr(doc, key, value)
    cfg = SimpleNamespace(host="fixture.invalid", consent=True, retention=True, west_enabled=True,
                          west_verified=True, west_confirmed=True)
    row = dict(UID="fixture", account="", client="demo", via="lab", type="in", duration="1",
               record="fixture", start=start)
    frappe = Mock(ValidationError=ValueError)
    frappe.new_doc.return_value = frappe.get_doc.return_value = doc
    frappe.db.get_value.side_effect = [None, "call", "call"]
    frappe.whitelist.return_value = lambda f: f
    utils = SimpleNamespace(get_system_timezone=lambda: zone, now_datetime=lambda: start,
                            get_datetime=lambda v: datetime.fromisoformat(v) if isinstance(v, str) else v)
    history = Mock(return_value=([row], False))
    sys.modules.update({"frappe": frappe, "frappe.utils": utils, "frappe.utils.password": Mock(),
                        "fixture": SimpleNamespace(westcall=SimpleNamespace(history=history), mail_transport=None),
                        "fixture.integration_log": SimpleNamespace(post=lambda f: f),
                        "fixture.counterparty": Mock(), "fixture.counterparty.archive": Mock(),
                        "fixture.mail_accounts": Mock()})
    phone = src.load(APP + "telephony.py", "fixture.telephony")
    phone._matches = lambda _: []
    phone.save_call, phone._record, phone.detail = Mock(), Mock(), Mock()
    phone.settings = lambda lock: cfg
    phone.call_doc = lambda name, lock: doc
    phone.https = None
    phone._apply(cfg, row, {}, {}, True)
    phone._apply(cfg, row, {}, {}, True)
    phone.download(doc.id)
    zone = "UTC"
    phone.download(doc.id)
    replayed = True
    try:
        phone._apply(cfg, row, {}, {}, True)
    except ValueError as exc:
        if str(exc) != "Изменились исходные данные звонка":
            raise
        replayed = False
    before, after = [call.args[2] for call in history.call_args_list]
    return dict(source_utc=start.isoformat(), before_utc=before.isoformat(), after_utc=after.isoformat(),
                shift_s=int((after - start).total_seconds()), replayed=replayed,
                recording_matches=[call.args[2] == row['record'] for call in phone._record.call_args_list])


def monitoring(src):
    ids = {x: x for x in ("backend", "worker", "scheduler", "frontend", "websocket", "db", "redis-cache", "redis-queue")}
    sys.modules.update(b01=SimpleNamespace(SERVICES=list(ids)[:5], STORAGE=list(ids)[5:], verify_inventory=lambda *_: ids),
                       local=Mock(), b01_archive=Mock())
    src.load(MONITOR, "monitoring")
    obs = src.load(OBS, "fixture_obs")
    obs.Path = Mock()  # The outbox reader is supplied by the fixture. No process runs its payload.

    def window(*, worker=True, age=0, due=(900, 900), errors=0):
        now = 0
        saved = {}

        def sleep(seconds):
            nonlocal now
            now += seconds

        def call(command, *args, **kwargs):
            if command == "stats":
                return "\n".join(f"fixture-{s}-1 0.00% 1MiB / 2MiB" for s in ids)
            if command == "logs":
                return b"scheduled_job Job OK"
            if command == "container":
                state = dict(Running=worker or args[1] != "worker", Paused=False, Restarting=False)
                return json.dumps([dict(Id=args[1], State=state)])
            if command == "exec":
                return {"-i": str(age), "db": "11.8.10-MariaDB-ubu2404-log\t1\t1\t0",
                        "redis-cache": "PONG", "redis-queue": "PONG"}[args[0]]
            raise AssertionError(command)

        obs.time = SimpleNamespace(time=lambda: now, sleep=sleep)
        obs.ping = lambda _: (503 if 0 < now <= errors * 60 and now % 60 == 0 else 200, max(0, now // 5 - 11))
        obs.test_tls = lambda _: (None, 30 * 86400)
        obs.archive_deadlines = lambda *a, **kw: due
        obs.local.save_new, obs.local.read_json = saved.__setitem__, saved.__getitem__
        with redirect_stdout(StringIO()):
            report, data = obs.measure(Mock(call=call, directory=Path("fixture")), dict(project="fixture", image_id="lab"), 5)
        return report, data["minutes"]

    report, minutes = window(errors=5)
    api = dict(requests=sum(m["requests"] for m in minutes), errors=sum(m["errors_5xx"] for m in minutes),
               latency_ms=report["latency_ms"], fields=sorted({k for m in minutes for k in m}),
               operation=report["assessment"]["operation"], alerts=report["assessment"]["alerts"])
    api["four_minutes_alerts"] = window(errors=4)[0]["assessment"]["alerts"]
    queue = [window(worker=worker, age=age)[0]["assessment"]
             for worker, age in ((True, 300), (False, 300), (True, 301), (True, 0))]
    backup = [window(due=due)[0]["assessment"]["alerts"]
              for due in ((361, 361), (361, 360), (360, 360), (0, 0), (361, 361))]
    return api, queue, backup


def collect(revision=None):
    src = Sources(revision)
    spec = src.read(SPEC).decode()
    cases = {}

    def record(code, implementation, test, measured, ok, actual, remaining):
        section = spec.split("### " + code.replace("AT-", "FR-") + " ", 1)[1]
        expected = section.split("Отказ и контрольный тест: ", 1)[1].splitlines()[0]
        cases[code] = dict(title=section.splitlines()[0].strip(), implementation=implementation,
                           test="e1-b01-acceptance.py / " + test, expected=expected, measurements=measured,
                           status="PARTIAL" if ok else "FAIL", actual=actual, remaining=remaining,
                           independent="REVIEW_PENDING")

    with patch.dict(sys.modules), patch.object(sys, "path", sys.path.copy()):
        prices = pricing(src)
        stamp = timezone_change(src)
        api, queue, backup = monitoring(src)
    record("AT-28-04", CAT + "planner.py, " + CAT + "line_policy.py", "pricing", prices,
           prices == dict(strict_refusal=True, issues=["conflict"], changes=0, original_unchanged=True,
                          approved_rate="120.00", historical_rate=100, stale_refusal=True),
           f"Одинаковый артикул с другим названием. Конфликты {len(prices['issues'])}, изменений {prices['changes']}. "
           f"Ставка исходной строки {prices['historical_rate']}, новая цена {prices['approved_rate']}.",
           "Проверить матрицу владения полями, остальные адаптеры и хранение внешних ID.")
    record("AT-31-07", APP + "telephony.py", "timezone_change", stamp,
           stamp["before_utc"] == stamp["source_utc"] == stamp["after_utc"] and stamp["replayed"]
           and stamp["recording_matches"] == [True, True],
           f"После смены Europe/Moscow на UTC смещение запроса истории {stamp['shift_s']} с. "
           + ("Повтор принят." if stamp["replayed"] else "Повтор отклонён."),
           "Проверить запись в БД, старые звонки, отображение, календари и историю SLA.")
    record("AT-34-02", OBS + ", " + MONITOR, "monitoring", api,
           api == dict(requests=60, errors=5, latency_ms=dict(p50=30, p95=57, p99=60),
                       fields=["end", "errors_5xx", "p95_ms", "requests"], operation="read",
                       alerts=["HTTP_5XX"], four_minutes_alerts=[]),
           f"За пять виртуальных минут {api['requests']} ответов, из них {api['errors']} с HTTP 503. "
           f"p95 {api['latency_ms']['p95']} мс. Проверены поля минутных агрегатов.",
           "Проверить метки маршрутов и гистограммы на реальном трафике нагрузочного профиля.")
    states = [(q["readiness"], q["alerts"]) for q in queue]
    record("AT-34-05", OBS + ", " + MONITOR, "monitoring", queue,
           states == [("READY", []), ("DEGRADED", ["BACKGROUND"]), ("READY", ["OUTBOX_LAG"]), ("READY", [])],
           f"При остановке worker со старым Job OK готовность {states[1][0]}. "
           f"При возрасте 301 с сигналов {len(states[2][1])}, при возврате к 0 с {len(states[3][1])}.",
           "Проверить повторы реальных заданий, backlog, DLQ и получение уведомления.")
    missing = ["BACKUP_MISSING", "BINLOG_MISSING"]
    record("AT-33-10", OBS + ", " + MONITOR, "monitoring", backup,
           backup == [[], ["BINLOG_MISSING"], missing, missing, []],
           "При свежей копии, просроченном журнале, просроченной паре, отсутствии подтверждения и возврате "
           f"число сигналов {', '.join(str(len(v)) for v in backup)}.",
           "Проверить журнал запусков, подавление повторов, эскалацию и получение дежурным.")
    return dict(revision=src.revision, worktree=src.worktree, synthetic=True, inputs_sha256=src.hashes,
                status="OPEN", review="REVIEW_PENDING", promotion_allowed=False, import_allowed=False,
                deployment_allowed=False, cases=cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", help="Local Git commit. Defaults to working-tree sources.")
    report = collect(parser.parse_args().revision)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    raise SystemExit(int(any(row["status"] == "FAIL" for row in report["cases"].values())))
