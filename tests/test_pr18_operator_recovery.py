"""Opt-in explicit operator recovery; does not assume public-broker offline queues.

Set S06_OPERATOR_RECOVERY_DATABASE_URL to disposable loopback PostgreSQL.
S06_MQTT_HOST/PORT select the broker. Optional S06_OPERATOR_RECOVERY_OUTPUT
retains an append-only YAML capture outside the checkout.
"""
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from uuid import uuid4


@unittest.skipUnless(os.getenv('S06_OPERATOR_RECOVERY_DATABASE_URL'), 'requires disposable SQL and live MQTT')
class OperatorRecoveryTests(unittest.TestCase):
    def test_fresh_authorized_tick_recovers_after_offline_command_is_unconfirmed(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo, conninfo_to_dict
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from tools.pr18_live import wait_for, encode
        from tests.control_dashboard_live import process_logs, stop_test_process
        from tests.test_s06_control_api import Identity, AUTHORIZED
        from app.services.s06_control_service import S06ControlService
        from app.routes.s06_control_routes import S06ControlRoutes
        from app.data.s06_control_mqtt import S06ControlMqtt
        from ingestion.s06_schema import ensure_schema
        from ingestion.s06_state_schema import ensure_schema as state_schema
        from ingestion.s06_read_store import ControlReadAdapter
        from ingestion.s06_state_store import StateRepository
        from tools.s06_evidence import write_record, utcnow
        from s06_simulator import transport

        root=Path(__file__).resolve().parents[1]
        base=os.environ['S06_OPERATOR_RECOVERY_DATABASE_URL']
        self.assertIn(conninfo_to_dict(base).get('host'), ('127.0.0.1','localhost'))
        output=os.getenv('S06_OPERATOR_RECOVERY_OUTPUT')
        if output:
            self.assertFalse(Path(output).exists(), 'Choose a new capture path')
        schema='operator_recovery_'+uuid4().hex
        run='operator-'+uuid4().hex[:20]
        url=make_conninfo(base,options='-c search_path='+schema)
        capture={'run_id':run,'broker':dict(zip(('host','port'),transport.broker())),
                 'started_at_utc':utcnow(),'status':'fail',
                 'identity_scope':'Existing test-only authorized/denied identity fixture; real controller, MQTT and SQL',
                 'policy':'Explicit fresh authorized tick; no automatic replay; original remains unconfirmed'}
        with psycopg.connect(base,autocommit=True) as c:
            c.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        try:
            with psycopg.connect(url) as c: ensure_schema(c); state_schema(c)
            reader=ControlReadAdapter(url)
            with process_logs() as (temp,children), ExitStack() as stack:
                temp=Path(temp); logs={}
                env={**os.environ,'DATABASE_URL':url,'S06_RUN_ID':run}
                def spawn(module,name,extra=()):
                    log=temp/(name+'.log'); logs[name]=log
                    with log.open('w') as f:
                        p=subprocess.Popen([sys.executable,'-u','-m',module,*extra],cwd=root,env=env,
                                           stdout=f,stderr=subprocess.STDOUT)
                    children.callback(stop_test_process,p)
                    wait_for(lambda:'subscribed' in log.read_text(),name+' subscription',timeout=75)
                    return p
                spawn('ingestion.s06_state_main','state')
                observed=temp/'observer.jsonl'
                spawn('s06_simulator.observe','observer',('--output',str(observed),'--timeout','240'))
                first=spawn('s06_simulator.device','device-before')
                self.assertIn('granted_qos=[1]',logs['device-before'].read_text())
                stop_test_process(first)
                publisher=S06ControlMqtt(run); stack.callback(publisher.stop); publisher.start()
                self.assertTrue(publisher.connection.connected.wait(60))
                service=S06ControlService(Identity(),StateRepository(url),reader,publisher,run_id=run,
                    group_actor_allowlist={'GROUP-01':frozenset({AUTHORIZED})})
                app=FastAPI(); app.include_router(S06ControlRoutes(service).router)
                client=stack.enter_context(TestClient(app))
                prefix='/api/v1/s06/control'
                auth={'Authorization':'Bearer authorized'}
                def post(path,payload=None,headers=auth):
                    response=client.post(prefix+path,json=payload,headers=headers)
                    return response
                def tick(tick_id):
                    inputs={'tick_id':tick_id,'utc_time':datetime.now(timezone.utc).replace(hour=12).isoformat(),
                            'readings':{'SITE-01':{'room_humidity':65}}}
                    self.assertEqual(post('/groups/GROUP-01/ticks',inputs).status_code,202)
                    self.assertEqual(post('/devices/SITE-01/commands',{'tick_id':tick_id,'command':'ventilate'}).status_code,202)
                    response=post('/groups/GROUP-01/ticks/'+tick_id+'/finalize')
                    self.assertEqual(response.status_code,202)
                    rows=reader.command_history(run,device_id='SITE-01')
                    row=next(r for r in rows if r['metadata']['automation']['tick_id']==tick_id)
                    capture.setdefault('ticks',[]).append({'inputs':inputs,'response':response.json(),'command_event_id':row['command_event_id']})
                    return row['command_event_id']
                original=tick('offline-'+uuid4().hex)
                self.assertIsNone(reader.command_history(run,command_event_id=original)[0]['latest_report'])
                spawn('s06_simulator.device','device-restored')
                time.sleep(15)
                capture['original_after_reconnect']=encode(reader.command_history(run,command_event_id=original))
                self.assertIsNone(capture['original_after_reconnect'][0]['latest_report'],
                                  'Broker delivered the queued command; inspect it rather than treating it as unconfirmed')
                denied=post('/groups/GROUP-01/ticks',{'tick_id':'denied','utc_time':utcnow(),'readings':{'SITE-01':{}}},
                            headers={'Authorization':'Bearer other'})
                self.assertEqual(denied.status_code,403)
                capture['denied_http_status']=denied.status_code
                # Synthetic operator rechecks current inputs and explicitly authorizes a new tick.
                fresh=tick('operator-recovery-'+uuid4().hex)
                self.assertNotEqual(original,fresh)
                wait_for(lambda:reader.command_history(run,command_event_id=fresh)[0]['latest_report'],
                         'Fresh command actual state report',timeout=60)
                capture['history']=encode(reader.command_history(run))
                old=next(r for r in capture['history'] if r['command_event_id']==original)
                new=next(r for r in capture['history'] if r['command_event_id']==fresh)
                self.assertIsNone(old['latest_report'])
                self.assertEqual(new['report_status'],'applied')
                self.assertEqual(new['latest_report']['effect'],{'field':'room_humidity','value':70,'unit':'%RH'})
                self.assertEqual(new['latest_report']['command_event_id'],fresh)
                self.assertEqual(new['report_count'],1)
                # Re-finalizing either closed tick must not redispatch it.
                for tick_record in capture['ticks']:
                    response=post('/groups/GROUP-01/ticks/'+tick_record['inputs']['tick_id']+'/finalize')
                    self.assertEqual(response.json(),tick_record['response'])
                time.sleep(2)
                packets=[json.loads(line) for line in observed.read_text().splitlines()]
                commands=[p for p in packets if '/command/' in p['topic']]
                states=[p for p in packets if '/state/' in p['topic']]
                self.assertEqual(sorted(p['event_id'] for p in commands),sorted([original,fresh]))
                self.assertEqual(len(states),1)
                self.assertEqual(states[0]['payload']['command_event_id'],fresh)
                self.assertTrue(all(p['qos']==1 and not p['retain'] for p in packets))
                capture.update(independent_mqtt=packets,service_logs={k:v.read_text() for k,v in logs.items()},status='pass')
        finally:
            with psycopg.connect(base,autocommit=True) as c:
                c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
                self.assertIsNone(c.execute('SELECT schema_name FROM information_schema.schemata WHERE schema_name=%s',(schema,)).fetchone())
            capture.update(finished_at_utc=utcnow(),owned_schema_removed=True)
            if output: write_record(output,capture)


if __name__=='__main__': unittest.main()
