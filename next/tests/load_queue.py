"""Probe the existing synthetic internal Outbox during a disposable load run."""
import re
from time import monotonic, sleep

from core_dev_pg import check, psql

EVENTS = 24


class QueueProbe:
    def __init__(self, prefix):
        if not re.fullmatch(r'load-[0-9a-f]{12}', prefix):
            raise ValueError('Invalid synthetic load prefix')
        self.prefix = prefix
        self.samples = []
        check("""SELECT current_user,current_database(),value
                 FROM saures_pilot.meta WHERE key='mode';""", 'saures_demo|saures_demo|demo')

    def snapshot(self, timeout=5):
        # The projection and receipt counts are scoped to this run's events.
        row = psql(f"""
            WITH own AS (
              SELECT event_id,state,attempts FROM saures_core_dev.outbox WHERE aggregate_id='{self.prefix}'
            )
            SELECT count(*) FILTER (WHERE state IN ('pending','retry','leased')),
                   count(*) FILTER (WHERE state='done'),
                   count(*) FILTER (WHERE state IN ('dead','unknown')),
                   count(*) FILTER (WHERE attempts > 1),
                   (SELECT count(*) FROM saures_core_dev.runtime_projection JOIN own USING (event_id)),
                   (SELECT count(*) FROM saures_core_dev.consumer_receipt JOIN own USING (event_id)
                      WHERE consumer='core-runtime-projection'),
                   (SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()
                      AND pid <> pg_backend_pid() AND state='active')
            FROM own;""", timeout=timeout)
        return tuple(map(int, row.split('|')))

    def run(self, started, finished):
        if not started.wait(timeout=25) or finished.is_set():
            raise RuntimeError('Measured workload did not start')
        psql(f"""
            INSERT INTO saures_core_dev.outbox
                (event_id,event_type,schema_version,aggregate_id,aggregate_version,correlation_id,payload,delivery)
            SELECT gen_random_uuid(),'core.synthetic.projection',1,'{self.prefix}',n,gen_random_uuid(),'{{}}','internal'
            FROM generate_series(1,{EVENTS}) AS n;""")
        while not finished.is_set():
            row = self.snapshot()
            if not finished.is_set():
                self.samples.append(row)
            finished.wait(.2)

        deadline = monotonic() + 15
        while True:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise RuntimeError('Synthetic Outbox drain deadline exceeded')
            pending, done, failed, retried, effects, receipts, _ = self.snapshot(timeout=remaining)
            if monotonic() >= deadline:
                raise RuntimeError('Synthetic Outbox drain deadline exceeded')
            if pending == 0:
                break
            sleep(min(.2, max(0, deadline - monotonic())))
        during = max((row[1] for row in self.samples), default=0)
        return {
            'events': EVENTS, 'done_during_api_window': during, 'done': done,
            'pending': pending, 'failed': failed, 'retried': retried,
            'projections': effects, 'receipts': receipts, 'overlap_samples': len(self.samples),
            'peak_pending_during_api_window': max((row[0] for row in self.samples), default=0),
            'peak_active_db_sessions_sampled': max((row[6] for row in self.samples), default=0),
            'complete': during > 0 and done == effects == receipts == EVENTS
                        and pending == failed == retried == 0,
        }
