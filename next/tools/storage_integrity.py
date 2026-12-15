"""Verify a sealed-by-digest synthetic file backup against the restored CRM database."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import sys

from pilot_backup import BackupError, GateError, db_env, psql

SNAPSHOT_SQL = """
 SELECT coalesce(jsonb_agg(jsonb_build_object('id',f.id,'order',f.order_id,'owner',o.owner_id,'uploader',f.uploaded_by,
 'version',v.version,'key',v.object_key,'bytes',v.bytes,'sha256',v.sha256,'state',v.state,'type',v.detected_type)
 ORDER BY f.id,v.version),'[]'::jsonb) FROM saures_storage_dev.files f
 JOIN saures_storage_dev.versions v ON v.file_id=f.id JOIN saures_pilot.orders o ON o.id=f.order_id;
"""
HASH = re.compile('[0-9a-f]{64}')
OBJECT = re.compile('[0-9a-f]{32}')
MAX_MANIFEST = 256 * 1024
MAX_ARCHIVE = 128 * 1024 * 1024
OBJECT_LIMIT = 65536


class IntegrityError(RuntimeError):
    pass


def read_entry(directory, name, maximum, *, hash_only=False):
    if '/' in name or name in ('', '.', '..'):
        raise IntegrityError('Invalid backup entry')
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        fd = os.open(directory, directory_flags)
    except OSError:
        raise IntegrityError('Backup directory unavailable') from None
    try:
        entry = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(entry, 'rb') as file:
            metadata = os.fstat(file.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > maximum:
                raise IntegrityError('Backup entry is not a bounded regular file')
            if not hash_only:
                data = file.read(maximum + 1)
                if len(data) > maximum:
                    raise IntegrityError('Backup entry exceeds its limit')
                return data
            digest = sha256()
            left = maximum
            while block := file.read(min(left + 1, 64 * 1024)):
                left -= len(block)
                if left < 0:
                    raise IntegrityError('Backup entry exceeds its limit')
                digest.update(block)
            return digest.hexdigest()
    except OSError:
        raise IntegrityError('Backup entry unavailable') from None
    finally:
        os.close(fd)


def manifest_bytes(snapshot, archive_sha256):
    return (json.dumps({'format': 'saures-storage-backup-v1', 'postgres_sha256': archive_sha256,
                        'objects': snapshot}, ensure_ascii=True, sort_keys=True, separators=(',', ':')) + '\n').encode()


def audit_bundle(bundle, expected_manifest_sha256, snapshot):
    """Validate bytes, all object versions, and the restored DB's canonical snapshot; publish nothing."""
    if not HASH.fullmatch(expected_manifest_sha256):
        raise IntegrityError('Expected manifest digest is invalid')
    payload = read_entry(bundle, 'storage-manifest.json', MAX_MANIFEST)
    if sha256(payload).hexdigest() != expected_manifest_sha256:
        raise IntegrityError('Backup manifest digest differs')
    manifest = json.loads(payload)
    if not isinstance(manifest, dict) or set(manifest) != {'format', 'postgres_sha256', 'objects'} or \
            manifest.get('format') != 'saures-storage-backup-v1':
        raise IntegrityError('Backup manifest format differs')
    archive_sha256 = manifest['postgres_sha256']
    if not isinstance(archive_sha256, str) or not HASH.fullmatch(archive_sha256) or \
            archive_sha256 != read_entry(bundle, 'database.pgdump', MAX_ARCHIVE, hash_only=True):
        raise IntegrityError('PostgreSQL archive digest differs')
    if not isinstance(snapshot, list) or payload != manifest_bytes(snapshot, archive_sha256):
        raise IntegrityError('Restored PostgreSQL snapshot differs')
    seen = set()
    for row in snapshot:
        key, length, digest = row['key'], row['bytes'], row['sha256']
        if not OBJECT.fullmatch(key) or key in seen or not 1 <= length <= OBJECT_LIMIT or not HASH.fullmatch(digest):
            raise IntegrityError('Invalid object metadata in restored snapshot')
        body = read_entry(bundle / 'objects', key, length)
        if len(body) != length or sha256(body).hexdigest() != digest:
            raise IntegrityError('Backup object size or checksum differs')
        seen.add(key)
    return {'verified_versions': len(seen), 'manifest_sha256': expected_manifest_sha256, 'synthetic_only': True}


def restored_snapshot(url):
    env = db_env(url)
    if psql(['-At','-c',"""SELECT current_database(), current_user,
       (SELECT value FROM saures_pilot.meta WHERE key='mode'),
       to_regclass('saures_storage_dev.versions') IS NOT NULL;"""], env) != 'saures_demo|saures_demo|demo|t':
        raise IntegrityError('Synthetic storage database required')
    snapshot = psql(['-qAt', '-c', f'BEGIN READ ONLY; {SNAPSHOT_SQL} COMMIT;'], env)
    return json.loads(snapshot)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('backup_directory', type=Path)
    parser.add_argument('--expected-sha256', required=True, help='Independently retained manifest SHA-256')
    args = parser.parse_args()
    try:
        if os.environ.get('SAURES_SYNTHETIC_STORAGE_VERIFY') != '1':
            raise IntegrityError('Explicit synthetic storage verification required')
        snapshot = restored_snapshot(os.environ.get('DATABASE_URL', ''))
        print(json.dumps(audit_bundle(args.backup_directory, args.expected_sha256, snapshot), sort_keys=True))
        return 0
    except (IntegrityError, BackupError, GateError) as error:
        print('BLOCKED: ' + str(error), file=sys.stderr)
        return 1
    except (OSError, KeyError, TypeError, ValueError):
        print('BLOCKED: Invalid or unavailable synthetic storage evidence', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
