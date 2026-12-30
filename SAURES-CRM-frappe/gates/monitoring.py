"""NFR-10 evaluation of aggregate local observations. No request payloads or delivery."""
from dataclasses import dataclass
from itertools import islice

# NFR-03, server-side latency per operation, excluding third-party calls.
SLO_MS = {"read": 500, "write": 800, "dedup": 800, "search": 1000}


@dataclass(frozen=True)
class Minute:
    end: int
    requests: int
    errors_5xx: int
    p95_ms: int


def service_health(*, live, db, queue, optional):
    """Immediate probes are independent of the five-minute HTTP window."""
    if any(type(x) is not bool for x in (live, db, queue, optional)):
        raise ValueError("Boolean health probes required")
    failures = [name for name, ok in (("LIVENESS", live), ("DATABASE", db),
                ("QUEUE", queue), ("BACKGROUND", optional)) if not ok]
    ready = live and db and queue
    status = "NOT_READY" if not ready else ("READY" if optional else "DEGRADED")
    return {"live": live, "readiness": status, "alerts": failures}


def evaluate(*, now, live, db, queue, optional, outbox_seconds, backup_due, binlog_due,
             tls_expires, operation, minutes):
    """Use the last five complete UTC minutes for one operation class."""
    health = service_health(live=live, db=db, queue=queue, optional=optional)
    if any(type(x) is not int or x < 0 for x in (now, outbox_seconds, backup_due, binlog_due, tls_expires)):
        raise ValueError("Missing or invalid deadline")
    if operation not in SLO_MS:
        raise ValueError("Unknown operation class")
    minutes = tuple(islice(minutes, 6))  # Bound iterators and retain one extra row to reject oversized windows.
    end = now - now % 60
    if [m.end for m in minutes] != list(range(end - 240, end + 1, 60)):
        raise ValueError("Incomplete, repeated or stale window")
    for m in minutes:
        if (any(type(v) is not int or v < 0 for v in (m.end, m.requests, m.errors_5xx, m.p95_ms))
                or m.errors_5xx > m.requests or (not m.requests and m.p95_ms)):
            raise ValueError("Invalid aggregate")

    alerts = {
        "OUTBOX_LAG": outbox_seconds > 300,
        "BACKUP_MISSING": backup_due <= now,
        "BINLOG_MISSING": binlog_due <= now,
        "TLS_EXPIRING": tls_expires - now < 14 * 86400,
        "HTTP_5XX": all(m.errors_5xx * 100 > 2 * m.requests for m in minutes),
        "LATENCY": all(m.p95_ms > 2 * SLO_MS[operation] for m in minutes),
        "NO_TRAFFIC": any(not m.requests for m in minutes),
    }
    health["operation"] = operation
    # A recovered last ping cannot validate an earlier minute with no replies.
    if alerts["NO_TRAFFIC"]:
        health["readiness"] = "NOT_READY"
    health["alerts"].extend(key for key, active in alerts.items() if active)
    return health


def drill():
    now = 1800000000

    def scenario(errors=0, p95=500, **changes):
        sample = dict(now=now, live=True, db=True, queue=True, optional=True, outbox_seconds=0,
                      backup_due=now + 1, binlog_due=now + 1, tls_expires=now + 30 * 86400,
                      operation="read", minutes=[Minute(now - 60*i, 100, errors, p95) for i in range(4, -1, -1)])
        return evaluate(**{**sample, **changes})

    return {"healthy": scenario(), "db_down": scenario(db=False), "queue_down": scenario(queue=False),
            "optional_down": scenario(optional=False), "oldest_pending": scenario(outbox_seconds=301),
            "server_errors": scenario(errors=3), "slow": scenario(p95=1001),
            "backup_missed": scenario(backup_due=now-1), "binlog_missed": scenario(binlog_due=now-1),
            "tls_short": scenario(tls_expires=now+7*86400), "recovered": scenario()}


if __name__ == "__main__":
    import json
    print(json.dumps({"synthetic_only": True, "operator_notified": False, "scenarios": drill()}, indent=2))
