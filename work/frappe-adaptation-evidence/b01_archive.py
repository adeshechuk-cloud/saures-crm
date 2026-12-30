"""Local synthetic B01 restore checks. Keep each rehearsal key outside the repo."""
from collections import Counter
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import stat
import struct
import tarfile
from tempfile import TemporaryDirectory
import time
import zlib

import local

PARTS = ("files", "rdb", "dump", "binlog")
BACKUP_PARTS = PARTS[:-1]
FRESH_SECONDS = 900


def unpack(blob):
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(blob)) as stream:
            data = stream.read(local.MAX_PAYLOAD + 1)
    except (EOFError, OSError, zlib.error) as exc:
        raise ValueError("Invalid compressed payload") from exc
    if not 0 < len(data) <= local.MAX_PAYLOAD:
        raise ValueError("Invalid uncompressed size")
    return data


def checkpoint(dump):
    source = re.findall(rb"(?m)^-- CHANGE MASTER TO MASTER_LOG_FILE='b01-bin\.(\d+)', MASTER_LOG_POS=(\d+);$", dump)
    base = re.findall(rb"(?m)^-- SET GLOBAL gtid_slave_pos='0-11-(\d+)';$", dump)
    if len(source) != 1 or len(base) != 1:
        raise ValueError("Missing or ambiguous dump checkpoint")
    return (*source[0], int(base[0]))


def verify_replay(parts):
    # pre-stage11-recovery.py writes DDL and row 1, rotates, then writes row 2.
    # Only this fenced MariaDB 11.8 B01 rehearsal (domain 0, server 11) is eligible.
    suffix, pos, previous = checkpoint(unpack(parts["dump"]))
    replay = unpack(parts["binlog"])
    rotate = re.findall(rb"(?m)^#.*\tRotate to (\S+) +pos: (\d+)$", replay)
    next_file = b"b01-bin.%06d" % (int(suffix) + 1)
    if rotate != [(next_file, b"4")]:
        raise ValueError("Discontinuous binlog rotation")
    first, last = replay.split(b"\tRotate to ", 1)
    expected = [str(previous + i).encode() for i in (1, 2, 3)]
    for segment, seq in ((first, expected[:2]), (last, expected[2:])):
        events = re.findall(rb"(?m)^#.*\tGTID (\S+) ", segment)
        statements = re.findall(rb"@@session\.gtid_seq_no=(\d+)", segment)
        if (events != [b"0-11-" + n for n in seq] or statements != seq
                or segment.count(b"\tWrite_rows:") != 1 or segment.count(b"\nBINLOG '") != 2
                or segment.count(b"\tStart: binlog ") != 1 or segment.count(b"\nCOMMIT/*!*/;") != 1):
            raise ValueError("Discontinuous binlog transactions")
    if (not re.search(rb"(?m)^# at " + pos + rb"\n#.*\tGTID 0-11-\d+ ddl ", first)
            or re.findall(rb"\tGtid list \[(.*?)\]", last) != [b"0-11-" + expected[1]]
            or b"\n# End of log file\n" not in last):
        raise ValueError("Inconsistent binlog checkpoint")


def part_names(archive):
    if not re.fullmatch('(?:restore|backup)-[0-9a-f]{10}', archive.name):
        raise ValueError("Invalid rehearsal directory")
    return BACKUP_PARTS if archive.name.startswith("backup-") else PARTS


def site_config(files):
    try:
        with tarfile.open(fileobj=io.BytesIO(unpack(files)), mode="r:") as tar:
            names = set()
            for member in tar:
                if (not (member.isreg() or member.isdir()) or member.name in names
                        or member.name.startswith("/") or ".." in Path(member.name).parts):
                    raise ValueError("Unsafe backup member")
                names.add(member.name)
            cfg = json.load(tar.extractfile("saures-test.localhost/site_config.json"))
    except (KeyError, tarfile.TarError, AttributeError, EOFError) as exc:
        raise ValueError("Invalid backup site archive") from exc
    if not isinstance(cfg, dict):
        raise ValueError("Invalid backup site")
    return cfg


def verify_parts(archive, parts, *, owner=None):
    expected = part_names(archive)
    if set(parts) != set(expected):
        raise ValueError("Incomplete archive")
    if expected == PARTS:
        verify_replay(parts)
    if expected == BACKUP_PARTS or owner is not None:
        dump = unpack(parts["dump"])
        if expected == BACKUP_PARTS:
            checkpoint(dump)
        cfg = site_config(parts["files"])
        token = cfg.get("saures_local_owner")
        dbname = cfg.get("db_name")
        if (cfg.get("saures_b01") != 1 or not isinstance(token, str) or not re.fullmatch("[a-f0-9]{64}", token)
                or (owner is not None and token != owner)
                or dbname != "saures_test_" + token[:12] or (cfg.get("db_user") or dbname) != dbname
                or not isinstance(cfg.get("db_password"), str)
                or not re.fullmatch("[a-zA-Z0-9]+", cfg.get("db_password") or "")
                or re.findall(rb"(?m)^USE `([^`]+)`;$", dump) != [dbname.encode()]
                or not re.search(rb"(?m)^CREATE TABLE `tabUser` \(", dump)
                or not re.search(rb"\n-- Dump completed on [^\n]+\n?\Z", dump)
                or not re.match(rb"REDIS\d{4}", parts["rdb"]) or parts["rdb"][-9:-8] != b"\xff"):
            raise ValueError("Invalid backup payload")


def key_file(archive):
    part_names(archive)
    vault = Path.home() / ".saures-b01-keys"
    vault.mkdir(mode=0o700, exist_ok=True)
    if vault.resolve() != vault or vault.stat().st_uid != os.getuid() or vault.stat().st_mode & 0o077:
        raise ValueError("Require a private rehearsal key directory")
    return vault / archive.name


def capture_lock(archive, lock):
    path = local.checked(archive / "capture.bin")
    if not path.is_file():
        raise ValueError("Invalid recovery timestamp file")
    with path.open("rb") as f:
        raw = f.read(17)
    if len(raw) != 16:
        raise ValueError("Invalid recovery timestamps")
    snapshot, cutoff = struct.unpack(">QQ", raw)
    if not 0 < snapshot <= cutoff <= int(time.time()):
        raise ValueError("Invalid recovery interval")
    if part_names(archive) == BACKUP_PARTS and snapshot != cutoff:
        raise ValueError("A full backup cannot claim a replay interval")
    return dict(lock, snapshot=snapshot, cutoff=cutoff)


def write_parts(archive, lock, parts, snapshot, cutoff):
    verify_parts(archive, parts)
    with local.checked(archive / "capture.bin").open("xb") as f:
        f.write(struct.pack(">QQ", snapshot, cutoff))
    lock = capture_lock(archive, lock)
    if (lock["snapshot"], lock["cutoff"]) != (snapshot, cutoff):
        raise ValueError("Recovery timestamps changed")
    phrase = secrets.token_urlsafe(32)
    with os.fdopen(os.open(key_file(archive), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as f:
        f.write(phrase)
        f.flush()
        os.fsync(f.fileno())
    for name in part_names(archive):
        path = local.checked(archive / (name + ".sfrappe"))
        with path.open("xb") as f:
            f.write(local.seal(parts[name], phrase, dict(lock, part=name, archive=archive.name)))
    return phrase


def read_key(archive):
    key = key_file(archive)
    info = key.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Unsafe rehearsal key")
    return key.read_text()


def read_parts(archive, lock, *, owner=None):
    lock = capture_lock(archive, lock)
    phrase = read_key(archive)
    result = {}
    for name in part_names(archive):
        path = local.checked(archive / (name + ".sfrappe"))
        if not path.is_file() or path.stat().st_size > local.MAX_PAYLOAD + 128:
            raise ValueError("Invalid archive part")
        result[name] = local.unseal(path.read_bytes(), phrase, dict(lock, part=name, archive=archive.name))
    verify_parts(archive, result, owner=owner)
    return result, lock["snapshot"], lock["cutoff"]


def expected_owner(folder, image, owner):
    # Offline archive test copies may be detached. A live B01 directory never is.
    path = folder / "owner.json"
    if path.is_symlink() or path.exists() or folder == local.STATE / ("b01-" + image[7:19]):
        record = local.read_json(path)
        if (not isinstance(record, dict) or record.get("kind") != "b01"
                or record.get("stage") != "ready" or record.get("image_id") != image
                or not record.get("token") or (owner is not None and owner != record["token"])):
            raise ValueError("Wrong archive owner")
        owner = record["token"]
    if owner is not None and (not isinstance(owner, str) or not re.fullmatch("[a-f0-9]{64}", owner)):
        raise ValueError("Invalid archive owner")
    return owner


def read_snapshot(folder, image, snapshot, *, backup_only=False, owner=None):
    """Require exactly one authentic capture, even if neighbours are incomplete."""
    owner = expected_owner(folder, image, owner)
    lock = dict(app_id=image, app_tag=image)
    match = None
    for archive in folder.glob("backup-*" if backup_only else "restore-*"):
        try:
            if archive.is_symlink() or not archive.is_dir() or capture_lock(archive, lock)["snapshot"] != snapshot:
                continue
            parts, start, cutoff = read_parts(archive, lock, owner=owner)
        except (OSError, ValueError, local.Blocked):
            continue
        if start != snapshot:
            raise ValueError("Snapshot changed during selection")
        if match is not None:
            raise ValueError("Ambiguous B01 snapshot")
        match = archive, parts, start, cutoff
    if match is None:
        raise ValueError("No valid B01 snapshot")
    return match


def publish_backup(folder, lock, parts, snapshot):
    """Only publish a fully read-back, fresh snapshot. Never touch a prior generation."""
    name = "backup-" + secrets.token_hex(5)
    with TemporaryDirectory(dir=local.checked(folder), prefix=".pending-") as tmp:
        stage = Path(tmp) / name
        stage.mkdir(mode=0o700)
        write_parts(stage, lock, parts, snapshot, snapshot)
        if read_parts(stage, lock) != (parts, snapshot, snapshot):
            raise ValueError("Full backup read-back mismatch")
        if not snapshot <= time.time() < snapshot + FRESH_SECONDS:
            raise ValueError("Full backup expired during verification")
        stage.rename(local.checked(folder / name))
    return name


ROW_EVENTS = (b"Annotate_rows", b"Table_map", b"Write_rows", b"Update_rows", b"Delete_rows")
SAVEPOINT = re.compile(rb"SAVEPOINT `[a-zA-Z0-9_]{10}`")


def savepoint_digest(event, database):
    """B01 MariaDB QUERY_EVENT. Only the framework's named transaction marker is allowed."""
    if len(event) < 37 or event[4] != 2:
        raise ValueError("Missing physical Query header")
    db_len, error, status_len = struct.unpack_from("<BHH", event, 27)
    boundary = 32 + status_len + db_len
    if (error or boundary >= len(event)-4 or event[boundary] != 0
            or event[32+status_len:boundary] != database):
        raise ValueError("Invalid physical Query header")
    statement = event[boundary+1:-4]
    if not SAVEPOINT.fullmatch(statement):
        raise ValueError("Unsupported physical Query")
    return hashlib.sha256(statement).hexdigest().encode()


def verify_savepoint(body, digest):
    """Check mariadb-binlog's session preamble and single SQL line against the raw event."""
    lines = body.strip().splitlines()
    while lines and re.fullmatch(rb"# at [0-9]+", lines[-1]):
        lines.pop()
    if (len(lines) < 3 or lines[-1] != b"/*!*/;" or not SAVEPOINT.fullmatch(lines[-2])
            or hashlib.sha256(lines[-2]).hexdigest().encode() != digest
            or not re.fullmatch(rb"SET TIMESTAMP=\d+(?:\.\d+)?/\*!\*/;", lines[0])):
        raise ValueError("Invalid savepoint statement")
    numeric = set(b"""pseudo_thread_id foreign_key_checks sql_auto_is_null unique_checks autocommit
                  check_constraint_checks explicit_defaults_for_timestamp sql_if_exists system_versioning_insert_history
                  sql_mode auto_increment_increment auto_increment_offset collation_connection collation_server
                  lc_time_names""".split())
    seen = set()
    for line in lines[1:-2]:
        if line == rb"/*!\C utf8mb4 *//*!*/;" and b"charset" not in seen:
            seen.add(b"charset")
            continue
        if not line.startswith(b"SET ") or not line.endswith(b"/*!*/;"):
            raise ValueError("Unexpected savepoint session setting")
        for setting in line[4:-6].split(b","):
            item = re.fullmatch(rb"@@session\.(\w+)=(\w+)", setting.strip())
            if not item or item[1] in seen:
                raise ValueError("Invalid or duplicate savepoint setting")
            key, value = item.groups()
            if not ((key in numeric and value.isdigit())
                    or (key == b"character_set_client" and value == b"utf8mb4")
                    or (key == b"collation_database" and value.upper() == b"DEFAULT")):
                raise ValueError("Unsupported savepoint setting")
            seen.add(key)


def event_index(name, start, stop, rows, raw, *, database=None):
    """Keep only the server's physical coordinates and types, never SHOW's Info column."""
    result = []
    for row in rows.splitlines():
        fields = row.split(b"\t", 5)
        if len(fields) < 5 or fields[0] != name.encode() or fields[3] != b"11" or int(fields[1]) > stop:
            raise ValueError("Invalid server binlog event")
        pos, kind, end = int(fields[1]), fields[2].removesuffix(b"_v1"), int(fields[4])
        if pos == stop:
            break
        if (not re.fullmatch(rb"[A-Za-z_]+", kind) or (result and pos <= result[-1][0])
                or (end == 0 and kind not in ROW_EVENTS and kind != b"Query")):
            raise ValueError("Unexpected server binlog event")
        result.append((pos, kind, end))
    if not result or result[0][0] != start or result[-1][2] != stop or len(raw) != stop-start:
        raise ValueError("Missing server binlog boundary")
    output = []
    for i, (pos, kind, end) in enumerate(result):
        physical = result[i+1][0] if i+1 < len(result) else stop
        if end not in (0, physical) or physical-pos < 23:
            raise ValueError("Server binlog discontinuity")
        event = raw[pos-start:physical-start]
        server, length, logged_end = struct.unpack_from("<III", event, 5)
        crc, = struct.unpack_from("<I", event, len(event)-4)
        if server != 11 or length != len(event) or logged_end != end or zlib.crc32(event[:-4]) != crc:
            raise ValueError("Invalid physical binlog event size or CRC32")
        if (event[4] == 2) != (kind == b"Query"):
            raise ValueError("Mismatched Query type")
        suffix = b" " + savepoint_digest(event, database) if kind == b"Query" else b""
        output.append(b"-- B01 event %s %d %d %s %08x%s\n" % (name.encode(), pos, physical, kind, crc, suffix))
    return b"".join(output)


def verify_tail(parts, payload):
    """Restricted B01 ROW replay from the full backup through a committed GTID."""
    suffix, pos, seq = checkpoint(unpack(parts["dump"]))
    header, _, replay = unpack(payload).partition(b"\n")
    end = re.fullmatch(rb"-- B01 cutoff b01-bin\.(\d{6}) (\d+) 0-11-(\d+)", header)
    if not end or not re.fullmatch(rb"\d{6}", suffix) or b"\n# End of log file\n" not in replay:
        raise ValueError("Missing binlog boundary")
    last, offset, final = map(int, end.groups())
    first, start, base = int(suffix), int(pos), seq
    segments = re.split(rb"(?m)^# at 4\n(?=#[^\n]*\tStart: binlog v 4)", replay)
    if not 0 <= last-first < 8 or len(segments) != last-first+2 or final <= base:
        raise ValueError("Missing binlog segment or transaction")
    for index, segment in enumerate(segments[1:], first):
        headers = list(re.finditer(rb"(?m)^#[^\n]*server id\s+(\d+)\s+end_log_pos\s+(\d+)\s+"
                                  rb"CRC32 0x[\da-fA-F]{8}[ \t]+(\S[^\n]*)", segment))
        events = [match.groups() for match in headers]
        if not events or not events[0][2].startswith(b"Start: binlog v 4"):
            raise ValueError("Missing binlog format description")
        if index > first and re.findall(rb"\tGtid list \[(.*?)\]", segment) != [b"0-11-%d" % seq]:
            raise ValueError("Bad binlog rotation GTID")
        starts = list(map(int, re.findall(rb"(?m)^# at (\d+)$", segment)))
        positions = [int(e[1]) for e in events]
        proof = re.findall(rb"(?m)^-- B01 event b01-bin\.%06d (\d+) (\d+) ([A-Za-z_]+) ([a-f0-9]{8})(?: ([a-f0-9]{64}))?$" % index, segments[0])
        if proof or 0 in positions or any(detail.startswith(b"Query") for _, _, detail in events):
            checksums = re.findall(rb"(?m)^#[^\n]*end_log_pos\s+\d+\s+CRC32 0x([\da-fA-F]{8})", segment)
            if index > first and proof and checksums:
                if proof[0] != (b"4", events[0][1], b"Format_desc", checksums[0].lower(), b""):
                    raise ValueError("Missing physical format description")
                proof = proof[1:]
            if len(proof) != len(starts) or len(starts)+1 != len(events) or len(checksums) != len(events):
                raise ValueError("Missing physical binlog positions")
            for i, (begin, finish, kind, checksum, digest) in enumerate(proof, 1):
                expected_type = events[i][2].split(b":")[0].split()[0]
                expected_type = {b"Gtid": b"Gtid_list", b"Binlog": b"Binlog_checkpoint"}.get(expected_type, expected_type)
                if (int(begin) != starts[i-1] or int(finish)-int(begin) < 23
                        or kind.lower() != expected_type.lower() or checksums[i].lower() != checksum
                        or bool(digest) != (kind == b"Query")
                        or (positions[i] != int(finish) and not (positions[i] == 0 and kind in (*ROW_EVENTS, b"Query")))):
                    raise ValueError("Physical binlog event mismatch")
                positions[i] = int(finish)
        expected = positions[:-1]
        if index == first and expected:
            expected[0] = start
        if (any(server != b"11" for server, _, _ in events) or starts != expected
                or any(a >= b for a, b in zip(starts, positions[1:]))):
            raise ValueError("Binlog position discontinuity")
        if sum(detail.startswith(b"Rotate to ") for _, _, detail in events) != int(index < last):
            raise ValueError("Unexpected binlog rotation")
        if index < last:
            if not re.fullmatch(rb"Rotate to b01-bin\.%06d +pos: 4" % (index+1), events[-1][2]):
                raise ValueError("Binlog rotation mismatch")
        elif positions[-1] != offset or not events[-1][2].startswith(b"Xid = "):
            raise ValueError("Uncommitted binlog boundary")
        txn = None
        tables = set()
        for i, (_, _, detail) in enumerate(events[1:], 1):
            body = segment[headers[i].end():headers[i+1].start() if i+1 < len(headers) else len(segment)]
            if detail.startswith(b"GTID "):
                if (txn is not None or not re.match(rb"GTID 0-11-%d trans\b" % (seq+1), detail)
                        or not re.search(rb"(?m)^START TRANSACTION\s*/\*!\*/;$", body)):
                    raise ValueError("GTID gap or unsupported transaction")
                seq += 1
                txn = "begin"
            elif re.match(rb"Query\s", detail) and txn in ("begin", "done"):
                if re.findall(rb"\berror_code=(\S+)", detail) != [b"0"]:
                    raise ValueError("Failed savepoint")
                verify_savepoint(body, proof[i-1][-1])
            elif detail.startswith(b"Table_map: ") and txn is not None:
                table = re.search(rb"\bmapped to number (\d+)\b", detail)
                if not table:
                    raise ValueError("Missing table map number")
                tables.add(table[1])
                txn = "table"
            elif detail.startswith((b"Write_rows:", b"Update_rows:", b"Delete_rows:")) and txn in ("table", "rows"):
                table = re.search(rb"\btable id (\d+)\b", detail)
                if not table or table[1] not in tables:
                    raise ValueError("Row event without matching table map")
                txn = "rows"
                if b"STMT_END_F" in detail:
                    if b"\nBINLOG '" not in body:
                        raise ValueError("Missing ROW payload")
                    tables.clear()
                    txn = "done"
            elif detail.startswith(b"Xid = ") and txn == "done":
                if b"\nCOMMIT/*!*/;" not in body:
                    raise ValueError("Missing binlog commit")
                txn = None
            elif not ((detail.startswith(b"Annotate_rows:") and txn in ("begin", "done")) or
                      (txn is None and detail.startswith((b"Gtid list ", b"Binlog checkpoint ", b"Rotate to ")))):
                raise ValueError("Unsupported or incomplete ROW event")
        if txn is not None:
            raise ValueError("Uncommitted binlog transaction")
    numbers = re.findall(rb"@@session\.gtid_seq_no=(\d+)", replay)
    blocks = re.findall(rb"(?m)^BINLOG '([A-Za-z0-9+/=\r\n]+)'/\*!\*/;$", replay)
    if (seq != final or len(numbers) != final-base or any(int(n) != base+i for i, n in enumerate(numbers, 1))
            or replay.count(b"\nSTART TRANSACTION") != final-base
            or replay.count(b"\nCOMMIT/*!*/;") != final-base
            or len(blocks) != replay.count(b"\nBINLOG '") or any(not block.strip() for block in blocks)
            or len(blocks) < final-base+len(segments)-1):
        raise ValueError("Incomplete binlog replay")
    return final-base


def tail_lock(archive, lock, parts, snapshot, cutoff):
    if (part_names(archive) != BACKUP_PARTS or not snapshot <= cutoff < snapshot + FRESH_SECONDS
            or cutoff > time.time()
            or capture_lock(archive, lock)["snapshot"] != snapshot):
        raise ValueError("Binlog does not match a current backup")
    digests = {name: hashlib.sha256(parts[name]).hexdigest() for name in BACKUP_PARTS}
    return dict(lock, part="binlog", archive=archive.name, snapshot=snapshot, cutoff=cutoff, backup=digests)


def read_tail(archive, lock, parts, snapshot, cutoff, *, staged=None):
    path = local.checked(staged or archive / f"binlog-{cutoff}.sfrappe")
    if not path.is_file() or path.stat().st_size > local.MAX_PAYLOAD + 128:
        raise ValueError("Invalid binlog part")
    meta = tail_lock(archive, lock, parts, snapshot, cutoff)
    payload = local.unseal(path.read_bytes(), read_key(archive), meta)
    verify_tail(parts, payload)
    return payload


def publish_tail(archive, lock, parts, snapshot, cutoff, payload):
    transactions = verify_tail(parts, payload)
    meta = tail_lock(archive, lock, parts, snapshot, cutoff)
    path = local.checked(archive / f"binlog-{cutoff}.sfrappe")
    with TemporaryDirectory(dir=local.checked(archive), prefix=".pending-") as tmp:
        stage = Path(tmp) / path.name
        with stage.open("xb") as f:
            f.write(local.seal(payload, read_key(archive), meta))
            f.flush()
            os.fsync(f.fileno())
        if read_tail(archive, lock, parts, snapshot, cutoff, staged=stage) != payload:
            raise ValueError("Binlog read-back mismatch")
        if not cutoff <= time.time() < snapshot + FRESH_SECONDS:
            raise ValueError("Backup expired during binlog read-back")
        os.link(stage, path)
    return transactions


def tail_deadline(archive, lock, parts, snapshot):
    for path in sorted(archive.glob("binlog-*.sfrappe"), reverse=True):
        match = re.fullmatch(r"binlog-([1-9]\d{9})\.sfrappe", path.name)
        if not match:
            continue
        try:
            cutoff = int(match[1])
            read_tail(archive, lock, parts, snapshot, cutoff)
            return cutoff + FRESH_SECONDS
        except (OSError, ValueError, local.Blocked):
            continue
    return 0


def _deadlines(folder, image, *, backup_only, owner):
    # Rank by capture time, never by the order directories were copied.
    # Only a fully authenticated generation can supply either deadline.
    lock = dict(app_id=image, app_tag=image)
    now = int(time.time())
    candidates = []
    for archive in folder.glob("backup-*" if backup_only else "restore-*"):
        try:
            if archive.is_symlink() or not archive.is_dir():
                continue
            meta = capture_lock(archive, lock)
            if meta["snapshot"] + FRESH_SECONDS <= now:
                continue
            mtimes = [int((archive / (n + ".sfrappe")).stat().st_mtime) for n in part_names(archive)]
            if max(mtimes) <= now <= min(mtimes) + FRESH_SECONDS:
                candidates.append((meta["snapshot"], meta["cutoff"], archive))
        except (OSError, ValueError, local.Blocked):
            continue
    counts = Counter(start for start, _, _ in candidates)
    best_cutoff = 0
    for start, end, archive in sorted(candidates, reverse=True):
        try:
            if backup_only and counts[start] != 1:
                continue
            # A rehearsal begun earlier can end later. Only skip it if an
            # authenticated newer base already covers at least that cutoff.
            if not backup_only and end <= best_cutoff:
                continue
            parts, snapshot, cutoff = read_parts(archive, lock, owner=owner)
            if (start, end) == (snapshot, cutoff) and snapshot + FRESH_SECONDS > time.time():
                due = tail_deadline(archive, lock, parts, snapshot) if backup_only else cutoff + FRESH_SECONDS
                yield snapshot + FRESH_SECONDS, due
                if not backup_only:
                    best_cutoff = cutoff
        except (OSError, ValueError, local.Blocked):
            continue


def deadlines(folder, image, *, owner=None, for_window=False):
    # A fresh full snapshot says nothing about continuous binlog coverage.
    owner = expected_owner(folder, image, owner)
    verified = [*_deadlines(folder, image, backup_only=True, owner=owner),
                *_deadlines(folder, image, backup_only=False, owner=owner)]
    now = time.time()
    # A reusable observation cannot reauthenticate the archive at read time.
    # Limit each tail by its own base *before* comparing generations. A point
    # measurement (--freshness) still reports the original capture deadlines.
    if for_window:
        verified = [(base, min(base, due)) for base, due in verified]
    return (max((base for base, _ in verified if base > now), default=0),
            max((due for base, due in verified if base > now), default=0))
