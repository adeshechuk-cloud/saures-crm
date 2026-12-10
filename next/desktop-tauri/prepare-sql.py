"""Package an empty synthetic PostgreSQL schema and ordered upgrades."""
from pathlib import Path
import shutil
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'tools'))
from build_gate import prepare_atomic_import


def prepare(target: Path) -> None:
    migration = root / 'migration'
    target.mkdir(parents=True, exist_ok=True)
    scripts = sorted((migration / 'updates').glob('[0-9][0-9][0-9]_*.sql'))
    versions = [int(script.name[:3]) for script in scripts]
    if not versions or versions != list(range(1, len(versions) + 1)):
        raise ValueError('Invalid desktop migration sequence')
    updates = target / 'updates'
    updates.mkdir()
    with tempfile.TemporaryDirectory() as work:
        work = Path(work)
        base = work / 'base.sql'
        base.write_text(
            'BEGIN;\n' + (migration / 'schema.sql').read_text(encoding='utf-8')
            + "\nINSERT INTO saures_pilot.meta VALUES ('mode','demo');\n"
            + "INSERT INTO saures_pilot.users VALUES (1,'Administrator','admin',1);\nCOMMIT;\n",
            encoding='utf-8',
        )
        marker = work / 'marker.sql'
        marker.write_text(
            'BEGIN;\nCREATE SCHEMA saures_desktop;\n'
            'CREATE TABLE saures_desktop.version (id integer PRIMARY KEY CHECK(id=1), revision integer NOT NULL);\n'
            f'INSERT INTO saures_desktop.version VALUES (1,{versions[-1]});\nCOMMIT;\n',
            encoding='utf-8',
        )
        prepare_atomic_import(target / 'initial.sql', base, migration / 'core.sql', marker)
        for script, version in zip(scripts, versions):
            marker.write_text(
                'BEGIN;\nUPDATE saures_desktop.version '
                f'SET revision={version} WHERE id=1 AND revision={version - 1};\nCOMMIT;\n',
                encoding='utf-8',
            )
            prepare_atomic_import(updates / script.name, script, marker)
    (target / 'version.txt').write_text(str(versions[-1]), encoding='ascii')


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
