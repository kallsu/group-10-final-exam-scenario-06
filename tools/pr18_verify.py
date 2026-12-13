"""Check actual PR 18 live captures independently of the coordinator's pass label."""
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import struct
import sys

import yaml

from tools.s06_evidence import ROOT, timing_difference, utcnow, write_record
sys.path.insert(0,str(ROOT/'tools'))
from tools.project import includable
from s06_simulator.device import COMMANDS


def verify_case(record, root=ROOT):
    problems=[]
    def check(value,message):
        if not value: problems.append(message)
    case=record['case_id']; observed=record['observations']; run=record['run_id']
    namespace='128-354/s06/'+run
    check(record.get('status') in ('pass','blocked') if case=='S06-C30' else record.get('status')=='pass',
          'Coordinator did not complete this case successfully')
    check(record['namespace']==namespace,'Namespace mismatch')
    check(observed.get('known_state') and all(n==0 for n in observed['known_state'].values()),'Known SQL state not empty')
    check('test.mosquitto.org:1883' in record.get('service_logs',{}).get('s06_simulator.device.log',''),
          'Required external device broker not evidenced')
    packets=observed.get('independent_mqtt',[])
    check(bool(packets),'Independent MQTT observations missing')
    check(all(p['topic'].startswith(namespace+'/') and p['qos']==1 and p['retain'] is False for p in packets),
          'MQTT namespace, QoS or retain mismatch')
    selected=[row for row in observed.get('commands_and_reports',[]) if row['metadata']['selected']]
    control_cases={f'S06-C{n:02d}' for n in (1,2,3,4,6,7,8,9,22,23,30)}
    check(case not in control_cases or bool(selected),'Control commands/reports missing')
    command_packets={(p['payload']['device_id'],p['payload']['event_id']) for p in packets if '/command/' in p['topic']}
    state_packets={p['payload']['event_id']:p['payload'] for p in packets if '/state/' in p['topic']}
    check(command_packets=={(row['device_id'],row['command_event_id']) for row in selected},
          'Unexpected or missing MQTT command publication')
    for row in observed.get('commands_and_reports',[]):
        key=(row['device_id'],row['command_event_id'])
        report=row.get('latest_report')
        if row['metadata']['selected']:
            check(key in command_packets,'Selected command not independently observed')
            check(report is not None,'Selected command has no actual device report')
            if report:
                check(report['command_event_id']==row['command_event_id'] and report['command']==row['command']
                      and row['report_status']=='applied','Actual report correlation/status mismatch')
                check(state_packets.get(report['event_id'])==report,'MQTT report does not match persisted report')
                expected=COMMANDS[row['command']]
                check(report['reported_state']==expected[1] and report['effect']==expected[2],'Canonical device state/effect mismatch')
        else:
            check(key not in command_packets and report is None,'Losing candidate dispatched/reported')
    if selected:
        expected_targets={'SITE-01','SITE-02'} if case in ('S06-C06','S06-C09','S06-C30') else {'SITE-01'}
        check({row['device_id'] for row in selected}==expected_targets,'Control target expanded or missing')
    telemetry_cases={f'S06-C{n:02d}' for n in (1,2,3,4,5,20,21,23,24,25,26)}
    check(case not in telemetry_cases or bool(observed.get('telemetry')),'Telemetry/raw/SQL observations missing')
    matrix=json.loads((ROOT/'fixtures/scenario-cases.yml').read_text())
    fixture=next(item for item in matrix['fixtures'] if item['id']=='S06-X'+case[-2:])
    expected_value=fixture['payload'].get('sensor_value',fixture['expected'].get('processed_value'))
    for item in observed.get('telemetry',[]):
        raw=item['raw']; processed=item['processed']
        check(any(p['event_id']==item['event_id'] and '/telemetry/' in p['topic'] for p in packets),
              'Telemetry not independently observed')
        if processed:
            check(raw is not None,'Processed row has no durable raw event')
            if raw:
                check(raw['event_id']==processed['event_id']==item['event_id'] and raw['run_id']==processed['run_id']==run,
                      'Raw/SQL identity mismatch')
                original=raw['payload']['value']
                if isinstance(original,bool):
                    check(processed['boolean_value'] is original,'Original Boolean not preserved')
                else:
                    check(Decimal(processed['numeric_value'])==Decimal(str(original)),'Original numeric not preserved')
                check(raw['payload']['unit']==processed['unit'] and processed['status']=='accepted','Unit/status mismatch')
                if type(expected_value) in (int,float,bool):
                    check(original==expected_value,'Published value differs from the required fixture')
        elif case not in ('S06-C21','S06-C24','S06-C25'):
            problems.append('Expected processed event missing')
    if case in ('S06-C21','S06-C25'):
        check(all(row['raw'] is None and row['processed'] is None for row in observed.get('telemetry',[])),
              'Rejected telemetry was stored')
    if case=='S06-C05':
        rows=[row['processed'] for row in observed.get('telemetry',[]) if row['processed']]
        check(len(rows)==2 and len({(row['sensor_field'],row['numeric_value'],row['unit'],row['status']) for row in rows})==1,
              'Two supplier readings are not typed-equivalent')
    browser_records=list(observed.get('browser',[]))
    check(bool(browser_records),'Browser observation missing')
    browser_records += [observed[key] for key in ('read_outage_browser','restored_browser') if key in observed]
    for browser in browser_records:
        check(browser['status']=='pass' and browser['run_id']==run,'Browser observation failed or out of scope')
        image=(Path(root)/browser['screenshot']).resolve()
        check(image.is_relative_to(Path(root).resolve()) and image.is_file() and includable(browser['screenshot']),
              'Screenshot missing, escaping or excluded from ZIP')
        if image.is_file():
            header=image.read_bytes()[:24]
            check(header[:8]==b'\x89PNG\r\n\x1a\n' and struct.unpack('>I',header[16:20])[0]==390,
                  'Screenshot is not a 390 px PNG')
    check(observed.get('permission_denial_http_status')==403,'Permission denial not captured')
    if case=='S06-C23':
        counts=record['final_counts']
        check(counts['s06_processed_readings']==counts['s06_raw_events']==counts['s06_state_reports']==1,
              'Duplicate caused extra storage/effects')
        telemetry=[p for p in packets if '/telemetry/' in p['topic']]
        check(len(telemetry)>=2 and len({p['event_id'] for p in telemetry})==1,'Duplicate deliveries do not share one ID')
        check('duplicate' in record['service_logs']['ingestion.s06_main.log'],'Duplicate log missing')
    if case=='S06-C24':
        for key in ('during_write_outage','after_write_restore'):
            check(all(row['raw'] and row['processed'] is None for row in observed.get(key,[]))
                  and bool(observed.get(key)), 'Failed write did not remain raw-only/missed')
        check(bool(observed.get('fresh_after_restore')) and all(row['raw'] and row['processed'] for row in observed['fresh_after_restore']),
              'Fresh event recovery missing')
    if case=='S06-C26':
        check(observed.get('read_outage_api')=={'status':503,'body':{'error':'Read service unavailable'}},'Safe API 503 missing')
        check(observed.get('restored_telemetry')==observed.get('telemetry'),'Same-event recovery changed stored readings')
    if case=='S06-C08':
        check(observed.get('at_59_seconds',{}).get('actuators',{}).get('lighting')=='on','59-second boundary missing')
        check(any(row['command']=='turn lights off' and row['latest_report']['reported_state']=='off' for row in selected),
              '60-second OFF report missing')
    if case=='S06-C09':
        check(observed.get('arrival_orders')==['automatic-before-manual','manual-before-automatic'],'Both arrival orders missing')
    if case in ('S06-C09','S06-C30'):
        rows=observed.get('commands_and_reports',[])
        check(len(rows)==(8 if case=='S06-C09' else 4) and
              {row['command'] for row in rows}=={'switch non-essential load off','switch non-essential load on'},
              'Both conflict candidates are not persisted for each device/tick')
        check(len(selected)==(4 if case=='S06-C09' else 2),'Selected group reports incomplete')
        check(all(row['command']=='switch non-essential load off' and row['latest_report']['reported_state']=='off' for row in selected),
              'Safety OFF/final OFF mismatch')
    human_pending=False
    if case=='S06-C30':
        human=observed.get('human_stopwatch')
        human_pending=(not isinstance(human,dict) or set(human)!={'baseline','prototype'}
                       or any(not isinstance(human[name],dict) or human[name].get('seconds') is None
                              for name in ('baseline','prototype')))
        if not human_pending:
            values=[human[name] for name in ('baseline','prototype')]
            check(bool(values[0].get('operator')) and values[0].get('operator')==values[1].get('operator')
                  and all(value.get('same_operator') is True for value in values),
                  'Same-operator confirmation missing')
            check(all(value.get('winner')=='safety_off' and value.get('state')=='off' for value in values),'Human answer incorrect')
            try:
                expected_difference=timing_difference(values[0]['seconds'],values[1]['seconds'])
            except ValueError:
                problems.append('Stopwatch readings must be finite, nonnegative numbers')
            else:
                difference=observed.get('difference_seconds')
                check(type(difference) in (int,float) and math.isfinite(difference)
                      and expected_difference==difference,'Stopwatch difference mismatch')
    return {'case_id':case,'run_id':run,'technical_status':'fail' if problems else 'pass',
            'acceptance_status':'fail' if problems else 'blocked' if human_pending else 'pass',
            'blockers':problems+(['Actual C30 stopwatch readings unavailable; preserve nulls'] if human_pending else [])}


def verify_phase(phase, root=ROOT):
    paths=sorted((Path(root)/'evidence/pr18').glob(phase+'-S06-C*.yml'))
    results=[]
    for path in paths:
        record=yaml.safe_load(path.read_text(encoding='utf-8'))
        result=verify_case(record,root)
        result['capture']=path.relative_to(root).as_posix()
        result['sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
        results.append(result)
    expected={f'S06-C{n:02d}' for n in (*range(1,10),*range(20,27),30)}
    complete=(len(results)==17 and len({row['run_id'] for row in results})==17
              and {row['case_id'] for row in results}==expected
              and all(row['acceptance_status']=='pass' for row in results))
    return {'phase':phase,'checked_at_utc':utcnow(),'complete_clean_acceptance_run':complete,
            'cases_passed':sum(row['acceptance_status']=='pass' for row in results),
            'cases_blocked':sum(row['acceptance_status']=='blocked' for row in results),
            'cases_failed':sum(row['acceptance_status']=='fail' for row in results),'cases':results}


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase',required=True);parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    result=verify_phase(args.phase)
    write_record(args.output,result)
    print(yaml.safe_dump(result,sort_keys=False))
