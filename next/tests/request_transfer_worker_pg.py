"""Run the real HTTP/Prisma/Core worker chain on a disposable transfer fixture."""
from pathlib import Path
import subprocess

from core_dev_pg import check, psql

SCHEMA = 'saures_transfer_dev'
OUTBOX = 'saures_core_dev.outbox'
AGGREGATE = 'c2030000-0000-4000-8000-000000000001'
FIXTURE = Path(__file__).with_name('fixtures_synthetic_transfer.sql')


def run():
    check("SELECT current_user,current_database(),value FROM saures_pilot.meta WHERE key='mode';",
          'saures_demo|saures_demo|demo')
    check(f"SELECT to_regnamespace('{SCHEMA}') IS NULL;", 't')
    check(f"SELECT count(*) FROM {OUTBOX} WHERE aggregate_id='{AGGREGATE}';", '0')
    psql(f"""BEGIN;
      {FIXTURE.read_text(encoding='utf-8')}
      INSERT INTO {SCHEMA}.employee VALUES
        ('source','synthetic-a',true),('recipient','synthetic-a',true);
      INSERT INTO {SCHEMA}.authority VALUES ('hr','synthetic-a',true);
      INSERT INTO {SCHEMA}.task VALUES ('trace-task','synthetic-a',1,'source','original',false);
      COMMIT;""")
    try:
        subprocess.run(['node', '--test', 'tests/request-transfer-worker-pg.cjs'], check=True, timeout=40)
    finally:
        psql(f"""BEGIN;
          DELETE FROM saures_core_dev.synthetic_effect WHERE event_id IN
            (SELECT event_id FROM {OUTBOX} WHERE aggregate_id='{AGGREGATE}');
          DELETE FROM saures_core_dev.consumer_receipt WHERE event_id IN
            (SELECT event_id FROM {OUTBOX} WHERE aggregate_id='{AGGREGATE}');
          DROP SCHEMA {SCHEMA} CASCADE;
          DELETE FROM {OUTBOX} WHERE aggregate_id='{AGGREGATE}';
          COMMIT;""")


if __name__ == '__main__':
    run()
