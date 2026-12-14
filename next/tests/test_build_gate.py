import os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from build_gate import demo_database,check_fresh,GateError,Gate,SUITES,preflight,NEXT,prepare_atomic_import

class BuildGate(unittest.TestCase):
    def test_database_allowlist(self):
        good='postgresql://saures_demo:demo%21@127.0.0.1:55432/saures_demo?schema=saures_pilot'
        self.assertEqual(demo_database(good),'demo!')
        for bad in ['',good.replace('127.0.0.1','example.org'),good.replace('55432','5432'),good.replace('/saures_demo','/production'),good.replace('saures_demo:','admin:'),good+'&schema=other',good+'&sslmode=disable',good+'#fragment',good.replace('demo%21','%0A')]:
            with self.subTest(bad=bad),self.assertRaises(GateError):demo_database(bad)
    def test_fresh_database(self):
        check_fresh('saures_demo|saures_demo|f\n')
        for bad in ['saures_demo|saures_demo|t','production|saures_demo|f','saures_demo|admin|f','']:
            with self.assertRaises(GateError):check_fresh(bad)
    def test_atomic_import_keeps_sql_and_requires_transaction_boundaries(self):
        with tempfile.TemporaryDirectory() as d:
            base, profile, combined = (Path(d)/name for name in ('base.sql','profile.sql','combined.sql'))
            base.write_text('BEGIN;\nCREATE SCHEMA saures_pilot;\nCOMMIT;\n')
            profile.write_text('-- profile\nBEGIN;\nSELECT 1;\nCOMMIT;\n')
            prepare_atomic_import(combined,base,profile)
            self.assertEqual(combined.read_text(),'CREATE SCHEMA saures_pilot;\nSELECT 1;\n')
            profile.write_text('SELECT 1;\n')
            with self.assertRaises(GateError):
                prepare_atomic_import(Path(d)/'invalid.sql',base,profile)

    def test_core_series_rejects_transaction_and_psql_escape(self):
        from core_migrate import validate_sql
        validate_sql("CREATE FUNCTION f() RETURNS integer LANGUAGE plpgsql AS $$ BEGIN RETURN 1; END; $$;")
        validate_sql("SELECT 'commit'; /* reference */ SELECT 1;")
        for raw in ("SELECT 1; END;", "SELECT 1; COMMIT AND CHAIN;",
                    "SELECT 1; /* transactional */ rollback;", "SELECT 1; \\gexec", "SELECT 1"):
            with self.subTest(sql=raw), self.assertRaises(GateError):
                validate_sql(raw)

    def test_core_series_rejects_noncontiguous_migration_versions(self):
        from core_migrate import render
        with tempfile.TemporaryDirectory() as d:
            series = Path(d)
            (series/'001_initial.sql').write_text('SELECT 1;')
            (series/'002_second.sql').write_text('SELECT 2;')
            (series/'004_gap.sql').write_text('SELECT 4;')
            with self.assertRaises(GateError):
                render(series)

    def test_closed_core_runtime_cannot_read_or_use_audit_sequences(self):
        from core_migrate import render
        sql = render(closed_stage=True)
        self.assertIn('REVOKE ALL ON ALL SEQUENCES IN SCHEMA saures_core_dev FROM PUBLIC, saures_demo, saures_stage_backup;', sql)
        self.assertNotIn('GRANT SELECT ON ALL SEQUENCES IN SCHEMA saures_core_dev TO saures_demo;', sql)

    def test_stage_logs_and_failure(self):
        with tempfile.TemporaryDirectory() as d:
            gate=Gate({**os.environ,'PILOT_ADMIN_PASSWORD':'synthetic-' + 'secret-123'},Path(d)/'evidence')
            gate.command('ok',[sys.executable,'-c','print("synthetic-secret-123")']);self.assertIn('[REDACTED]',(gate.logdir/'ok.log').read_text());self.assertNotIn('synthetic-secret-123',(gate.logdir/'ok.log').read_text())
            with self.assertRaises(GateError):gate.command('fail',[sys.executable,'-c','raise SystemExit(7)'])
            self.assertEqual(gate.stages[-1]['status'],'FAILED')
    def test_api_token_redaction(self):
        with tempfile.TemporaryDirectory() as d:
            gate=Gate({**os.environ,'DEMO_API_KEY':'synthetic-api-' + 'secret-456','NPM_TOKEN':'synthetic-npm-' + 'secret-789'},Path(d)/'evidence')
            self.assertEqual(gate.redact('synthetic-api-secret-456 / synthetic-npm-secret-789'),'[REDACTED] / [REDACTED]')
    def test_prepare_requires_interactive_terminal(self):
        from unittest.mock import patch
        from build_gate import execute
        with patch('sys.stdout.isatty',return_value=False),self.assertRaises(GateError):execute('prepare',False)
    def test_suite_inventory(self):
        self.assertEqual(len(SUITES),len(set(SUITES)));self.assertEqual({name+'.mjs' for name in SUITES},{x.name for x in (NEXT/'tests').glob('*smoke.mjs')})
        self.assertFalse(preflight()['full_gate_executed'])
if __name__=='__main__':unittest.main(verbosity=2)
