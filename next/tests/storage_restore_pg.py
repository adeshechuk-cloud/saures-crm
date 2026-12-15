"""Restore disposable PostgreSQL and synthetic versioned files.

Optional loopback wire test: SAURES_STORAGE_RCLONE points to a verified rclone
1.72.1 with experimental serve s3 support. It is a test dependency only, uses
throwaway per-process authentication and does not qualify a deployment provider.
Without it, run the portable filesystem fixture with clearly distinct evidence.
"""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import time

from core_pitr_pg import PhysicalRehearsal, SERIES
from storage_integrity import IntegrityError, SNAPSHOT_SQL as MANIFEST, audit_bundle, manifest_bytes

FILE = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
FIRST = 'a' * 32
SECOND = 'b' * 32
CONTENT = b'Synthetic building fixture: version one'
UPDATED = b'Synthetic building fixture: version two'
ORDER = 90001
SCHEMA = 'saures_storage_dev'



class StoredObjectError(RuntimeError):
    pass


def verify(data, row):
    if len(data) != row['bytes'] or sha256(data).hexdigest() != row['sha256']:
        raise StoredObjectError('Object checksum or size differs from the manifest')


def check_denied(action, reason):
    try:
        action()
    except (StoredObjectError, IntegrityError) as error:
        assert reason in str(error), str(error)
    else:
        raise AssertionError(f'Expected storage refusal: {reason}')


class FilesystemFixture:
    def __init__(self, work):
        self.work = work
        work.mkdir(mode=0o700)

    def path(self, key):
        if not re.fullmatch('[0-9a-f]{32}', key):
            raise StoredObjectError('Invalid object key')
        return self.work / key

    def put(self, key, data):
        self.path(key).write_bytes(data)

    def get(self, key):
        try:
            return self.path(key).read_bytes()
        except FileNotFoundError as error:
            raise StoredObjectError('Object missing') from error


class S3Fixture(FilesystemFixture):
    def __init__(self, work, port, key, password):
        super().__init__(work)
        self.url = f'http://127.0.0.1:{port}/files'
        self.auth = f'user = "{key}:{password}"\n'

    def remote(self, suffix='', *options, authorized=True):
        result = subprocess.run(
            ['curl', '--disable', '--noproxy', '*', '--fail', '--silent', '--max-time', '5',
             '--aws-sigv4', 'aws:amz:us-east-1:s3', '--config', '-', *options, self.url + suffix],
            input=self.auth.encode() if authorized else b'', capture_output=True, timeout=7,
        )
        if result.returncode:
            raise StoredObjectError('Object missing or S3 access denied')
        return result.stdout

    def put(self, key, data):
        path = self.path(key)
        path.write_bytes(data)
        try:
            self.remote('/' + key, '--upload-file', str(path))
        finally:
            path.unlink()

    def get(self, key):
        self.path(key)
        return self.remote('/' + key, '--max-filesize', '65536')


@contextmanager
def fixture(work, rclone):
    if not rclone:
        yield FilesystemFixture(work)
        return
    with socket.socket() as temporary:
        temporary.bind(('127.0.0.1', 0))
        port = temporary.getsockname()[1]
    root = work.with_name(work.name + '-store')
    root.mkdir(mode=0o700)
    access, password = secrets.token_hex(10), secrets.token_hex(32)
    env = {key: value for key, value in os.environ.items() if not key.lower().startswith('rclone_')}
    client = S3Fixture(work, port, access, password)
    with subprocess.Popen([rclone, '--config', '/dev/null', 'serve', 's3', str(root),
                           '--addr', f'127.0.0.1:{port}', '--vfs-cache-mode', 'off',
                           '--auth-key', f'{access},{password}'],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env) as process:
        try:
            deadline = time.monotonic() + 6
            while True:
                try:
                    client.remote('', '-X', 'PUT')
                    break
                except StoredObjectError:
                    assert process.poll() is None and time.monotonic() < deadline, 'Private S3 fixture failed to start'
                    time.sleep(.05)
            check_denied(lambda: client.remote(authorized=False), 'S3 access denied')
            yield client
        finally:
            process.terminate()
            process.wait(timeout=5)


def init_pg(rehearsal, root, socket_dir, label):
    rehearsal.tool('initdb', '-D', root, '--username=saures_demo', '--auth-local=trust',
                   '--auth-host=reject', '--no-locale', '--encoding=UTF8', '--wal-segsize=1')
    rehearsal.start(root, socket_dir, label)
    rehearsal.sql('postgres', 'CREATE DATABASE saures_demo;', port=socket_dir)


def run(rehearsal, work, rclone):
    def source(sql, fail=None):
        return rehearsal.sql('saures_demo', sql, port=rehearsal.source_socket, fail=fail)

    def target(sql):
        return rehearsal.sql('saures_demo', sql, port=rehearsal.target_socket)

    def insert(version, key, blob, state='quarantine'):
        return f"""INSERT INTO {SCHEMA}.versions VALUES
                  ('{FILE}',{version},'{key}',{len(blob)},'{sha256(blob).hexdigest()}','text/plain','{state}');"""

    source((SERIES.parent / 'schema.sql').read_text())
    source("""
      INSERT INTO saures_pilot.meta VALUES ('mode','demo');
      INSERT INTO saures_pilot.users VALUES (1,'Synthetic uploader','operator',1),(2,'Synthetic peer','operator',1);
      INSERT INTO saures_pilot.clients(id,name,kind,city,status) VALUES (1,'Synthetic customer','legal','','active');
      INSERT INTO saures_pilot.orders(id,client_id,owner_id,source,status,payment,shipping,delivery_fee,total,created)
        VALUES (90001,1,1,'sample','active','','',0,0,'');
    """)
    source((SERIES.parent / 'storage-dev/001_metadata.sql').read_text())
    source(f"INSERT INTO {SCHEMA}.files VALUES ('{FILE}',{ORDER},1);")
    source(insert(1, FIRST, CONTENT, 'available'), fail='requires quarantine')
    source(insert(1, '../outside', CONTENT), fail='object_key_check')
    source(insert(1, FIRST, CONTENT))
    readable = f"{SCHEMA}.readable_version(1,'{FILE}',1)"
    assert source(f'SELECT count(*) FROM {readable};') == '0'
    with fixture(work / 'source-client', rclone) as store:
        check_denied(lambda: store.get(FIRST), 'Object missing')
        check_denied(lambda: store.put('../outside', CONTENT), 'Invalid object key')
        store.put(FIRST, CONTENT)
        quarantined = json.loads(source(MANIFEST))[0]
        verify(store.get(FIRST), quarantined)
        source(f"UPDATE {SCHEMA}.versions SET state='available' WHERE file_id='{FILE}' AND version=1;")
        assert source(f'SELECT count(*) FROM {readable};') == '1'
        assert source(f"SELECT count(*) FROM {SCHEMA}.readable_version(2,'{FILE}',1);") == '0'
        source(f'UPDATE saures_pilot.orders SET owner_id=2 WHERE id={ORDER};')
        assert source(f'SELECT count(*) FROM {readable};') == '0'
        source(f'UPDATE saures_pilot.orders SET owner_id=1 WHERE id={ORDER};')
        source('UPDATE saures_pilot.users SET active=0 WHERE id=1;')
        assert source(f'SELECT count(*) FROM {readable};') == '0'
        source('UPDATE saures_pilot.users SET active=1 WHERE id=1;')
        source(f"UPDATE {SCHEMA}.versions SET bytes=1 WHERE file_id='{FILE}';", fail='version transition')
        source(insert(2, SECOND, UPDATED))
        store.put(SECOND, UPDATED)
        # The single fixture writer pauses across physical object copy and the logical PG snapshot.
        expected = json.loads(source(MANIFEST))
        dump = work / 'database.pgdump'
        rehearsal.tool('pg_dump', '-h', rehearsal.source_socket, '-U', 'saures_demo', '-d', 'saures_demo',
                       '--format=custom', '--file', dump)
        archive = work / 'objects'
        archive.mkdir(mode=0o700)
        for row in expected:
            content = store.get(row['key'])
            verify(content, row)
            (archive / row['key']).write_bytes(content)
        assert json.loads(source(MANIFEST)) == expected
        db_sha = sha256(dump.read_bytes()).hexdigest()
        payload = manifest_bytes(expected, db_sha)
        proof = work / 'storage-manifest.json'
        proof.write_bytes(payload)
        manifest_sha = sha256(payload).hexdigest()
        source(f"UPDATE {SCHEMA}.versions SET state='available' WHERE file_id='{FILE}' AND version=2;")
        assert json.loads(source(MANIFEST)) != expected
        # This models separate backup custody: changing the source leaves the copy untouched.
        store.put(FIRST, b'Injected source change')
        check_denied(lambda: verify(store.get(FIRST), expected[0]), 'checksum')
    assert sha256(dump.read_bytes()).hexdigest() == db_sha
    rehearsal.tool('pg_restore', '-h', rehearsal.target_socket, '-U', 'saures_demo', '-d', 'saures_demo',
                   '--single-transaction', '--exit-on-error', dump)
    restored_snapshot = json.loads(target(MANIFEST))
    assert restored_snapshot == expected
    assert audit_bundle(work, manifest_sha, restored_snapshot)['verified_versions'] == 2
    check_denied(lambda: audit_bundle(work, manifest_sha, [{**expected[0], 'state': 'deleted'}, expected[1]]),
                 'PostgreSQL snapshot differs')
    check_denied(lambda: audit_bundle(work, '0' * 64, restored_snapshot), 'manifest digest differs')
    original_archive = dump.read_bytes()
    dump.write_bytes(original_archive + b'altered')
    check_denied(lambda: audit_bundle(work, manifest_sha, restored_snapshot), 'archive digest differs')
    dump.write_bytes(original_archive)
    (archive / FIRST).unlink()
    (archive / FIRST).symlink_to(archive / SECOND)
    check_denied(lambda: audit_bundle(work, manifest_sha, restored_snapshot), 'entry unavailable')
    (archive / FIRST).unlink()
    (archive / FIRST).write_bytes(CONTENT)
    (archive / FIRST).write_bytes(b'x' * len(CONTENT))
    check_denied(lambda: audit_bundle(work, manifest_sha, restored_snapshot), 'object size or checksum differs')
    (archive / FIRST).write_bytes(CONTENT)
    parked = work / 'objects-parked'
    archive.rename(parked)
    try:
        check_denied(lambda: audit_bundle(work, manifest_sha, restored_snapshot), 'Backup directory unavailable')
    finally:
        parked.rename(archive)
    assert audit_bundle(work, manifest_sha, restored_snapshot)['verified_versions'] == 2
    assert target(f"SELECT count(*) FROM {SCHEMA}.readable_version(1,'{FILE}',2);") == '0'

    def activate_from_backup(row, destination):
        if not re.fullmatch('[0-9a-f]{32}', row['key']):
            raise StoredObjectError('Invalid object key')
        path = archive / row['key']
        if not path.is_file():
            raise StoredObjectError('Backup object missing')
        data = path.read_bytes()
        verify(data, row)
        destination.put(row['key'], data)
        verify(destination.get(row['key']), row)

    with fixture(work / 'restored-client', rclone) as restored:
        # Reject a wrong database point, a missing object and a damaged backup.
        check_denied(lambda: activate_from_backup({**expected[0], 'key': '../outside'}, restored),
                     'Invalid object key')
        mismatched = {**expected[0], 'sha256': sha256(UPDATED).hexdigest()}
        check_denied(lambda: activate_from_backup(mismatched, restored), 'checksum')
        missing = {**expected[0], 'key': 'c' * 32}
        check_denied(lambda: activate_from_backup(missing, restored), 'missing')
        (archive / FIRST).write_bytes(b'Damaged backup')
        check_denied(lambda: activate_from_backup(expected[0], restored), 'checksum')
        (archive / FIRST).write_bytes(CONTENT)
        for row in expected:
            activate_from_backup(row, restored)
    print(json.dumps({'database_sha256': db_sha, 'verified_versions': len(expected),
                      'store_profile': 'private-loopback-S3-SigV4' if rclone else 'local-file-fixture',
                      'restored_quarantine_preserved': True, 'read_only_restore_audit_manifest_sha256': manifest_sha,
                      'synthetic_only': True}, sort_keys=True))


def main():
    bindir = os.environ.get('SAURES_PG_BINDIR') or subprocess.check_output(
        ['pg_config','--bindir'], text=True, timeout=5).strip()
    rclone = os.environ.get('SAURES_STORAGE_RCLONE')
    with tempfile.TemporaryDirectory(prefix='saures-storage-') as tmp:
        work = Path(tmp)
        rehearsal = PhysicalRehearsal(work, Path(bindir).resolve())
        try:
            init_pg(rehearsal, rehearsal.source_data, rehearsal.source_socket, 'source')
            init_pg(rehearsal, rehearsal.target_data, rehearsal.target_socket, 'target')
            run(rehearsal, work, rclone)
        finally:
            try:
                rehearsal.stop(rehearsal.target_data)
            finally:
                rehearsal.stop(rehearsal.source_data)


if __name__ == '__main__':
    main()
