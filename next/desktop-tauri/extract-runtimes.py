"""Extract only Windows server runtimes, rather than bundling pgAdmin or npm."""
from pathlib import Path, PurePosixPath
import shutil
import sys
import zipfile

PG_EXES = {'postgres.exe', 'initdb.exe', 'pg_ctl.exe', 'createdb.exe',
           'psql.exe', 'pg_dump.exe', 'pg_restore.exe'}
NODE_FILES = {'node.exe', 'LICENSE'}


def copy_entry(archive: zipfile.ZipFile, entry: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(entry) as source, dest.open('xb') as target:
        shutil.copyfileobj(source, target)


def extract(postgres: Path, node: Path, runtime: Path) -> None:
    with zipfile.ZipFile(postgres) as archive:
        for entry in archive.namelist():
            parts = PurePosixPath(entry).parts
            if len(parts) < 3 or parts[0] != 'pgsql' or entry.endswith('/') or '..' in parts:
                continue
            folder, filename = parts[1], parts[-1]
            if ((folder == 'bin' and (filename in PG_EXES or filename.lower().endswith('.dll')))
                or folder in ('share', 'lib')
                or entry == 'pgsql/doc/postgresql/html/legalnotice.html'):
                copy_entry(archive, entry, runtime.joinpath('postgres', *parts[1:]))
    with zipfile.ZipFile(node) as archive:
        for filename in NODE_FILES:
            copy_entry(archive, 'node-v22.24.0-win-x64/' + filename, runtime / 'node' / filename)
    if not all((runtime / 'postgres' / 'bin' / name).is_file() for name in PG_EXES):
        raise ValueError('PostgreSQL tools are missing from the portable archive')


if __name__ == '__main__':
    extract(*map(Path, sys.argv[1:]))
