"""PR 18 orchestration boundaries, truthful measurements and release blockers."""
import json
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import yaml
from tools import s06_evidence as evidence


class EvidenceTests(unittest.TestCase):
    def test_inventory_covers_the_matrix_without_invented_observations(self):
        matrix = json.loads((evidence.ROOT / 'fixtures/scenario-cases.yml').read_text())
        record = evidence.plan(matrix)
        self.assertEqual(len(record['cases']),17)
        self.assertEqual({row['story_id'] for row in record['cases']},set(evidence.STORIES))
        self.assertEqual(record['clean_acceptance_runs'],[])
        self.assertTrue(all(row['observed_result'] is None and row['acceptance_status']=='unverified'
                            for row in record['cases']))
        by_id = {row['case_id']:row for row in record['cases']}
        self.assertNotIn('--fresh',by_id['S06-C20']['telemetry_command'])
        self.assertEqual(by_id['S06-C23']['telemetry_command'][-3:],['--fresh','--deliveries','2'])
        self.assertIsNone(by_id['S06-C22']['telemetry_command'])
        self.assertIsNone(by_id['S06-C30']['telemetry_command'])

    def test_no_capture_side_effects_when_output_already_exists(self):
        with tempfile.TemporaryDirectory() as temp:
            target=Path(temp)/'capture.yml'; target.write_text('retained')
            with patch.object(evidence,'capture') as capture:
                self.assertEqual(evidence.main(['capture','--case','S06-C20','--run-id','r',
                                                '--output',str(target)]),2)
                capture.assert_not_called()
            self.assertEqual(target.read_text(),'retained')

    def test_command_and_stopwatch_capture_cannot_bypass_owner_refusal(self):
        for case in ('S06-C22','S06-C30'):
            with patch.object(evidence,'execute') as execute, self.assertRaises(ValueError):
                evidence.capture(case,'synthetic-run',1)
            execute.assert_not_called()

    def test_regressions_call_owner_tests_and_never_promote_acceptance(self):
        with patch.object(evidence,'execute',return_value={'exit_code':0,'status':'pass_with_skips',
                'tests_run':1,'tests_skipped':1}) as execute, patch.object(
                evidence,'revision',return_value={'base_commit':'a'*40,'working_tree_modified':True}):
            record=evidence.regressions()
        self.assertEqual(len(execute.call_args_list),len(evidence.PATTERNS))
        self.assertEqual(record['final_acceptance'],'unverified')
        self.assertEqual(len({call.args[0][-2] for call in execute.call_args_list}),len(evidence.PATTERNS))

    def test_execute_reports_skips_failures_and_redacts_output(self):
        record=evidence.execute([sys.executable,'-c',
            "print('Ran 4 tests'); print('OK (skipped=1)'); print('postgresql://u:secret@localhost/db'); print('Bearer token123')"])
        self.assertEqual((record['status'],record['tests_run'],record['tests_skipped']),('pass_with_skips',4,1))
        self.assertNotIn('secret',record['output']); self.assertNotIn('token123',record['output'])
        self.assertEqual(evidence.execute([sys.executable,'-c','raise SystemExit(1)'])['status'],'fail')

    def test_timeout_and_missing_executable_are_blocked_not_passed(self):
        timed=evidence.execute([sys.executable,'-c','import time; time.sleep(30)'],timeout=.1)
        self.assertEqual(timed['status'],'blocked'); self.assertIsNone(timed['exit_code'])
        missing=evidence.execute(['nonexistent-s06-evidence-test-executable'])
        self.assertEqual(missing['status'],'blocked')

    def test_failed_unittest_summaries_preserve_skips_and_failure_status(self):
        for failure in ('self.fail("synthetic failure")', 'raise RuntimeError("synthetic error")'):
            with self.subTest(failure=failure):
                script = ('import unittest\n'
                    'class Cases(unittest.TestCase):\n'
                    '    def test_failure(self):\n'
                    f'        {failure}\n'
                    '    @unittest.skip("synthetic skip")\n'
                    '    def test_skip(self): pass\n'
                    'unittest.main()\n')
                record = evidence.execute([sys.executable, '-c', script])
                self.assertEqual(record['exit_code'], 1)
                self.assertEqual(record['status'], 'fail')
                self.assertEqual(record['tests_run'], 2)
                self.assertEqual(record['tests_skipped'], 1)
                self.assertIn('FAILED (', record['output'])

    def test_cost_difference_retains_both_signs_and_unknowns(self):
        self.assertEqual(evidence.timing_difference(60,40),-20)
        self.assertEqual(evidence.timing_difference(40,60),20)
        self.assertIsNone(evidence.timing_difference(None,None))
        self.assertIsNone(evidence.timing_difference(40,None))
        for value in (-1,True,float('nan'),float('inf')):
            with self.assertRaises(ValueError): evidence.timing_difference(value,1)

    def test_yaml_captures_are_append_only_and_size_bounded(self):
        with tempfile.TemporaryDirectory() as temp:
            target=Path(temp)/'capture.yml'
            evidence.write_record(target,{'observed':None})
            self.assertIsNone(yaml.safe_load(target.read_text())['observed'])
            with self.assertRaises(ValueError): evidence.write_record(target,{'observed':'changed'})
            with self.assertRaises(ValueError): evidence.write_record(Path(temp)/'large.yml',{'value':'x'*513000})
            with self.assertRaises(ValueError): evidence.write_record(Path(temp)/'capture.txt',{})

    def test_release_audit_rejects_deferred_inputs_and_zip_reference_gaps(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            shutil.copytree(evidence.ROOT/'template',root/'template')
            (root/'evidence').mkdir(); (root/'tests').mkdir()
            (root/'README.md').write_text('Synthetic audit fixture')
            (root/'tests/check.cjs').write_text('// Synthetic supporting file')
            (root/'group.yml').write_text(yaml.safe_dump({'group_id':'group-demo','members':[
                {'student_id':'00000001','github_username':'example-student'}]}))
            (root/'evidence/group-answer.yml').write_text(yaml.safe_dump({
                'requirements':[{'id':'US-01','evidence_refs':['tests/check.cjs']}]}))
            (root/'evidence/cost-benefit.yml').write_text(yaml.safe_dump({'baseline':{'value':None}}))
            (root/'evidence/debugging.yml').write_text(yaml.safe_dump({'cases':[{'id':'F-03'}]}))
            report=evidence.audit(root)
        self.assertEqual(report['status'],'blocked')
        blockers='\n'.join(report['blockers'])
        for phrase in ('cost-benefit.yml','debugging.yml','starter roster','external-broker'):
            self.assertIn(phrase,blockers)
        self.assertNotIn('ZIP policy excludes referenced file: tests/check.cjs', blockers)


class BrokerProbeTests(unittest.TestCase):
    def probe(self, grants, *, notify=True):
        from s06_simulator import transport
        connection = Mock()
        def connect(*args, **kwargs):
            kwargs['on_connect'](connection.client)
            if notify:
                kwargs['on_subscribe'](connection.client, None, 1, grants, None)
            return connection
        with patch.object(transport, 'connect', side_effect=connect), patch.object(
                transport, 'broker', return_value=('synthetic-broker', 1883)):
            result = evidence.broker_probe(.01)
        connection.client.subscribe.assert_called_once_with(
            [(topic, 1) for topic in transport.observer_topics(result['run_id'])])
        connection.stop.assert_called_once_with()
        connection.client.publish.assert_not_called()
        self.assertFalse(result['fixture_published'])
        return result

    def test_pass_requires_all_expected_qos_one_grants(self):
        from paho.mqtt.packettypes import PacketTypes
        from paho.mqtt.reasoncodes import ReasonCode
        for grants in ([1, 1, 1], [ReasonCode(PacketTypes.SUBACK, identifier=1) for _ in range(3)]):
            with self.subTest(grants=grants):
                result = self.probe(grants)
                self.assertEqual(result['status'], 'pass')
                self.assertEqual(result['granted_qos'], [1, 1, 1])
                self.assertIsNone(result['subscription_diagnostic'])

    def test_rejected_or_unexpected_grants_stay_blocked(self):
        from paho.mqtt.packettypes import PacketTypes
        from paho.mqtt.reasoncodes import ReasonCode
        for grants in ([1, 128, 1], [ReasonCode(PacketTypes.SUBACK, identifier=128)] * 3,
                       [1, 0, 1], [1, 2, 1], [1, 1, 1, 1], [True, 1, 1], [1, '1', 1]):
            with self.subTest(grants=grants):
                result = self.probe(grants)
                self.assertEqual(result['status'], 'blocked')
                self.assertTrue(result['subscription_diagnostic'])

    def test_partial_or_missing_grants_stay_blocked(self):
        for grants in ([1, 1], [], None):
            with self.subTest(grants=grants):
                result = self.probe(grants)
                self.assertEqual(result['status'], 'blocked')
                self.assertIn('Expected 3', result['subscription_diagnostic'])
        missing = self.probe(None, notify=False)
        self.assertEqual(missing['status'], 'blocked')
        self.assertIsNone(missing['granted_qos'])
        self.assertIn('No SUBACK', missing['subscription_diagnostic'])

    def test_malformed_broker_values_do_not_leak_into_diagnostics(self):
        result = self.probe([1, 'Bearer private-token', 1])
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['granted_qos'], [1, None, 1])
        self.assertNotIn('private-token', str(result))


if __name__=='__main__': unittest.main()
