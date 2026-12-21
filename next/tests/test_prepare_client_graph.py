import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'migration'))
import prepare_client_graph as p
from plan_client_graph import PlanError, plan
from test_plan_client_graph import graph


def fixture(terminal=False):
    data = graph()
    if not terminal:
        data['deals'] = [d for d in data['deals'] if d['ref'] != 'DEMO-D4']
    # Exact next-action task in source graph; no synthesized task.
    for t in data['tasks']:
        if t['ref'] == 'DEMO-T1':
            t['title'] = 'DEMO-CALL'
    def definition(id, kind, visible=True):
        return {'id':str(id),'revision':'3','type':kind,'active':True,
                'visible':visible,'required':True,'options':[]}
    def entity(name, defs):
        return {'entity':name,'fence_revision':'2','definitions':defs}
    def value(entity, key, id, actual):
        return {'entity':entity,'record_ref':key,'definition_id':str(id),
                'definition_revision':'3','value_revision':'0','value':actual}
    def stage(semantic, id):
        return {'source_pipeline':'B2B','source_stage':semantic,
                'pipeline_key':'B2B','pipeline_revision':'1','stage_id':id,
                'stage_revision':'1','semantic':semantic,
                'pipeline_active':True,'stage_active':True}
    manifest = {
        'mode':'synthetic-fixture','plan_sha256':plan(data)['plan_sha256'],
        'owners':[{'ref':'DEMO-O1','user_id':'7','role':'manager','active':True},
                  {'ref':'DEMO-O2','user_id':'8','role':'manager','active':True}],
        'stages':[stage('Переговоры','11')],
        'custom_field_entities':[entity('client',[definition(1,'text'),definition(4,'text',False)]),
                                 entity('company',[definition(2,'number')]),
                                 entity('deal',[definition(3,'boolean')])],
        'custom_values':[value('client','DEMO-C1',1,'DEMO-VALUE'),
                         value('company','DEMO-C3',2,'12.340000'),
                         value('deal','DEMO-D1',3,True)]
    }
    if terminal:
        manifest['stages'].append(stage('Успешна','12'))
        manifest['custom_values'].append(value('deal','DEMO-D4',3,False))
    return data, manifest


class PrepareClientGraphTest(unittest.TestCase):
    def test_complete_fixture_still_cannot_import_and_digest_binds_values(self):
        data, manifest = fixture()
        report = p.prepare(data, manifest)
        self.assertTrue(report['fixture_bindings_complete'])
        self.assertEqual(report['blocker_codes'], [])
        self.assertEqual(report['fixture_values'], 3)
        self.assertEqual(report['missing_required_values'], 0)
        self.assertEqual(report['nondealer_candidate_counts'], {'clients':2,'deals':1,'tasks':2})
        for flag in ('actual_owner_mappings_verified','pipeline_stage_ids_verified',
                     'runtime_required_fields_verified','source_verified','manifest_source_verified',
                     'safe_to_import','apply_supported','rollback_supported'):
            self.assertIs(report[flag], False)
        self.assertEqual(report['database_writes'], 0)
        self.assertNotIn('DEMO-',json.dumps(report))
        reordered = copy.deepcopy(manifest)
        for k in ('owners','stages','custom_field_entities','custom_values'):
            reordered[k].reverse()
        for e in reordered['custom_field_entities']:
            e['definitions'].reverse()
        self.assertEqual(report['binding_plan_sha256'],p.prepare(data,reordered)['binding_plan_sha256'])
        manifest['custom_values'][1]['value']='12.340001'
        self.assertNotEqual(report['binding_plan_sha256'],p.prepare(data,manifest)['binding_plan_sha256'])

    def test_blockers_missing_owner_stage_and_runtime_required_evidence(self):
        data, manifest = fixture()
        manifest['owners'].pop()
        manifest['stages'].clear()
        manifest['custom_field_entities'].pop()
        manifest['custom_values'] = manifest['custom_values'][:1]
        report = p.prepare(data,manifest)
        self.assertFalse(report['fixture_bindings_complete'])
        self.assertEqual(set(report['blocker_codes']), {
            'OWNER_MAPPING_MISSING','STAGE_MAPPING_MISSING','FIELD_MANIFEST_INCOMPLETE',
            'REQUIRED_FIELD_VALUES_MISSING'})
        self.assertEqual(report['missing_required_values'],1)
        self.assertFalse(report['safe_to_import'])

    def test_terminal_deal_and_next_task_conflict_block_entire_binding(self):
        data, manifest = fixture(terminal=True)
        for t in data['tasks']:
            if t['ref']=='DEMO-T1':
                t['title']='DEMO-DIFFERENT'
        manifest['plan_sha256']=plan(data)['plan_sha256']
        report = p.prepare(data,manifest)
        self.assertEqual(set(report['blocker_codes']),{
            'TERMINAL_DEAL_IMPORT_UNSUPPORTED','NEXT_ACTION_TASK_RECONCILIATION_REQUIRED'})
        self.assertEqual(report['next_action_reconciliation_count'],1)
        self.assertFalse(report['fixture_bindings_complete'])
        self.assertFalse(report['apply_supported'])

    def test_malformed_or_ambiguous_mappings_wrong_entities_and_dealers_fail(self):
        data, base = fixture()
        cases = []
        bad=copy.deepcopy(base);bad['plan_sha256']='0'*64;cases.append(bad)
        bad=copy.deepcopy(base);bad['mode']='real';cases.append(bad)
        bad=copy.deepcopy(base);bad['owners'][1]['user_id']='7';cases.append(bad)
        bad=copy.deepcopy(base);bad['stages'][0]['pipeline_key']='Дилеры';cases.append(bad)
        bad=copy.deepcopy(base);bad['custom_values'][0]['record_ref']='DEMO-C2';cases.append(bad)
        bad=copy.deepcopy(base);bad['custom_values'][0]['definition_id']='4';cases.append(bad)
        bad=copy.deepcopy(base);bad['custom_values'][0]['definition_revision']='2';cases.append(bad)
        bad=copy.deepcopy(base);bad['custom_values'][0]['value_revision']='1';cases.append(bad)
        for item in cases:
            with self.subTest(case=cases.index(item)):
                with self.assertRaises(PlanError):
                    p.prepare(data,item)

    def test_inactive_mismatched_and_exact_typed_value_blockers(self):
        data, manifest = fixture()
        manifest['owners'][0]['role']='viewer'
        manifest['stages'][0]['semantic']='КП отправлено'
        manifest['custom_values'][1]['value']='-0.00'
        manifest['custom_values'][2]['value']=1
        report=p.prepare(data,manifest)
        self.assertEqual(set(report['blocker_codes']),{
            'OWNER_NOT_ACTIVE_MANAGER','STAGE_BINDING_INACTIVE_OR_MISMATCHED',
            'CUSTOM_FIELD_VALUE_INVALID'})
        self.assertFalse(report['fixture_bindings_complete'])
        self.assertTrue(p.validate_value({'type':'link','required':True,'options':[]},
                                         'https://demo.invalid/DEMO-LINK'))
        self.assertFalse(p.validate_value({'type':'link','required':True,'options':[]},
                                          'https://example.com/anything'))

    def test_cli_blocked_exit_no_payload_or_path_and_no_source_mutation(self):
        data, manifest = fixture()
        manifest['owners'].clear()
        with tempfile.TemporaryDirectory() as tmp:
            graph_path,manifest_path=Path(tmp)/'graph.json',Path(tmp)/'manifest.json'
            graph_path.write_text(json.dumps(data),encoding='utf-8')
            manifest_path.write_text(json.dumps(manifest),encoding='utf-8')
            original=(graph_path.read_bytes(),manifest_path.read_bytes())
            output=io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(p.main([str(graph_path),str(manifest_path)]),2)
            report=json.loads(output.getvalue())
            self.assertFalse(report['safe_to_import'])
            self.assertNotIn('DEMO-',output.getvalue())
            self.assertNotIn(tmp,output.getvalue())
            self.assertEqual((graph_path.read_bytes(),manifest_path.read_bytes()),original)
            manifest_path.write_text('{"mode":"synthetic-fixture","mode":"real"}',encoding='utf-8')
            error=io.StringIO()
            with contextlib.redirect_stderr(error):
                self.assertEqual(p.main([str(graph_path),str(manifest_path)]),1)
            self.assertIn('BLOCKED:',error.getvalue())
            self.assertNotIn(tmp,error.getvalue())


if __name__ == '__main__':
    unittest.main()
