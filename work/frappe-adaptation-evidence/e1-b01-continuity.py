"""Read one authenticated B01 backup + journal pair. No promotion or scheduling.

From SAURES-CRM-frappe use --image IMAGE --project PROJECT. Recheck a specific
generation with --snapshot N --cutoff N --pair-sha256 HASH. --for-window
also requires coverage through the next five complete UTC minutes and publication.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(Path.cwd() / "infra")]
import b01
import b01_archive as archive
import local


def require(condition):
    if not condition:
        raise ValueError("Unconfirmed B01 backup pair")


def window_deadline(now, warmup_seconds):
    # pre-stage11-obs.measure starts at the next UTC boundary after warmup.
    # monitoring.evaluate rejects this window as soon as the sixth minute ends.
    first = ((now + warmup_seconds) // 60 + 1) * 60
    return first + 5 * 60 + 60


def fingerprint(root, record, snapshot, cutoff):
    image = record["image_id"]
    folder, parts, start, end = archive.read_snapshot(
        root, image, snapshot, backup_only=True, owner=record["token"])
    require(start == end == snapshot and folder.parent == root
            and archive.part_names(folder) == archive.BACKUP_PARTS and set(parts) == set(archive.BACKUP_PARTS))
    tail = archive.read_tail(folder, dict(app_id=image, app_tag=image), parts, snapshot, cutoff)
    # Pin only after the archive API has authenticated the parts and verified replay.
    identity = dict(image=image, project=record["project"], owner=record["token"], archive=folder.name,
                    snapshot=snapshot, cutoff=cutoff, journal=hashlib.sha256(tail).hexdigest(),
                    parts={k: hashlib.sha256(v).hexdigest() for k, v in parts.items()})
    return hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def inspect_pair(image, project, *, snapshot=None, cutoff=None, pair_sha256=None, warmup_seconds=0):
    require(__debug__ and local.INFRA == Path.cwd() / "infra" and b01.PORT == 18811
            and b01.SITE == "saures-test.localhost" and re.fullmatch("sha256:[0-9a-f]{64}", image)
            and re.fullmatch("saures-frappe-[0-9a-f]{12}", project)
            and type(warmup_seconds) is int and warmup_seconds >= 0)
    started = int(time.time())
    pinned = any(x is not None for x in (snapshot, cutoff, pair_sha256))
    if pinned:
        require(type(snapshot) is int and type(cutoff) is int and 0 < snapshot <= cutoff <= started
                and isinstance(pair_sha256, str) and re.fullmatch("[0-9a-f]{64}", pair_sha256))
    root = local.checked(local.STATE / ("b01-" + image[7:19]))
    record = local.read_json(root / "owner.json")
    require(record["project"] == project and record["image_id"] == image and record["kind"] == "b01"
            and record["stage"] == "ready" and record["restricted"] is True
            and re.fullmatch("[0-9a-f]{64}", record["token"]))

    # Use OBS-01's existing owner, mtime, duplicate and authentication checks.
    # Restrict the search to direct backup-* children, never restore-* or idle-trials.
    ttl = archive.FRESH_SECONDS
    candidates = []
    backup_due = 0
    for base_due, tail_due in archive._deadlines(root, image, backup_only=True, owner=record["token"]):
        base = base_due - ttl
        if pinned and base != snapshot:
            continue
        backup_due = max(backup_due, base_due)
        if tail_due and (not pinned or cutoff <= tail_due - ttl):
            # A newer tail for the same base must never replace a pinned cutoff.
            candidates.append((base, cutoff if pinned else tail_due - ttl))

    if candidates:
        snapshot, cutoff = max(candidates)
        digest = fingerprint(root, record, snapshot, cutoff)
        require(not pinned or pair_sha256 == digest)
        backup_due = snapshot + ttl
    require(local.read_json(root / "owner.json") == record)
    now = int(time.time())
    require(started <= now and (not candidates or 0 < snapshot <= cutoff <= now))
    until = window_deadline(now, warmup_seconds)
    expires = min(backup_due, cutoff + ttl) if candidates else 0
    current = expires > now
    alerts = [] if current else (["BINLOG_MISSING"] if backup_due > now else ["BACKUP_MISSING", "BINLOG_MISSING"])
    result = dict(event="b01_pair", now=now, current=current, pinned=pinned, alerts=alerts,
                  backup_due=backup_due if backup_due > now else 0, binlog_due=expires if current else 0,
                  remaining_s=max(0, expires - now), window_required_s=until - now,
                  window_ready=current and expires >= until)
    if current:
        result.update(snapshot=snapshot, cutoff=cutoff, pair_sha256=digest)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--snapshot", type=int)
    parser.add_argument("--cutoff", type=int)
    parser.add_argument("--pair-sha256")
    parser.add_argument("--for-window", action="store_true")
    parser.add_argument("--warmup-seconds", type=int, default=0)
    args = vars(parser.parse_args())
    for_window = args.pop("for_window")
    try:
        result = inspect_pair(**args)
    except (OSError, local.Blocked, ValueError, TypeError, LookupError, AttributeError):
        result = dict(event="b01_pair", current=False, window_ready=False,
                      backup_due=0, binlog_due=0, alerts=["PROBE_FAILED"])
    print(json.dumps(result, sort_keys=True))
    return 0 if result["window_ready" if for_window else "current"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
