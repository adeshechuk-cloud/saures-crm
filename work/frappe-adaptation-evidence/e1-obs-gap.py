"""Offline OBS-01 collector regression. All clocks and probe inputs are synthetic."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import runpy
import ssl
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1] / "SAURES-CRM-frappe"
sys.path[:0] = [str(ROOT / "infra"), str(ROOT / "gates")]
measure = runpy.run_path(str(HERE / "pre-stage11-obs.py"))["measure"]
PROJECT = "saures-frappe-0123456789ab"
OWNER = "a" * 64
IDS = {s: s for s in ("db", "redis-cache", "redis-queue", "worker", "scheduler", "backend", "websocket", "frontend")}
STATS = [f"{PROJECT}-{service}-1 0.00% 32.91MiB / 3.825GiB" for service in IDS]


class Clock:
    now = 0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def window(outcomes, *, directory=HERE, record=None, archive=None):
    clock = Clock()
    reports = {}
    record = record or {"project": PROJECT, "image_id": "fixture", "token": OWNER}
    engine = Mock(directory=directory)
    engine.call.return_value = "\n".join(STATS).replace(PROJECT, record["project"])
    probes = []

    def ping(_):
        probes.append(clock.now)
        outcome = outcomes.get(clock.now, 200)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome, 10

    def deadlines(folder, image, *, owner, for_window):
        assert for_window is True
        if owner != OWNER:
            raise AssertionError("Missing owner binding")
        return 900, 900

    fake = dict(time=clock, ping=ping, test_tls=lambda _: (None, 30 * 86400),
                health=lambda *_: (True, "PONG", "PONG", True, True, 0, 300),
                b01_archive=archive or SimpleNamespace(deadlines=deadlines),
                local=SimpleNamespace(save_new=reports.__setitem__, read_json=reports.__getitem__))
    with patch.dict(measure.__globals__, fake), redirect_stdout(StringIO()) as stream, \
         patch.object(measure.__globals__["b01"], "verify_inventory", return_value=IDS):
        measure(engine, record, 5)
    if probes != [0, *range(60, 360, 5)]:
        raise AssertionError("Unexpected probe schedule")
    result, = reports.values()
    rows = [json.loads(line) for line in stream.getvalue().splitlines()]
    return result, [row for row in rows if "end" in row]


class Gap(unittest.TestCase):
    def check_window(self, outcomes, *, lost, errors, alerts):
        report, rows = window(outcomes)
        self.assertEqual(report["transport_errors"], sum(lost))
        self.assertEqual([r["end"] for r in rows], list(range(120, 361, 60)))
        self.assertEqual([r["requests"] for r in rows], [12 - n for n in lost])
        self.assertEqual([r["errors_5xx"] for r in rows], errors)
        self.assertEqual([r["p95_ms"] for r in rows], [0 if n == 12 else 10 for n in lost])
        live = "LIVENESS" not in alerts
        self.assertEqual(report["assessment"], dict(live=live, readiness="READY" if live else "NOT_READY",
                                                    operation="read", alerts=alerts))

    def transport(self, outcomes, alerts):
        self.check_window(outcomes, lost=[0, 0, 0, 0, len(outcomes)], errors=[0]*5, alerts=alerts)

    def test_last_half_minute_unreachable(self):
        self.transport({t: TimeoutError() for t in range(330, 360, 5)}, ["LIVENESS"])

    def test_recovers_in_same_minute(self):
        self.transport({t: TimeoutError() for t in range(325, 355, 5)}, [])

    def test_entire_last_minute_unreachable(self):
        self.transport({t: TimeoutError() for t in range(300, 360, 5)}, ["LIVENESS", "NO_TRAFFIC"])

    def test_last_tls_error(self):
        self.transport({355: ssl.SSLCertVerificationError("synthetic TLS failure")}, ["LIVENESS"])

    def test_last_network_error(self):
        self.transport({355: OSError("synthetic network failure")}, ["LIVENESS"])

    def test_last_503(self):
        self.check_window({355: 503}, lost=[0]*5, errors=[0, 0, 0, 0, 1], alerts=["LIVENESS"])

    def test_sustained_network_errors_do_not_count_as_http(self):
        self.check_window({t: OSError() for t in range(115, 360, 60)},
                          lost=[1]*5, errors=[0]*5, alerts=["LIVENESS"])

    def test_sustained_503(self):
        self.check_window({t: 503 for t in range(115, 360, 60)},
                          lost=[0]*5, errors=[1]*5, alerts=["LIVENESS", "HTTP_5XX"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
