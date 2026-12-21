import json, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from build_gate import demo_database,check_fresh,GateError,Gate,SUITES,preflight,NEXT,prepare_atomic_import,execute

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
        with patch('sys.stdout.isatty',return_value=False),self.assertRaises(GateError):execute('prepare',False)
    def install_probe(self, variant):
        # Exercise the actual guard subprocess from execute(), never invoke npm.
        with tempfile.TemporaryDirectory() as d:
            project=Path(d)/'next';tools=project/'tools';tools.mkdir(parents=True)
            (tools/'supply_chain.py').write_bytes((NEXT/'tools/supply_chain.py').read_bytes())
            manifest=project/'package.json';lock=project/'package-lock.json'
            manifest.write_bytes((NEXT/'package.json').read_bytes())
            lock.write_bytes((NEXT/'package-lock.json').read_bytes())
            if variant=='missing':lock.unlink()
            elif variant=='malformed':lock.write_text('{not json',encoding='utf-8')
            elif variant=='forbidden-root-optional':
                pkg=json.loads(manifest.read_bytes());graph=json.loads(lock.read_bytes())
                pkg['optionalDependencies']=graph['packages']['']['optionalDependencies']={'probe':'file:../outside'}
                manifest.write_text(json.dumps(pkg),encoding='utf-8')
                lock.write_text(json.dumps(graph),encoding='utf-8')
            before={file:file.read_bytes() for file in (manifest,lock) if file.is_file()}
            calls=[];real_command=Gate.command
            def probe(g,name,args,**kwargs):
                calls.append(name)
                if name=='npm-preinstall-lock':return real_command(g,name,args,**kwargs)
                if name=='npm-install':
                    self.assertEqual(args[1:],['ci','--no-audit','--no-fund'])
                    inventory=json.loads((g.logdir/'npm-preinstall-inventory.json').read_bytes())
                    self.assertGreater(inventory['package_count'],0)
                    if variant=='changed-by-npm':lock.write_text('{}',encoding='utf-8')
                    return ''
                self.assertEqual(name,'local-tests')
                raise GateError('mock sentinel: stop before executing npm run')
            check={'node_version':'v22.24.0','tools':{'npm':True},'package_lock':lock.exists()}
            with patch('build_gate.NEXT',project),patch('build_gate.preflight',return_value=check),patch.object(Gate,'command',probe):
                self.assertEqual(execute('build',True),1)
            logdir=next((project/'.build-gate').iterdir())
            report=json.loads((logdir/'report.json').read_bytes())
            if variant in ('valid','changed-by-npm'):
                self.assertEqual(calls,['npm-preinstall-lock','npm-install']+(['local-tests'] if variant=='valid' else []))
                self.assertEqual(report[1]['status'],'PASSED')
                if variant=='changed-by-npm':self.assertIn('changed the validated',report[-1]['detail'])
            else:
                self.assertEqual(calls,['npm-preinstall-lock'])
                self.assertEqual(report[1]['status'],'FAILED')
                self.assertFalse((logdir/'npm-preinstall-inventory.json').exists())
            self.assertEqual(report[-1]['status'],'FAILED')
            if variant!='changed-by-npm':
                self.assertEqual(before,{file:file.read_bytes() for file in (manifest,lock) if file.is_file()})

    def test_preinstall_guard_orders_valid_lock_before_npm_ci(self):
        self.install_probe('valid')

    def test_preinstall_guard_blocks_missing_malformed_and_forbidden_lock(self):
        for variant in ('missing','malformed','forbidden-root-optional'):
            with self.subTest(variant=variant):self.install_probe(variant)

    def test_preinstall_guard_blocks_manifest_or_lock_modification_by_npm(self):
        self.install_probe('changed-by-npm')

    def test_staging_builder_validates_lock_before_install(self):
        dockerfile=(NEXT.parent/'deploy/staging/Dockerfile').read_text(encoding='utf-8')
        copy='COPY next/tools/supply_chain.py ./tools/supply_chain.py'
        guard='RUN python3 tools/supply_chain.py lock . /tmp/npm-preinstall-inventory.json --lock-only \\\n    && npm ci --no-audit --no-fund'
        self.assertIn(copy,dockerfile);self.assertIn(guard,dockerfile)
        self.assertLess(dockerfile.index(copy),dockerfile.index(guard))
        self.assertEqual(dockerfile.count('npm ci '),1)
        self.assertNotIn('npm install ',dockerfile)

    def test_ci_validates_lock_before_always_run_npm_audit_and_sbom(self):
        workflow=(NEXT.parent/'.github/workflows/target-core-pilot.yml').read_text(encoding='utf-8')
        audit=workflow.split('      - name: Verify the committed dependency graph against npm advisories\n',1)[1].split('      - name:',1)[0]
        self.assertIn('if: always()',audit)
        self.assertIn('set -euo pipefail',audit)
        self.assertLess(audit.index('python tools/supply_chain.py lock . .build-gate/npm-audit-lock-inventory.json --lock-only'),audit.index('npm audit --audit-level'))
        sbom=workflow.split('      - name: Record npm SBOM, lock integrity and license inventory\n',1)[1].split('      - name:',1)[0]
        self.assertLess(sbom.index('python next/tools/supply_chain.py lock'),sbom.index('npm sbom --package-lock-only'))
    def test_suite_inventory(self):
        self.assertEqual(len(SUITES),len(set(SUITES)));self.assertEqual({name+'.mjs' for name in SUITES},{x.name for x in (NEXT/'tests').glob('*smoke.mjs')})
        self.assertFalse(preflight()['full_gate_executed'])
if __name__=='__main__':unittest.main(verbosity=2)
