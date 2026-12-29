"""Re-evaluate one measured B01 HTTP window with measured inputs and a local QA receiver."""
import hashlib
import json
from pathlib import Path
import re
import runpy
import sys
import time

sys.path[:0] = [str(Path("infra").resolve()), str(Path("gates").resolve())]
import b01_archive
import local
import monitoring

HERE = Path(__file__).resolve().parent


def read(name):
    return json.loads((reports / name).read_bytes())


def sample():
    folder = local.STATE / ("b01-" + image[7:19])
    owner = local.read_json(folder / "owner.json")
    assert owner["image_id"] == image and owner["stage"] == "ready" and owner["kind"] == "b01"
    assert re.fullmatch("[0-9a-f]{64}", owner["token"])
    backup, binlog = b01_archive.deadlines(folder, image, owner=owner["token"])
    return dict(image=image, project=owner["project"], now=int(time.time()), backup_due=backup, binlog_due=binlog)


def evaluate():
    # The events are a comparison against one complete observation window.
    # Only 'recovered' is the simultaneous reading. No timestamps are moved.
    obs, before, after = read("obs.json"), read("before.json"), read("age.json")
    outbox, services = read("outbox.json"), read("services.json")
    assert image == obs["image"] == before["image"] == after["image"] == services["image"]
    assert obs["project"] == before["project"] == after["project"] == services["project"]
    report = obs["report"]
    health = obs["health"]
    assert health["mysql"].startswith("11.8.10-MariaDB-") and health["queue"] == health["cache"] == "PONG"
    assert health["worker_running"] and health["scheduler_running"] and health["worker_jobs_ok"] > 0
    assert health["scheduled_log_entries"] and not report["transport_errors"] and obs["ping_status"] == 200
    assert before["now"] < read("recovery.json")["snapshot"] <= after["now"] <= report["window_epoch"]
    assert outbox["initial_s"] < 10 and outbox["elapsed_s"] >= 305 and outbox["delayed_s"] > 300
    assert outbox["after_rollback_s"] == report["messenger_outbox_age_s"] == 0
    minutes = [monitoring.Minute(**r) for r in obs["minutes"]]

    def assess(age, state):
        return monitoring.evaluate(now=report["window_epoch"], live=True, db=True, queue=True, optional=True,
            outbox_seconds=age, backup_due=state["backup_due"], binlog_due=state["binlog_due"],
            tls_expires=obs["tls"]["expires"], operation="read", minutes=minutes)

    events = {p["step"]: monitoring.service_health(live=p["live"], db=p["db"], queue=p["queue"],
              optional=p["worker"] and p["scheduler"]) for p in services["probes"]}
    events["before_backup"] = assess(0, before)
    events["pending"] = assess(outbox["delayed_s"], after)
    events["recovered"] = assess(outbox["after_rollback_s"], after)
    assert events["before_backup"]["alerts"] == ["BACKUP_MISSING", "BINLOG_MISSING"]
    assert events["pending"]["alerts"] == ["OUTBOX_LAG"]
    assert events["recovered"] == report["assessment"] and not report["assessment"]["alerts"]
    deliver = runpy.run_path(str(HERE / "e1-obs-check.py"))["deliver"]
    return dict(deliver(events), image=image, project=obs["project"], replay=True,
                probes_sha256={f: hashlib.sha256((HERE / f).read_bytes()).hexdigest() for f in (
                    "e1-outbox.py", "pre-stage11-obs.py", "e1-service-drill.py", "e1-obs-check.py",
                    "e1-obs-receipt.py", "e1-res-check.py", "b01_archive.py")})


if __name__ == "__main__":
    if not __debug__ or not re.fullmatch("sha256:[0-9a-f]{64}", sys.argv[1]):
        raise ValueError("Exact image and assertions required")
    image = sys.argv[1]
    if len(sys.argv) == 2:
        print(json.dumps(sample(), indent=2))
    else:
        reports = Path(sys.argv[2])
        print(json.dumps(evaluate(), indent=2))
