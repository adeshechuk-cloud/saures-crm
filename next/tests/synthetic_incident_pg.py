"""Exercise the actual incident Core module through a disposable Prisma/PostgreSQL adapter."""
from pathlib import Path
import subprocess
from core_dev_pg import check, psql

SCHEMA = 'saures_incident_dev'
FIXTURE = Path(__file__).with_name('fixtures_synthetic_incident.sql')


def run():
    check("SELECT current_user,current_database(),value FROM saures_pilot.meta WHERE key='mode';",
          'saures_demo|saures_demo|demo')
    check(f"SELECT to_regnamespace('{SCHEMA}') IS NULL;", 't')
    psql(f"BEGIN; {FIXTURE.read_text(encoding='utf-8')} COMMIT;")
    try:
        subprocess.run(['node', '--test', 'tests/synthetic-incident-pg.cjs'], check=True, timeout=40)
    finally:
        psql(f'DROP SCHEMA {SCHEMA} CASCADE;')


if __name__ == '__main__':
    run()
