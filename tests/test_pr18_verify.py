"""Synthetic capture fixtures verify that labels cannot substitute for evidence."""
from copy import deepcopy
from pathlib import Path
import shutil
import tempfile
import unittest

from tools.pr18_verify import verify_case, ROOT
from s06_simulator.device import COMMANDS


class CaptureVerificationTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.root=Path(folder.name)
        image=self.root/'docs/pr18/fixture.png';image.parent.mkdir(parents=True)
        shutil.copy(ROOT/'evidence/f04/initial-outage-390.png',image)
        run='synthetic-unit'; namespace='128-354/s06/'+run
        rows=[];packets=[]
        for device in ('SITE-01','SITE-02'):
            command='switch non-essential load off';event='synthetic-'+device
            report={'event_id':event+'-report','command_event_id':event,'command':command,
                    'reported_state':'off','effect':COMMANDS[command][2]}
            rows.append({'device_id':device,'command_event_id':event,'command':command,
                         'metadata':{'selected':True},'latest_report':report,'report_status':'applied'})
            rows.append({'device_id':device,'command_event_id':event+'-loser',
                         'command':'switch non-essential load on','metadata':{'selected':False},
                         'latest_report':None,'report_status':'awaiting_report'})
            packets += [{'topic':namespace+'/command/'+device,'qos':1,'retain':False,
                         'payload':{'device_id':device,'event_id':event}},
                        {'topic':namespace+'/state/'+device,'qos':1,'retain':False,'payload':report}]
        self.record={'case_id':'S06-C30','run_id':run,'namespace':namespace,'status':'pass',
            'service_logs':{'s06_simulator.device.log':'broker=test.mosquitto.org:1883'},
            'observations':{'known_state':{'s06_commands':0},'independent_mqtt':packets,
                'commands_and_reports':rows,'permission_denial_http_status':403,
                'browser':[{'status':'pass','run_id':run,'screenshot':'docs/pr18/fixture.png'}]}}

    def test_technical_proof_cannot_pass_unmeasured_c30(self):
        result=verify_case(self.record,self.root)
        self.assertEqual(result['technical_status'],'pass')
        self.assertEqual(result['acceptance_status'],'blocked')
        self.assertIn('preserve nulls',result['blockers'][0])

    def test_missing_mqtt_report_invalidates_declared_pass(self):
        self.record['observations']['independent_mqtt'].pop()
        result=verify_case(self.record,self.root)
        self.assertEqual(result['technical_status'],'fail')
        self.assertIn('MQTT report does not match persisted report',result['blockers'])

    def measured_record(self, baseline, prototype, difference):
        record=deepcopy(self.record)
        record['observations']['human_stopwatch']={
            mode:{'operator':'synthetic operator','same_operator':True,
                  'winner':'safety_off','state':'off','seconds':seconds}
            for mode,seconds in (('baseline',baseline),('prototype',prototype))}
        record['observations']['difference_seconds']=difference
        return record

    def test_null_or_missing_readings_remain_blocked(self):
        for baseline,prototype in ((None,None),(None,20),(20,None)):
            with self.subTest(baseline=baseline,prototype=prototype):
                record=self.measured_record(baseline,prototype,None)
                result=verify_case(record,self.root)
                self.assertEqual(result['technical_status'],'pass')
                self.assertEqual(result['acceptance_status'],'blocked')
                self.assertIn('Actual C30 stopwatch readings unavailable; preserve nulls',result['blockers'])
        record=self.measured_record(20,10,-10)
        del record['observations']['human_stopwatch']['baseline']['seconds']
        self.assertEqual(verify_case(record,self.root)['acceptance_status'],'blocked')

    def test_invalid_readings_fail_without_crashing(self):
        for seconds in (True,'20',-1,float('nan'),float('inf')):
            for mode in ('baseline','prototype'):
                with self.subTest(seconds=seconds,mode=mode):
                    record=self.measured_record(20,10,-10)
                    record['observations']['human_stopwatch'][mode]['seconds']=seconds
                    result=verify_case(record,self.root)
                    self.assertEqual(result['acceptance_status'],'fail')
                    self.assertIn('Stopwatch readings must be finite, nonnegative numbers',result['blockers'])

    def test_measured_pair_requires_numeric_correct_difference(self):
        for difference in (None,True,'-10',0,float('nan'),float('inf')):
            with self.subTest(difference=difference):
                result=verify_case(self.measured_record(20,10,difference),self.root)
                self.assertEqual(result['acceptance_status'],'fail')
                self.assertIn('Stopwatch difference mismatch',result['blockers'])
        record=self.measured_record(20,10,-10)
        del record['observations']['difference_seconds']
        self.assertEqual(verify_case(record,self.root)['acceptance_status'],'fail')

    def test_valid_measured_pairs_preserve_both_signs_and_zero(self):
        for baseline,prototype,difference in ((20,10,-10),(10,20,10),(0,0,0)):
            with self.subTest(difference=difference):
                result=verify_case(self.measured_record(baseline,prototype,difference),self.root)
                self.assertEqual(result['acceptance_status'],'pass')
                self.assertEqual(result['blockers'],[])

    def test_missing_selected_commands_invalidates_declared_pass(self):
        self.record['observations']['commands_and_reports']=[]
        result=verify_case(self.record,self.root)
        self.assertEqual(result['acceptance_status'],'fail')

    def test_browser_artifact_must_exist_and_be_included(self):
        self.record['observations']['browser'][0]['screenshot']='docs/private/absent.png'
        result=verify_case(self.record,self.root)
        self.assertEqual(result['acceptance_status'],'fail')
        self.assertIn('Screenshot missing, escaping or excluded from ZIP',result['blockers'])


if __name__=='__main__': unittest.main()
