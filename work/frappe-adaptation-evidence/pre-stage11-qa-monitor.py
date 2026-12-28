"""QA replay with synthetic health flags. Only the timing/error aggregates came from B01."""
from pathlib import Path
import json
from monitoring import Minute, evaluate

observations = json.loads(Path(__file__).with_name("pre-stage11-ops.json").read_text())
if not __debug__:
    raise RuntimeError("Assertions required")
assert len(observations["attempts"]) >= 2
for attempt in observations["attempts"][:2]:
    samples = [Minute(**m) for m in attempt["observations"] if "p95_ms" in m]
    assert len(samples) == 5
    end = samples[-1].end
    facts = dict(live=True, db=True, queue=True, optional=True, outbox_seconds=0, backup_due=end+120,
                 binlog_due=end+120, tls_expires=end+86400*30, operation="read", minutes=samples)
    expected = all(m.p95_ms > 1000 for m in samples)
    alerts = evaluate(now=end, **facts)["alerts"]
    assert ("LATENCY" in alerts) == expected
    assert ("HTTP_5XX" in alerts) == all(m.errors_5xx > 0.02*m.requests for m in samples)
    try:
        evaluate(now=end+60, **facts)
    except ValueError:
        pass
    else:
        raise AssertionError("Stale data accepted")
    print("Samples", sum(m.requests for m in samples), "alerts", alerts, "stale data rejected")
