import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'migration'))
import plan_client_graph as p


def graph():
    def client(ref, owner, dealer=False, kind='Физлицо'):
        return {'ref': ref, 'owner_ref': owner, 'kind': kind, 'name': 'DEMO-PERSON',
                'city': '', 'status': 'Активный', 'is_dealer': dealer}

    def deal(ref, client, owner, pipeline='B2B', stage='Переговоры'):
        terminal = stage == 'Успешна'
        return {'ref': ref, 'client_ref': client, 'owner_ref': owner,
                'title': 'DEMO-DEAL', 'pipeline': pipeline, 'stage': stage, 'need': '',
                'amount_kopecks': '1500', 'probability': 100 if terminal else 50,
                'next_action': '' if terminal else 'DEMO-CALL',
                'next_due': '' if terminal else '2027-01-09', 'reason': ''}

    def task(ref, owner, client=None, deal=None):
        return {'ref': ref, 'owner_ref': owner, 'client_ref': client, 'deal_ref': deal,
                'title': 'DEMO-TASK', 'due': '2027-01-09', 'status': 'Открыта', 'notes': ''}

    return {'mode': 'synthetic-demo', 'source': 'bitrix',
            'owners': [{'ref': 'DEMO-O1'}, {'ref': 'DEMO-O2'}],
            'clients': [client('DEMO-C1', 'DEMO-O1'),
                        client('DEMO-C2', 'DEMO-O1', True, 'Организация'),
                        client('DEMO-C3', 'DEMO-O2', False, 'Организация')],
            'deals': [deal('DEMO-D1','DEMO-C1','DEMO-O1'),
                      deal('DEMO-D2','DEMO-C2','DEMO-O1'),
                      deal('DEMO-D3','DEMO-C1','DEMO-O1','Дилеры'),
                      deal('DEMO-D4','DEMO-C3','DEMO-O2',stage='Успешна')],
            'tasks': [task('DEMO-T1','DEMO-O1','DEMO-C1','DEMO-D1'),
                      task('DEMO-T2','DEMO-O1','DEMO-C2','DEMO-D2'),
                      task('DEMO-T3','DEMO-O1','DEMO-C1','DEMO-D3'),
                      task('DEMO-T4','DEMO-O2'),
                      task('DEMO-T5','DEMO-O1','DEMO-C2')]}


class GraphPlanTest(unittest.TestCase):
    def test_graph_counts_privacy_and_fail_closed_readiness(self):
        report = p.plan(graph())
        self.assertEqual(report['input_counts'], {'owners': 2, 'clients': 3, 'deals': 4, 'tasks': 5})
        self.assertEqual(report['nondealer_candidate_counts'], {'clients': 2, 'deals': 2, 'tasks': 2})
        self.assertEqual(report['excluded_dealer_counts'], {'clients': 1, 'deals': 2, 'tasks': 3})
        self.assertEqual(report['nondealer_terminal_deals'], 1)
        self.assertEqual(report['nondealer_linked_tasks'], 1)
        self.assertTrue(report['base_schema_valid'])
        for field in ('safe_to_import','source_verified','runtime_required_fields_verified',
                      'pipeline_stage_ids_verified','actual_owner_mappings_verified'):
            self.assertIs(report[field], False)
        self.assertEqual(report['database_writes'], 0)
        self.assertNotIn('DEMO-', json.dumps(report))
        self.assertNotIn('1500', report['note'])

    def test_canonical_identity_and_input_hash(self):
        data = graph()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'synthetic.json'
            raw = json.dumps(data).encode()
            path.write_bytes(raw)
            first = p.plan_file(path)
            self.assertEqual(path.read_bytes(), raw)
            for key in ('owners','clients','deals','tasks'):
                data[key].reverse()
            path.write_text(json.dumps(data, indent=2), encoding='utf-8')
            second = p.plan_file(path)
            self.assertEqual(first['plan_sha256'], second['plan_sha256'])
            self.assertNotEqual(first['input_sha256'], second['input_sha256'])
            data['source'] = 'crm'
            self.assertNotEqual(first['plan_sha256'], p.plan(data)['plan_sha256'])
            data['source'] = 'bitrix'
            data['deals'][0]['amount_kopecks'] = '1501'
            self.assertNotEqual(first['plan_sha256'], p.plan(data)['plan_sha256'])

    def test_duplicate_reference_and_mapping_conflicts(self):
        for key in ('owners','clients','deals','tasks'):
            for change in (False, True):
                with self.subTest(key=key, change=change):
                    data = graph()
                    duplicate = copy.deepcopy(data[key][0])
                    if change and key != 'owners':
                        duplicate['owner_ref'] = 'DEMO-O2'
                    data[key].append(duplicate)
                    with self.assertRaises(p.PlanError):
                        p.plan(data)
        for collection, field, invalid in (
            ('clients','owner_ref','DEMO-UNKNOWN'), ('deals','client_ref','DEMO-UNKNOWN'),
            ('deals','owner_ref','DEMO-O2'), ('tasks','deal_ref','DEMO-UNKNOWN'),
            ('tasks','client_ref','DEMO-C2'), ('tasks','client_ref',None),
            ('tasks','owner_ref','DEMO-O2')):
            with self.subTest(collection=collection, field=field, invalid=invalid):
                data = graph()
                data[collection][0][field] = invalid
                with self.assertRaises(p.PlanError):
                    p.plan(data)

    def test_base_values_strict_and_excluded_rows_validated(self):
        for collection, row, field, invalid in (
            ('clients',0,'is_dealer',0), ('clients',1,'name',''),
            ('clients',0,'name','NOT_SYNTHETIC'),
            ('deals',0,'amount_kopecks',100), ('deals',0,'amount_kopecks','01'),
            ('deals',0,'amount_kopecks','-1'), ('deals',0,'amount_kopecks','10000000000001'),
            ('deals',0,'probability',True), ('deals',0,'probability',100.1),
            ('deals',0,'probability',101), ('deals',3,'probability',99),
            ('deals',0,'next_action',''), ('deals',0,'next_due',''),
            ('deals',0,'next_due','2027-02-29'), ('tasks',0,'title',''),
            ('tasks',2,'due','2027-04-31'), ('tasks',4,'status','UNKNOWN')):
            with self.subTest(collection=collection, row=row, field=field):
                data = graph()
                data[collection][row][field] = invalid
                with self.assertRaises(p.PlanError):
                    p.plan(data)
        for key in ('mode','source'):
            data = graph()
            data[key] = 'real'
            with self.assertRaises(p.PlanError):
                p.plan(data)
        data = graph()
        del data['clients'][0]['is_dealer']
        with self.assertRaises(p.PlanError):
            p.plan(data)
        data = graph()
        data['deals'][3]['stage'] = 'Проиграна'
        data['deals'][3]['probability'] = 0
        with self.assertRaises(p.PlanError):
            p.plan(data)
        data['deals'][3]['reason'] = 'DEMO-REASON'
        self.assertEqual(p.plan(data)['nondealer_terminal_deals'], 1)

    def test_bounded_strict_json_and_redacted_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'synthetic-private-path.json'
            raw = json.dumps(graph()).encode()
            payloads = (raw.replace(b'"mode":', b'"mode":"synthetic-demo","mode":', 1),
                        raw.replace(b'"probability": 50', b'"probability": 50.000000000000001',1),
                        raw.replace(b'"probability": 50', b'"probability": 5e1',1),
                        raw.replace(b'"probability": 50', b'"probability": NaN',1),
                        b'{INVALID_SYNTHETIC_VALUE}')
            for payload in payloads:
                path.write_bytes(payload)
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(p.main([str(path)]), 1)
                self.assertEqual(out.getvalue(), '')
                self.assertTrue(err.getvalue().startswith('BLOCKED: '))
                self.assertNotIn(str(path), err.getvalue())
                self.assertNotIn('INVALID_SYNTHETIC_VALUE', err.getvalue())
            path.write_bytes(raw)
            with patch.object(p,'MAX_BYTES',len(raw)-1):
                with self.assertRaises(p.PlanError):
                    p.plan_file(path)
            with patch.object(p,'MAX_ROWS',13):
                with self.assertRaises(p.PlanError):
                    p.plan(graph())


if __name__ == '__main__':
    unittest.main()
