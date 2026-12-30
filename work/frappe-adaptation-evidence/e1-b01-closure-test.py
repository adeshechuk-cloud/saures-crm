"""Consistency of the two public B01 summaries at f55e0f2, without replay or approval.

The summaries omit restore exit codes, timeout diagnostics and individual group values.
An observed finished event or an absent HTTP status cannot supply those details.
"""
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import unittest

HERE = Path(__file__).resolve().parent
RAW = (HERE / "e1-b01-closure-20261230.json").read_bytes()
MATRIX = (HERE / "e1-b01-coverage.json").read_bytes()
REPORT, PLAN = json.loads(RAW), json.loads(MATRIX)
BACKUP, TRIAL, OBS = (REPORT[k] for k in ("backup", "trial", "obs"))
EXPIRED = ["BACKUP_MISSING", "BINLOG_MISSING"]


class Closure(unittest.TestCase):
    def test_pinned_inputs_and_open_scope(self):
        self.assertEqual(sha256(RAW).hexdigest(), "429c901c95f77e86296583429d04f1da85c3503485c4c6eec72b5284bcb1054e")
        self.assertEqual(REPORT["code"], "5196862f2c95b16d23b37e04d46738468b156742")
        for key, source in (("source", "plan_revision"), ("prior", "reviewed_revision"), ("image", "image")):
            self.assertEqual(REPORT[key], PLAN["source"][source])
        for doc in (REPORT, PLAN):
            self.assertEqual((doc["stage"], doc["port"], doc["status"], doc["review"]),
                             ("5.1", 18811, "OPEN", "REVIEW_PENDING"))
            for key in ("import_allowed", "deployment_allowed", "promotion_allowed"):
                self.assertIs(doc[key], False)
        ci = REPORT["original_offline_ci"]
        self.assertEqual((ci["source"], ci["foundation"], ci["e1"]), (REPORT["source"], "OPEN", "OPEN"))
        self.assertEqual(REPORT["plan"], dict(PLAN["counts"], sha256=sha256(MATRIX).hexdigest(),
                                               blocks=PLAN["outstanding"]))
        self.assertEqual(len(PLAN["outstanding"]), 5)
        cases = PLAN["cases"]
        self.assertEqual(len(cases), 133)
        self.assertEqual({row["status"] for row in cases.values()}, {"EVIDENCE_REQUIRED"})
        self.assertEqual(Counter(row["category"] for row in cases.values()),
                         dict(fr_at=85, additional=10, early_contract=5, related_regression=33))
        self.assertEqual(sum(len(row.get("requires", [])) for row in cases.values()), 151)
        tests = REPORT["tests"]
        self.assertEqual((len(tests["by_suite"]), sum(tests["by_suite"].values()), tests["total"],
                          tests["outbox_cases"], tests["prior_files"]), (26, 281, 281, 12, 34))

    def test_server_samples_and_policy_limits(self):
        lab = REPORT["lab_cards"]
        tx = lab["transaction"]
        self.assertTrue(tx["rolled_back"] and tx["queue_order_unchanged"] and lab["reads"]["queue_order_unchanged"])
        self.assertEqual(tx["role_policy"], dict(role_applied=True, roles_match=True, policy_enabled=False,
                                                 otp_app=True, staff_role_mfa=False))
        for key, p95 in (("reads", [9.218416, 34.382334]), ("earlier_reads", [12.456083, 41.729958])):
            read = lab[key]
            self.assertEqual((read["completed"], read["warmup_per_operation"], read["page_limit"], read["rows"]),
                             (True, 1, 50, 2))
            self.assertEqual([read[op]["p95_ms"] for op in ("list", "card")], p95)
        self.assertEqual({op: row["p95_ms"] for op, row in tx["timings"].items()},
                         dict(create=29.615792, retry=3.901584, edit=15.7785, search=9.625375))
        for series in (lab["reads"], lab["earlier_reads"], tx):
            self.assertIs(series["full_nfr"], False)
            rows = series["timings"].values() if series is tx else (series["list"], series["card"])
            n = 25 if series is tx else 100
            for row in rows:
                self.assertEqual((row["attempts"], row["samples"], row["errors"]), (n, n, 0))
                self.assertTrue(0 < row["p50_ms"] <= row["p95_ms"] <= row["p99_ms"])

    def test_official_and_trial_generations(self):
        base, journal = BACKUP["snapshot"], BACKUP["journal"]
        trial, complete = TRIAL["events"]
        self.assertEqual((base["source_return_s"], base["binlog_archived"]), (94.691, False))
        self.assertEqual(base["backup_due"], journal["backup_due"])
        self.assertEqual((trial["event"], trial["attempt"], trial["services"], trial["starts_unchanged"]),
                         ("snapshot", 1, 8, True))
        self.assertEqual((complete["event"], complete["poll"], complete["https"], complete["trial"]),
                         ("complete", 5, True, True))
        self.assertIs(TRIAL["official_deadlines"], False)
        self.assertGreater(trial["snapshot"], journal["binlog_due"])
        for snap, tail, delta, transactions in ((base, journal, 153, 5), (trial, complete, 144, 11)):
            self.assertTrue(snap["read_back"] and tail["read_back"])
            self.assertEqual(snap["snapshot"], tail["snapshot"])
            self.assertEqual((tail["cutoff"] - snap["snapshot"], tail["segments"], tail["transactions"]),
                             (delta, 1, transactions))
            self.assertEqual(snap["backup_due"] - snap["snapshot"], 900)
            self.assertEqual(tail["binlog_due"] - tail["cutoff"], 900)
            self.assertEqual(set(snap["sizes"]), {"files", "rdb", "dump"})
            self.assertTrue(all(size > 0 for size in snap["sizes"].values()))
        offsite = REPORT["offsite"]
        self.assertEqual((offsite["snapshot"], offsite["cutoff"], offsite["bytes"]),
                         (base["snapshot"], journal["cutoff"], 418065))
        for key in ("sealed", "authenticated", "owner_only", "google_drive_sha256_matches", "local_key_only"):
            self.assertIs(offsite[key], True)
        self.assertIs(offsite["restore_from_drive_tested"], False)

    def test_three_restore_records(self):
        first, repeat, trial = BACKUP["restore"], BACKUP["faults"], TRIAL["restore"]
        self.assertEqual(len({run["history_sha256"] for run in (first, repeat, trial)}), 3)
        self.assertEqual(first["events"][0] | {"time": None}, repeat["events"][0] | {"time": None})
        self.assertLess(first["events"][-1]["time"], repeat["events"][0]["time"])
        self.assertTrue(trial["events"][0]["trial"])
        for run, sequence, attempts, seconds in ((first, 2402, 6, 178.552), (repeat, 2402, 3, 51.497),
                                                 (trial, 2708, 4, 169.914)):
            events = run["events"]
            order = (["selected"] if run is trial else []) + [
                "verified_backup", "journal_applied", "compared", "backend_ready"]
            if run is repeat:
                order += ["health"] * 5
            self.assertEqual([row["event"] for row in events],
                             order + ["stopped", "source_inventory_verified", "finished"])
            times = [row["time"] for row in events]
            self.assertEqual(times, sorted(times))
            tail = TRIAL["events"][1] if run is trial else BACKUP["journal"]
            verified, applied, compared, ready = events[1:5] if run is trial else events[:4]
            for key in ("snapshot", "cutoff", "transactions"):
                self.assertEqual(verified[key], tail[key])
            self.assertLessEqual(verified["cutoff"], times[0])
            self.assertEqual(set(verified["backup_sha256"]), {"files", "rdb", "dump"})
            self.assertEqual(applied["final_sequence"], sequence)
            self.assertEqual((compared["groups"], compared["queue_idle"]), (24, True))
            self.assertEqual((ready["http"], ready["attempts"], ready["seconds"], ready["published"]),
                             (200, attempts, seconds, False))
            self.assertEqual(events[-2]["services"], 8)

    def test_client_window_and_expiry(self):
        window = OBS["window"]
        self.assertEqual(window["version"], REPORT["prior"])
        self.assertEqual(window["checks_exit_codes"], [0, 0, 0])
        self.assertEqual((window["completed"], window["current"], window["readiness"], window["alerts"]),
                         (True, True, "READY", []))
        self.assertIs(window["operator_notified"], False)
        self.assertEqual((window["tls"], window["websocket"], window["services"], window["redis"]),
                         ("TLSv1.3", 101, 8, ["PONG", "PONG"]))
        self.assertEqual((window["jobs"], window["scheduled"], window["messenger_outbox_age_s"]), (44, 44, 0))
        self.assertEqual(window["requests"], [9, 12, 12, 12, 12])
        self.assertEqual((sum(window["requests"]), window["total"], window["errors_5xx"],
                          window["transport_errors"], window["invalid_replies"]), (57, 57, 0, 0, 0))
        self.assertEqual(window["client_latency_ms"], dict(p50=104, p95=1898, p99=6657))
        self.assertEqual(window["per_minute_p95_ms"], [6657, 634, 238, 241, 324])
        self.assertEqual(sum(ms > 1000 for ms in window["per_minute_p95_ms"]), 1)
        end = datetime.fromisoformat(window["end_utc"]).timestamp()
        tail = BACKUP["journal"]
        expired = OBS["freshness_after"]
        self.assertTrue(tail["cutoff"] <= end - 300 < end < tail["backup_due"] < tail["binlog_due"] <= expired["now"])
        self.assertEqual(expired["alerts"], EXPIRED)

    def test_local_receipts_and_recovery(self):
        expected = {}
        health = [row for row in BACKUP["faults"]["events"] if row["event"] == "health"]
        steps = ["before", "db", "db_restored", "redis-queue", "redis-queue_restored"]
        self.assertEqual([row["step"] for row in health], steps)
        alarms = {"db": ["LIVENESS", "DATABASE"], "redis-queue": ["QUEUE"]}
        for row in health:
            step = row["step"]
            db, queue = step != "db", step != "redis-queue"
            self.assertEqual((row["db"], row["queue"], row["live"], row["http"]),
                             (db, queue, db, 200 if db else None))
            self.assertEqual(row["readiness"], "DEGRADED" if db and queue else "NOT_READY")
            expected[step] = alarms.get(step, []) + ["BACKGROUND"]
            self.assertEqual(row["alerts"], expected[step])
        outbox = OBS["outbox"]
        self.assertEqual(outbox, dict(initial_s=0, delayed_s=305, elapsed_s=305.352, after_rollback_s=0,
                                      transport_enabled=False))
        for key in ("initial_s", "delayed_s", "after_rollback_s"):
            expected[key] = ["OUTBOX_LAG"] if outbox[key] > 300 else []
        local = dict(expiring=["TLS_EXPIRING"], expired=["LIVENESS", "TLS_EXPIRING"], renewed=[],
                     http=["HTTP_5XX", "LATENCY"], expired_archive=EXPIRED)
        for receipt, alerts in ((OBS["freshness_after"]["qa"], {"freshness": EXPIRED}),
                                (OBS["lag_and_dependency_receipt"], expected), (OBS["local_scenarios"], local)):
            self.assertEqual(receipt, dict(transport="private Unix socketpair / datagram", acknowledged=len(alerts),
                                          alert_frames=sum(bool(v) for v in alerts.values()), operator_notified=False,
                                          received=alerts))


if __name__ == "__main__":
    unittest.main()
