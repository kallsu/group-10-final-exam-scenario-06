"""PR 18: thin evidence coordination over the existing owners' tools and tests.

No command in this module implements rules, dispatch, migrations or fault hooks.
Regression success, transport capture and final scenario acceptance stay distinct.
"""
from __future__ import annotations

import argparse
import hashlib
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

import yaml

ROOT = Path(__file__).resolve().parents[1]
PATTERNS = (
    'test_s06_simulator.py', 'test_s06_device.py', 'test_s06_storage.py',
    'test_s06_ingestion.py', 'test_s06_runner.py', 'test_s06_state.py',
    'test_s06_control_api.py', 'test_s06_automation.py', 'test_s06_tick_regressions.py',
    'test_s06_fault_proxy.py', 'test_dashboard*.py', 'test_control_dashboard_cleanup.py',
    'test_submission_contract.py', 'test_s06_evidence.py',
)
SQL_FLAGS = ('S06_STORAGE_TEST_DATABASE_URL', 'S06_RESET_TEST_DATABASE_URL',
             'S06_STATE_TEST_DATABASE_URL', 'S06_FAULT_TEST_DATABASE_URL',
             'S06_DASHBOARD_TEST_DATABASE_URL')
MQTT_FLAGS = ('S06_LIVE_MQTT', 'S06_INGESTION_MQTT_TEST', 'S06_STATE_MQTT_TEST')
STORIES = {
    'US-01': ('20',), 'US-02': ('05', '06'),
    'US-03': ('01', '02', '03', '04', '07', '08'), 'US-04': ('09',),
    'US-05': ('22',), 'US-06': ('21', '23', '24', '25', '26'), 'US-07': ('30',),
}


def utcnow():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def redact(value):
    value = re.sub(r'([a-z][a-z0-9+.-]*://)[^\s/@]+:[^\s/@]*@', r'\1[redacted]@', value,
                   flags=re.IGNORECASE)
    value = re.sub(r'(?i)Bearer\s+[^\s\"\'<>]+', 'Bearer [redacted]', value)
    return re.sub(r'(?i)(password\s*=\s*)(?:\'[^\']*\'|\"[^\"]*\"|[^\s;]+)',
                  r'\1[redacted]', value)


def execute(args, *, cwd=ROOT, timeout=240):
    """Capture a fixed argument array, with bounded process-tree cleanup."""
    started = utcnow()
    clock = time.monotonic()
    options = {'start_new_session': True} if os.name != 'nt' else {}
    process = None
    try:
        process = subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, errors='replace', **options)
        output, _ = process.communicate(timeout=timeout)
        code, status = process.returncode, 'pass' if process.returncode == 0 else 'fail'
    except subprocess.TimeoutExpired:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                           capture_output=True, timeout=15, check=False)
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        output, _ = process.communicate(timeout=15)
        code, status = None, 'blocked'
        output += '\nEvidence command exceeded its timeout; no pass is claimed.'
    except OSError as error:
        output, code, status = type(error).__name__, None, 'blocked'
    output = redact(output)
    tests = re.search(r'Ran (\d+) tests?', output)
    skips = re.search(r'^(?:OK|FAILED) \([^\r\n)]*\bskipped=(\d+)[^\r\n)]*\)\s*$',
                      output, re.MULTILINE)
    if status == 'pass' and skips and int(skips[1]) > 0:
        status = 'pass_with_skips'
    return {'command': [redact(str(item)) for item in args], 'started_at_utc': started,
            'finished_at_utc': utcnow(), 'elapsed_seconds': round(time.monotonic() - clock, 3),
            'exit_code': code, 'status': status,
            'tests_run': int(tests[1]) if tests else None,
            'tests_skipped': int(skips[1]) if skips else None,
            'output': output[-18000:], 'output_truncated': len(output) > 18000}


def revision():
    def git(*args):
        return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    return {'base_commit': git('rev-parse', 'HEAD'),
            'working_tree_modified': bool(git('status', '--porcelain')),
            'file_sha256': {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                            for name in ('tools/s06_evidence.py', 'tests/test_s06_evidence.py',
                                         'fixtures/scenario-cases.yml')}}


def write_record(path, record):
    path = Path(path)
    if path.suffix not in ('.yml', '.yaml'):
        raise ValueError('Evidence output must be YAML')
    if path.exists():
        raise ValueError('Refusing to overwrite an existing capture; choose a fresh output path')
    data = yaml.safe_dump(record, sort_keys=False, allow_unicode=True)
    if len(data.encode('utf-8')) > 512000:
        raise ValueError('Split the capture: the supplied validator limits each YAML to 512 kB')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        stream.write(data)


def plan(matrix):
    fixtures = {item['id']: item for item in matrix['fixtures']}
    stories = {'S06-C' + number: story for story, numbers in STORIES.items() for number in numbers}
    if {item['id'] for item in matrix['public_cases']} != set(stories):
        raise ValueError('The fixture matrix case set changed; review the PR 18 mapping')
    result = []
    for case in matrix['public_cases']:
        chosen = [fixtures[item] for item in case['fixture_ids']]
        telemetry = all(item['kind'] in {'valid_telemetry', 'invalid_telemetry', 'recovery'} for item in chosen)
        args = ['python', '-m', 's06_simulator.runner', '--case', case['id'], '--run-id', '<fresh-run-id>']
        if case['id'] == 'S06-C23':
            args += ['--fresh', '--deliveries', '2']
        elif case['id'] != 'S06-C20':
            args += ['--fresh']
        result.append({'case_id': case['id'], 'story_id': stories[case['id']],
            'requirement_ids': case['requirement_ids'], 'fixture_ids': case['fixture_ids'],
            'expected': case['then'], 'acceptance_status': 'unverified',
            'telemetry_command': args if telemetry else None,
            'verification': ('Use the authorized control/tick interfaces and actual reports.' if not telemetry
                             else 'Runner observation is transport evidence only; also verify raw, SQL and browser.'),
            'observed_result': None, 'evidence_refs': []})
    return {'record_type': 'PR 18 acceptance inventory, not execution evidence', 'cases': result,
            'clean_acceptance_runs': [], 'final_acceptance': 'blocked'}


def regressions():
    results = []
    for pattern in PATTERNS:
        print('Checking ' + pattern, file=sys.stderr, flush=True)
        result = execute([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-p', pattern, '-v'])
        results.append(result)
        print(f"{pattern}: {result['status']} (tests={result['tests_run']}, skipped={result['tests_skipped']})",
              file=sys.stderr, flush=True)
    return {'record_type': 'PR 18 native-owner regression capture; not a clean scenario acceptance run',
            'capture_id': str(uuid4()), 'source': revision(),
            'broker': {'host': os.getenv('S06_MQTT_HOST', 'test.mosquitto.org'),
                       'port': int(os.getenv('S06_MQTT_PORT', '1883'))},
            'sql_checks_enabled': {key: bool(os.getenv(key)) for key in SQL_FLAGS},
            'mqtt_checks_enabled': {key: os.getenv(key) == '1' for key in MQTT_FLAGS},
            'commands': results, 'final_acceptance': 'unverified'}


def capture(case_id, run_id, timeout):
    """Delegate fixture semantics, IDs, known-state checks and observation to PR 12."""
    from s06_simulator import inject, runner
    from s06_simulator.transport import check_run_id
    check_run_id(run_id)
    # PR 12 refuses command/stopwatch fixtures; do not bypass it by publishing directly.
    runner.plan_run(inject.load_matrix(), run_id, case_id=case_id)
    with tempfile.TemporaryDirectory() as temp:
        output = Path(temp) / 'native.jsonl'
        args = [sys.executable, '-m', 's06_simulator.runner', '--case', case_id,
                '--run-id', run_id, '--timeout', str(timeout), '--output', str(output)]
        if case_id == 'S06-C23':
            args += ['--fresh', '--deliveries', '2']
        elif case_id != 'S06-C20':
            args += ['--fresh']
        result = execute(args, timeout=timeout * 4 + 60)
        records = [json.loads(line) for line in output.read_text(encoding='utf-8').splitlines()] if output.exists() else []
    # The native output uses a temporary capture path: retain observations, not a dead reference.
    result['command'][result['command'].index('--output') + 1] = '<temporary native capture>'
    return {'record_type': 'PR 18 delegated PR 12 transport capture', 'source': revision(),
            'case_id': case_id, 'run_id': run_id, 'namespace': '128-354/s06/' + run_id,
            'broker': {'host': os.getenv('S06_MQTT_HOST', 'test.mosquitto.org'),
                       'port': int(os.getenv('S06_MQTT_PORT', '1883'))},
            'native_result': result, 'mqtt_observations': records, 'acceptance_status': 'unverified'}


def broker_probe(timeout):
    """Handshake/subscription diagnostic only; does not publish a scenario fixture."""
    from s06_simulator import transport
    import threading
    ready = threading.Event()
    run_id = 'pr18-probe-' + uuid4().hex
    host, port = transport.broker()
    topics = transport.observer_topics(run_id)
    result = {'record_type': 'PR 18 broker subscription probe, not scenario evidence',
              'run_id': run_id, 'host': host, 'port': port, 'started_at_utc': utcnow(),
              'fixture_published': False, 'status': 'blocked', 'error_type': None,
              'granted_qos': None, 'subscription_diagnostic': 'No SUBACK received before the deadline.'}

    def subscribed(client, userdata, mid, reason_codes, properties):
        # Paho v2 supplies ReasonCode objects; older representations use integers.
        # Never include broker-supplied strings/properties in the diagnostic.
        codes = reason_codes if isinstance(reason_codes, (list, tuple)) else []
        values = [getattr(code, 'value', code) for code in codes]
        result['granted_qos'] = [value if type(value) is int else None for value in values]
        if len(values) != len(topics):
            result['subscription_diagnostic'] = (
                f'Expected {len(topics)} QoS 1 subscription grants; received {len(values)}.')
        elif any(type(value) is not int or value != 1 for value in values):
            result['subscription_diagnostic'] = 'SUBACK did not grant QoS 1 for every requested subscription.'
        else:
            result['subscription_diagnostic'] = None
        ready.set()

    connection = None
    try:
        connection = transport.connect(run_id, 'pr18-probe', timeout=timeout,
            on_connect=lambda client: client.subscribe([(topic, 1) for topic in topics]),
            on_subscribe=subscribed)
        if ready.wait(timeout) and result['subscription_diagnostic'] is None:
            result['status'] = 'pass'
    except (OSError, ValueError) as error:
        result['error_type'] = type(error).__name__
    finally:
        if connection is not None:
            connection.stop()
        result['finished_at_utc'] = utcnow()
    return result


def timing_difference(baseline, prototype):
    for value in (baseline, prototype):
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
            raise ValueError('Stopwatch readings must be finite, nonnegative seconds or null')
    return None if baseline is None or prototype is None else prototype - baseline


def audit(root=ROOT):
    sys.path.insert(0, str(ROOT / 'tools'))
    from jsonschema import Draft202012Validator
    from tools.validate import load, references, validate
    from tools.project import includable
    root = Path(root).resolve()
    blockers = []
    for stem in ('group-answer', 'cost-benefit', 'debugging'):
        path = root / 'evidence' / (stem + '.yml')
        if not path.exists():
            blockers.append(f'Missing authored evidence/{stem}.yml')
            continue
        data = load(path)
        schema = load(root / 'template' / (stem + '.schema.yml'))
        for error in Draft202012Validator(schema).iter_errors(data):
            field = '.'.join(map(str, error.absolute_path)) or '<root>'
            blockers.append(f'{path.relative_to(root)}:{field}: {error.message}')
        try:
            references(root, data)
        except ValueError as error:
            blockers.append(str(error))
        def inspect(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in ('evidence_refs', 'startup_refs'):
                        for name in item:
                            if not includable(name):
                                blockers.append(f'Existing ZIP policy excludes referenced file: {name}')
                    else:
                        inspect(item)
            elif isinstance(value, list):
                for item in value:
                    inspect(item)
        inspect(data)
    group = load(root / 'group.yml')
    if group['group_id'] == 'group-demo' or any(member['github_username'] == 'example-student' for member in group['members']):
        blockers.append('group.yml still contains the starter roster; confirmed inputs were deferred')
    for stem in ('ai-use', 'individual-reflections'):
        if not (root / 'evidence' / stem).is_dir():
            blockers.append(f'Individual {stem} records require each member; not authored on their behalf')
    inventory = root / 'evidence/pr18/acceptance.yml'
    if not inventory.exists() or load(inventory).get('final_acceptance') != 'pass':
        blockers.append('Two complete external-broker acceptance runs and C30 remain unverified')
    try:
        validate(root)
    except (ValueError, OSError) as error:
        blockers.append('Supplied submission validator: ' + str(error))
    return {'record_type': 'PR 18 release-readiness audit', 'checked_at_utc': utcnow(),
            'status': 'blocked' if blockers else 'pass', 'blockers': sorted(set(blockers))}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('plan', 'regressions', 'capture', 'probe', 'audit'))
    parser.add_argument('--output', type=Path)
    parser.add_argument('--case', dest='case_id')
    parser.add_argument('--run-id')
    parser.add_argument('--timeout', type=int, default=15, choices=range(1, 61))
    args = parser.parse_args(argv)
    try:
        if args.output and (args.output.exists() or args.output.suffix not in ('.yml', '.yaml')):
            raise ValueError('Choose a fresh YAML output path before running a capture')
        if args.mode == 'plan':
            record = plan(json.loads((ROOT / 'fixtures/scenario-cases.yml').read_text(encoding='utf-8')))
        elif args.mode == 'regressions':
            record = regressions()
        elif args.mode == 'capture':
            if not args.case_id or not args.run_id:
                raise ValueError('capture requires --case and --run-id')
            record = capture(args.case_id, args.run_id, args.timeout)
        elif args.mode == 'probe':
            record = broker_probe(args.timeout)
        else:
            record = audit()
        if args.output:
            write_record(args.output, record)
        else:
            print(yaml.safe_dump(record, sort_keys=False, allow_unicode=True))
        if args.mode == 'audit':
            return 0 if record['status'] == 'pass' else 2
        if args.mode == 'probe':
            return 0 if record['status'] == 'pass' else 1
        if args.mode == 'regressions':
            return int(any(item['exit_code'] != 0 for item in record['commands']))
        if args.mode == 'capture':
            return int(record['native_result']['exit_code'] != 0)
        return 0
    except (OSError, ValueError) as error:
        print(redact(str(error)), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
