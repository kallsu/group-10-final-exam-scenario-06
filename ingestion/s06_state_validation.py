"""Validate separate PR 07 reports; never turn effects into telemetry."""
from datetime import datetime, timezone
import hashlib
import json
import re

from ingestion.s06_state_data import StateReport
from ingestion.s06_validation import InvalidEvent, _constant, _json_values, _object
from s06_simulator.device import COMMANDS
from s06_simulator.registry import ACTUATORS, DEVICES
from s06_simulator.transport import check_run_id, topic


def decode(payload: bytes) -> dict:
    try:
        value = json.loads(payload.decode('utf-8'), object_pairs_hook=_object,
                           parse_constant=_constant)
        if not isinstance(value, dict):
            raise InvalidEvent('object_required')
        _json_values(value)
        return value
    except InvalidEvent:
        raise
    except (ValueError, UnicodeError, RecursionError):
        raise InvalidEvent('invalid_json_or_utf8') from None


def identifier(value):
    if type(value) is not str or not value.strip() or not value.isprintable() or len(value) > 200:
        raise InvalidEvent('invalid_command_id')


def identity(payload):
    try:
        check_run_id(payload.get('run_id'))
    except ValueError:
        raise InvalidEvent('invalid_run_id') from None
    if type(payload.get('device_id')) is not str or payload['device_id'] not in DEVICES:
        raise InvalidEvent('unknown_device')


def validate_command(payload: dict):
    identity(payload)
    identifier(payload.get('event_id'))
    if type(payload.get('command')) is not str or payload['command'] not in COMMANDS:
        raise InvalidEvent('unknown_command')


def validate_report(wire: bytes, topic_name: str, run_id: str) -> StateReport:
    payload = decode(wire)
    identity(payload)
    identifier(payload.get('command_event_id'))
    if payload['run_id'] != run_id or topic_name != topic(run_id, 'state', payload['device_id']):
        raise InvalidEvent('run_or_topic_mismatch')
    expected_id = payload['command_event_id'] + '-state-' + payload['device_id']
    if payload.get('event_id') != expected_id:
        raise InvalidEvent('report_id_mismatch')
    if not all(key in payload for key in ('command', 'status', 'reason', 'actuator',
                                          'reported_state', 'effect', 'actuators', 'reported_at')):
        raise InvalidEvent('missing_report_fields')
    states = payload['actuators']
    if not isinstance(states, dict) or set(states) != set(ACTUATORS) or any(
            type(value) is not str or value not in ('on', 'off') for value in states.values()):
        raise InvalidEvent('invalid_actuator_snapshot')
    if payload['status'] == 'applied':
        name = payload['command']
        if type(name) is not str or name not in COMMANDS:
            raise InvalidEvent('unknown_command')
        actuator, state, effect = COMMANDS[name]
        # Compare canonical JSON too: Boolean true must not equal numeric 1.
        if (payload['actuator'] != actuator or payload['reported_state'] != state
                or payload['reason'] is not None or states[actuator] != state
                or json.dumps(payload['effect'], sort_keys=True) != json.dumps(effect, sort_keys=True)):
            raise InvalidEvent('inconsistent_applied_report')
    elif payload['status'] == 'rejected':
        if (payload['command'] is not None and type(payload['command']) is not str
                or payload['reason'] not in ('unknown_command', 'run_mismatch', 'device_mismatch', 'qos_1_required')
                or any(payload[key] is not None for key in ('actuator', 'reported_state', 'effect'))):
            raise InvalidEvent('invalid_rejected_report')
    else:
        raise InvalidEvent('invalid_report_status')
    timestamp = payload['reported_at']
    if type(timestamp) is not str or not re.fullmatch(
            r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z', timestamp):
        raise InvalidEvent('invalid_report_time')
    try:
        moment = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
    except ValueError:
        raise InvalidEvent('invalid_report_time') from None
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                            separators=(',', ':')).encode('utf-8')).hexdigest()
    return StateReport(run_id, payload['device_id'], expected_id, fingerprint,
                       payload['command_event_id'], payload['command'], payload['status'],
                       moment, datetime.now(timezone.utc), payload)
