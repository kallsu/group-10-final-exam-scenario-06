"""PR 18 live acceptance coordination using unchanged owner interfaces.

Requires a dedicated PostgreSQL database and host browser worker. Never sends
commands directly to MQTT. Human C30 observations cannot be synthesized here.
"""
from contextlib import ExitStack
from dataclasses import asdict
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from uuid import UUID, uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo, conninfo_to_dict
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse
import httpx
import uvicorn

from tools.s06_evidence import capture, redact, revision, utcnow, write_record
from tests.control_dashboard_live import process_logs, stop_test_process
from ingestion.s06_schema import ensure_schema
from ingestion.s06_state_schema import ensure_schema as state_schema
from ingestion.s06_raw_store import SQLiteRawStore
from ingestion.s06_read_store import ControlReadAdapter, MonitoringReadAdapter
from ingestion.s06_state_store import StateRepository
from ingestion.s06_read_api import create_app as read_app
from s06_simulator import inject, reset
from tools.s06_fault_proxy import control
from dashboard.app import create_app
from dashboard.control import ControlGateway

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend-api'))
from app.data.personal_access_repository import PersonalAccessRepository
from app.services.personal_access_service import PersonalAccessService
from app.services.s06_control_service import S06ControlService
from app.routes.s06_control_routes import S06ControlRoutes
from app.data.s06_control_mqtt import S06ControlMqtt

AUTH = {'Authorization': 'Bearer lesson11-peter-granted'}  # public synthetic teaching identity
DENIED = {'Authorization': 'Bearer lesson11-peter-basic'}


def require(value, message):
    if not value:
        raise AssertionError(message)


def encode(value):
    return jsonable_encoder(value, custom_encoder={Decimal: str})


def wait_for(operation, description, timeout=40):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = operation()
        if result:
            return result
        time.sleep(.1)
    raise TimeoutError(description)


def serve(app, port, stack):
    server = uvicorn.Server(uvicorn.Config(app, host='0.0.0.0', port=port,
                                         access_log=False, log_level='warning'))
    thread = threading.Thread(target=server.run, daemon=True)
    def stop():
        server.should_exit = True
        thread.join(timeout=10)
    thread.start(); stack.callback(stop)
    wait_for(lambda: server.started, 'HTTP service startup')


def reports_observed(path, rows):
    """Wait for independent evidence, not merely the SQL consumer's delivery."""
    expected = {row['latest_report']['event_id']: row['latest_report']
                for row in rows if row['metadata']['selected'] and row.get('latest_report')}
    if not expected:
        return True
    if not path.exists():
        return False
    observed = {}
    for line in path.read_text().splitlines():
        try:
            packet = json.loads(line)
        except json.JSONDecodeError:
            # The observer may still be appending its last JSONL record.
            continue
        if '/state/' in packet.get('topic', ''):
            payload = packet.get('payload', {})
            observed[payload.get('event_id')] = payload
    return all(observed.get(event_id) == report for event_id, report in expected.items())


def browser(work, phase, case_id, run_id, *, events=(), history=False, outage=False):
    token = uuid4().hex
    request = work / (token + '.json')
    response = work / (token + '.result.json')
    request.write_text(json.dumps({'url':'http://127.0.0.1:18218','case_id':case_id,'run_id':run_id,
        'events':list(events),'history':history,'outage':outage,
        'screenshot':f'docs/pr18/{phase}/{case_id}-{token[:8]}-390.png'}))
    wait_for(response.exists, 'Host browser observation', timeout=90)
    result = json.loads(response.read_text())
    require(result['status'] == 'pass', 'Browser verification: ' + result.get('error','failed'))
    return result


def api(client, method, path, payload=None, *, denied=False):
    response = client.request(method, '/api/v1/s06/control/' + path,
                              headers=DENIED if denied else AUTH, json=payload)
    if denied:
        require(response.status_code == 403, 'Denied identity must return 403')
    else:
        require(response.status_code in (200,202), f'Control returned HTTP {response.status_code}')
    return response.json()


def tick(client, readings, command=None, vacancy=None, hour=12):
    tick_id = 'accept-' + uuid4().hex
    payload = {'tick_id':tick_id,'utc_time':f'2026-11-25T{hour:02d}:00:00Z','readings':readings}
    if vacancy is not None: payload['vacancy_seconds'] = vacancy
    api(client,'POST','groups/GROUP-01/ticks',payload)
    if command:
        target = 'devices/' + next(iter(readings)) if len(readings)==1 else 'groups/GROUP-01'
        api(client,'POST',target+'/commands',{'tick_id':tick_id,'command':command})
    result = api(client,'POST',f'groups/GROUP-01/ticks/{tick_id}/finalize')
    return result


def reports(reader, run_id, decision):
    selected = {(device['device_id'], row['command_event_id']) for device in decision['devices']
                for row in device['candidates'] if row['selected']}
    def ready():
        rows = reader.command_history(run_id)
        found = {(row['device_id'], row['command_event_id']) for row in rows if row['latest_report']}
        return rows if selected <= found else None
    rows = wait_for(ready, 'Actual correlated device reports')
    for row in rows:
        if (row['device_id'],row['command_event_id']) in selected:
            report = row['latest_report']
            require(report['command_event_id'] == row['command_event_id'] and report['command'] == row['command'],
                    'Report correlation')
            require(row['report_status'] == 'applied', 'Device command was not applied')
    return encode(rows)


def measurements_page(app, rows, finished, record):
    # Only real user interaction produces readings; no browser worker visits this page.
    expected = all(row['latest_report']['reported_state'] == 'off' for row in rows if row['metadata']['selected'])
    require(expected, 'C30 final reports must be OFF before task presentation')
    materials = json.dumps(encode(rows),indent=2).replace('<','\\u003c')
    page = (ROOT / 'tools/pr18_stopwatch.html').read_text().replace('__RECORDS__', materials)
    @app.get('/pr18/c30', response_class=HTMLResponse)
    def c30(): return HTMLResponse(page,headers={'Cache-Control':'no-store'})
    @app.post('/pr18/c30/observation')
    async def observation(request: Request):
        data = await request.json()
        require(data['mode'] in ('baseline','prototype'), 'Unknown measurement mode')
        require(type(data['seconds']) in (int,float) and 0 <= data['seconds'] < 86400, 'Invalid stopwatch reading')
        require(data['winner']=='safety_off' and data['state']=='off' and data['same_operator'] is True,
                'Correct answer and same-operator confirmation required')
        require(type(data['operator']) is str and 0 < len(data['operator'].strip()) <= 80, 'Operator label required')
        if record:
            require(data['operator']==next(iter(record.values()))['operator'], 'Use the same operator')
        require(data['mode'] not in record, 'Measurement already recorded')
        record[data['mode']] = {**data,'received_at_utc':utcnow(),'source':'Human browser stopwatch task'}
        if set(record)=={'baseline','prototype'}: finished.set()
        return {'recorded':True,'complete':finished.is_set()}


def run_case(case_id, phase, direct, work, output, *, human=False):
    run_id = 'p18-' + uuid4().hex[:16] + '-' + case_id[-3:].lower()
    reader = ControlReadAdapter(direct)
    monitor = MonitoringReadAdapter(direct)
    result = {'case_id':case_id,'run_id':run_id,'namespace':'128-354/s06/'+run_id,
              'started_at_utc':utcnow(),'status':'blocked','observations':{}}
    with process_logs() as (temp, children):
        temp = Path(temp)
        raw_path = temp / 'raw.sqlite3'
        raw = SQLiteRawStore(raw_path)
        db = conninfo_to_dict(direct)['dbname']
        read_url = make_conninfo(direct,port=25434)
        write_url = make_conninfo(direct,port=25435)
        gate_dir = temp / 'gates'; gate_dir.mkdir(mode=0o700)
        socket = str(gate_dir / 'control.sock')
        observer_file=temp/'observer.jsonl'
        def spawn(args, name, env):
            log = temp / (name+'.log')
            with log.open('w') as stream:
                process = subprocess.Popen([sys.executable,'-u',*args],cwd=ROOT,env=env,
                    stdout=stream,stderr=subprocess.STDOUT)
            children.callback(stop_test_process,process)
            return log
        env = dict(os.environ,DATABASE_URL=write_url,S06_RUN_ID=run_id,S06_RAW_DB=str(raw_path))
        proxy = spawn(['tools/s06_fault_proxy.py','serve','--upstream-port','5432',
            '--read-port','25434','--write-port','25435','--control-socket',socket],'proxy',env)
        wait_for(lambda:'"ready"' in proxy.read_text(),'Proxy startup')
        logs = []
        try:
            for module in ('ingestion.s06_main','ingestion.s06_state_main','s06_simulator.device'):
                log = spawn(['-m',module],module,env); logs.append(log)
                wait_for(lambda:'subscribed' in log.read_text(),module+' subscription',timeout=75)
            observer=spawn(['-m','s06_simulator.observe','--output',str(observer_file),'--timeout','2400'],
                           'independent-observer',env)
            logs.append(observer)
            wait_for(lambda:'subscribed' in observer.read_text(),'Independent observer subscription',timeout=75)
            with ExitStack() as services:
                publisher = S06ControlMqtt(run_id); services.callback(publisher.stop); publisher.start()
                wait_for(lambda:publisher.connection.connected.is_set(),'Controller connection',timeout=60)
                identity = PersonalAccessService(PersonalAccessRepository(direct))
                service = S06ControlService(identity, StateRepository(write_url),ControlReadAdapter(read_url),
                    publisher,run_id=run_id,group_actor_allowlist={'GROUP-01':frozenset({UUID('13000000-0000-4000-8000-000000000001')})})
                backend = FastAPI(); backend.include_router(S06ControlRoutes(service).router)
                serve(backend,18219,services); serve(read_app(database_url=read_url),18220,services)
                dashboard = create_app(run_id=run_id,database_url=read_url,
                    control_gateway=ControlGateway('http://127.0.0.1:18219','http://127.0.0.1:18220'))
                client = httpx.Client(base_url='http://127.0.0.1:18219',timeout=40)
                services.callback(client.close)
                observed = result['observations']
                observed['known_state'] = reset.sql_counts(direct,run_id)
                require(all(value==0 for value in observed['known_state'].values()),'SQL known state')
                require(reset.raw_count(raw_path,run_id)==0,'Raw known state')
                def inject_case(target, follow=False):
                    # Use the native runner with the actual raw journal and a read-only
                    # known-state connection that is independent of the interrupted writer.
                    args=[sys.executable,'-m','s06_simulator.runner','--case',target,'--run-id',run_id,
                          '--timeout','30','--output',str(temp/(uuid4().hex+'.jsonl'))]
                    if target=='S06-C23': args += ['--fresh','--deliveries','2']
                    elif target!='S06-C20': args += ['--fresh']
                    if follow: args += ['--follow-up']
                    from tools.s06_evidence import execute
                    # Runner needs its own environment; the unchanged service processes
                    # retain their explicit write-gate connection.
                    previous={key:os.environ.get(key) for key in ('DATABASE_URL','S06_RAW_DB')}
                    os.environ.update(DATABASE_URL=direct,S06_RAW_DB=str(raw_path))
                    try: native=execute(args,timeout=180)
                    finally:
                        for key,value in previous.items():
                            if value is None: os.environ.pop(key,None)
                            else: os.environ[key]=value
                    require(native['exit_code']==0,'Native fixture runner failed: '+native['output'][-1500:])
                    records=[json.loads(line) for line in Path(args[args.index('--output')+1]).read_text().splitlines()]
                    observed.setdefault('injections',[]).append({'native':native,'mqtt':records})
                    return sorted({row['event_id'] for row in records if '/telemetry/' in row['topic']})
                def snapshot(ids):
                    items=[]
                    for event_id in ids:
                        reading=monitor.get(run_id,event_id); original=raw.get(run_id,event_id)
                        items.append({'event_id':event_id,'raw':encode(asdict(original)) if original else None,
                                      'processed':encode(asdict(reading)) if reading else None})
                    return items
                ids=[]; decisions=[]
                if case_id in ('S06-C01','S06-C02','S06-C03','S06-C04','S06-C05','S06-C20','S06-C21','S06-C23','S06-C24','S06-C25','S06-C26'):
                    if case_id=='S06-C24': control(socket,'interrupt','write')
                    ids=inject_case(case_id)
                    if case_id in ('S06-C21','S06-C25'):
                        wait_for(lambda:'rejected' in logs[0].read_text(),'Ingestion rejection')
                        require(all(row['raw'] is None and row['processed'] is None for row in snapshot(ids)), 'Rejected event was stored')
                    elif case_id=='S06-C24':
                        wait_for(lambda:'sql_failed' in logs[0].read_text(),'SQL write fault')
                        observed['during_write_outage']=snapshot(ids)
                        require(all(row['raw'] and row['processed'] is None for row in observed['during_write_outage']),'Raw-only write failure')
                        control(socket,'restore','write')
                        observed['after_write_restore']=snapshot(ids)
                        require(all(row['processed'] is None for row in observed['after_write_restore']),'Unexpected replay')
                        fresh=inject_case(case_id,follow=True)
                        wait_for(lambda:all(monitor.get(run_id,event_id) for event_id in fresh),'Fresh SQL recovery')
                        observed['fresh_after_restore']=snapshot(fresh); ids += fresh
                    else:
                        wait_for(lambda:all(monitor.get(run_id,event_id) for event_id in ids),'SQL telemetry storage')
                        require(all(row['raw'] and row['processed'] for row in snapshot(ids)),'Raw/SQL trace')
                    observed['telemetry']=snapshot(ids)
                    if case_id in ('S06-C01','S06-C02','S06-C03','S06-C04','S06-C23'):
                        reading=monitor.get(run_id,ids[0]); command={'S06-C01':'cool','S06-C02':'ventilate','S06-C03':'turn lights on',
                            'S06-C04':'switch non-essential load off','S06-C23':'cool'}[case_id]
                        value=float(reading.value) if isinstance(reading.value,Decimal) else reading.value
                        decisions.append(tick(client,{'SITE-01':{reading.sensor_field:value}},command))
                    if case_id=='S06-C05':
                        readings=[monitor.get(run_id,event_id) for event_id in ids]
                        require(len(readings)==2 and len({(r.sensor_field,r.value,r.unit,r.status) for r in readings})==1,'Typed supplier equivalence')
                elif case_id in ('S06-C06','S06-C22'):
                    if case_id=='S06-C06':
                        decisions.append(tick(client,{'SITE-01':{},'SITE-02':{}},'cool'))
                    else:
                        tick_id='single-'+uuid4().hex
                        api(client,'POST','groups/GROUP-01/ticks',{'tick_id':tick_id,'utc_time':'2026-11-25T12:00:00Z','readings':{'SITE-01':{}}})
                        api(client,'POST','devices/SITE-01/commands',{'tick_id':tick_id,'command':'cool'})
                        decisions.append(api(client,'POST',f'groups/GROUP-01/ticks/{tick_id}/finalize'))
                elif case_id=='S06-C07': decisions.append(tick(client,{'SITE-01':{}},hour=18))
                elif case_id=='S06-C08':
                    decisions.append(tick(client,{'SITE-01':{'motion_status':True}},'turn lights on'))
                    reports(reader,run_id,decisions[-1])
                    boundary=tick(client,{'SITE-01':{'motion_status':False}},vacancy=59)
                    require(not any(d['candidates'] for d in boundary['devices']),'Vacancy dispatched at 59 seconds')
                    observed['at_59_seconds']=encode(reader.device_state(run_id,'SITE-01'))
                    require(observed['at_59_seconds']['actuators']['lighting']=='on','Lighting not ON at 59 seconds')
                    decisions.append(tick(client,{'SITE-01':{'motion_status':False}},vacancy=60))
                elif case_id in ('S06-C09','S06-C30'):
                    decisions.append(tick(client,{'SITE-01':{'electricity_consumption':1200},'SITE-02':{'electricity_consumption':1200}},
                                          'switch non-essential load on'))
                    reports(reader,run_id,decisions[-1])
                    if case_id=='S06-C09':
                        reverse='reverse-'+uuid4().hex
                        api(client,'POST','groups/GROUP-01/ticks',{'tick_id':reverse,'utc_time':'2026-11-25T12:00:00Z',
                                                                  'readings':{'SITE-01':{},'SITE-02':{}}})
                        api(client,'POST','groups/GROUP-01/commands',{'tick_id':reverse,'command':'switch non-essential load on'})
                        api(client,'POST','groups/GROUP-01/ticks',{'tick_id':reverse,'utc_time':'2026-11-25T12:00:00Z',
                            'readings':{'SITE-01':{'electricity_consumption':1200},'SITE-02':{'electricity_consumption':1200}}})
                        decisions.append(api(client,'POST',f'groups/GROUP-01/ticks/{reverse}/finalize'))
                        observed['arrival_orders']=['automatic-before-manual','manual-before-automatic']
                observed['decisions']=decisions
                if decisions:
                    observed['commands_and_reports']=reports(reader,run_id,decisions[-1])
                    if case_id in ('S06-C09','S06-C30'):
                        require(len(observed['commands_and_reports'])==4*len(decisions),'Both conflict candidates must be stored per device')
                        require(all(row['command']=='switch non-essential load off' for row in observed['commands_and_reports'] if row['metadata']['selected']), 'Safety OFF selection')
                    if case_id=='S06-C08': require(reader.device_state(run_id,'SITE-01')['actuators']['lighting']=='off','60-second OFF')
                    if case_id=='S06-C23':
                        require(reset.raw_count(raw_path,run_id)==1,'Duplicate raw count')
                        require(len(reader.reports(run_id))==1 and 'duplicate' in logs[0].read_text(),'Duplicate count/log/effect')
                    effects={'S06-C01':29,'S06-C02':70,'S06-C03':'on','S06-C04':900,
                             'S06-C06':29,'S06-C22':29,'S06-C23':29,'S06-C07':900,'S06-C09':900,'S06-C30':900}
                    if case_id in effects:
                        for row in observed['commands_and_reports']:
                            if row['metadata']['selected']:
                                require(row['latest_report']['effect']['value']==effects[case_id],'Actual device effect')
                # Denied control must not add history or dispatch candidates.
                before=len(reader.command_history(run_id))
                api(client,'POST','groups/GROUP-01/ticks',{'tick_id':'denied','utc_time':'2026-11-25T12:00:00Z','readings':{'SITE-01':{}}},denied=True)
                require(len(reader.command_history(run_id))==before,'Denied request changed command history')
                observed['permission_denial_http_status']=403
                human_done=threading.Event(); human_readings={}
                if case_id=='S06-C30': measurements_page(dashboard,observed['commands_and_reports'],human_done,human_readings)
                serve(dashboard,18218,services)
                browser_events=observed.get('telemetry',[])
                observed['browser']=[browser(work,phase,case_id,run_id,events=browser_events,
                                             history=observed.get('commands_and_reports',[]))]
                if case_id=='S06-C26':
                    control(socket,'interrupt','read')
                    observed['read_outage_browser']=browser(work,phase,case_id,run_id,events=browser_events,outage=True)
                    with httpx.Client() as read_client:
                        response=read_client.get('http://127.0.0.1:18220/api/v1/s06/readings',params={'run_id':run_id,'event_id':ids[0]})
                        require(response.status_code==503 and response.json()=={'error':'Read service unavailable'},'Safe API 503')
                        observed['read_outage_api']={'status':response.status_code,'body':response.json()}
                    control(socket,'restore','read')
                    observed['restored_browser']=browser(work,phase,case_id,run_id,events=browser_events)
                    observed['restored_telemetry']=snapshot(ids)
                if case_id=='S06-C30':
                    print(f'C30_READY {phase}: http://127.0.0.1:18218/pr18/c30',flush=True)
                    if human:
                        require(human_done.wait(1800),'C30 human observations pending')
                        observed['human_stopwatch']=human_readings
                        observed['difference_seconds']=human_readings['prototype']['seconds']-human_readings['baseline']['seconds']
                    else:
                        result['status']='blocked'; observed['human_stopwatch']=None
                wait_for(lambda: reports_observed(observer_file, observed.get('commands_and_reports', [])),
                         'Independent MQTT report capture', timeout=60)
                if case_id!='S06-C30' or human_done.is_set(): result['status']='pass'
        except Exception as error:
            result['error']=redact(type(error).__name__+': '+str(error))
            result['status']='fail'
        finally:
            if Path(socket).exists():
                control(socket,'restore','read'); control(socket,'restore','write')
            if observer_file.exists():
                result['observations']['independent_mqtt']=[json.loads(line) for line in observer_file.read_text().splitlines()]
            result['service_logs']={log.name:redact(log.read_text()[-18000:]) for log in logs}
            result['finished_at_utc']=utcnow()
            result['final_counts']=reset.sql_counts(direct,run_id)
            write_record(output,result)
    return result


def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase',required=True)
    parser.add_argument('--browser-work',type=Path,required=True)
    parser.add_argument('--human',action='store_true')
    parser.add_argument('--case',dest='case_id')
    args=parser.parse_args()
    base=os.environ['S06_ACCEPTANCE_DATABASE_URL']
    fields=conninfo_to_dict(base)
    require(fields.get('host') in ('127.0.0.1','localhost'),'Dedicated loopback SQL required')
    args.browser_work.mkdir(parents=True,exist_ok=True)
    with psycopg.connect(base) as conn: ensure_schema(conn); state_schema(conn)
    PersonalAccessRepository(base).ensure_schema()
    cases=[args.case_id] if args.case_id else [row['id'] for row in inject.load_matrix()['public_cases']]
    results=[]
    for case_id in cases:
        output=ROOT/'evidence/pr18'/f'{args.phase}-{case_id}.yml'
        require(not output.exists(),'Choose a fresh phase; captures are never overwritten')
        result=run_case(case_id,args.phase,base,args.browser_work,output,human=args.human)
        results.append(result)
        print(case_id,result['status'],result.get('error',''),flush=True)
    return 1 if any(row['status']=='fail' for row in results) else 2 if any(row['status']=='blocked' for row in results) else 0


if __name__=='__main__': raise SystemExit(main())
