"""Strict S06 telemetry validation before any raw or processed write."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
import re
from typing import cast

from ingestion.s06_data import JSONObject, ProcessedReading, RawEvent, SensorField
from s06_simulator.registry import SENSOR_UNITS, device
from s06_simulator.transport import check_run_id, topic


class InvalidEvent(ValueError):
    """A safe, fixed rejection reason; never includes supplied payload text."""


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidEvent('duplicate_json_key')
        result[key] = value
    return result


def _constant(_text):
    raise InvalidEvent('non_finite_number')


def _json_values(value):
    # PostgreSQL JSONB cannot store NUL or unpaired Unicode surrogates.
    if isinstance(value, str):
        if '\0' in value or any(0xD800 <= ord(c) <= 0xDFFF for c in value):
            raise InvalidEvent('unsupported_unicode')
    elif isinstance(value, dict):
        for key, item in value.items():
            _json_values(key)
            _json_values(item)
    elif isinstance(value, list):
        for item in value:
            _json_values(item)
    elif isinstance(value, float) and not math.isfinite(value):
        raise InvalidEvent('non_finite_number')


@dataclass(frozen=True, slots=True)
class ValidatedEvent:
    raw: RawEvent
    wire_json: str
    numeric_value: Decimal | None

    def reading(self) -> ProcessedReading:
        payload = self.raw.payload
        return ProcessedReading(
            self.raw.run_id, self.raw.event_id, self.raw.device_id,
            self.raw.observed_at, datetime.now(timezone.utc),
            cast(SensorField, payload['sensor_field']), self.numeric_value,
            cast(bool, payload['value']) if payload['sensor_field'] == 'motion_status' else None,
            cast(str, payload['unit']), 'accepted',
            cast(str | None, payload.get('supplier')),
            cast(str | None, payload.get('source_id')),
            cast(str | None, payload.get('status')),
        )


def validate_message(payload: bytes, topic_name: str, run_id: str) -> ValidatedEvent:
    """Keep the original wire JSON and source values; accept only telemetry.

    No schema, journal, trace table or SQL store is touched by this function.
    """
    try:
        text = payload.decode('utf-8', errors='strict')
        value = json.loads(text, object_pairs_hook=_object, parse_constant=_constant)
        if not isinstance(value, dict):
            raise InvalidEvent('object_required')
        _json_values(value)
        for key in ('event_id', 'run_id', 'device_id', 'timestamp', 'sensor_field', 'unit'):
            if type(value.get(key)) is not str or not value[key].strip():
                raise InvalidEvent('missing_or_invalid_' + key)
        if not value['event_id'].isprintable():
            raise InvalidEvent('invalid_event_id')
        check_run_id(value['run_id'])
        if value['run_id'] != run_id:
            raise InvalidEvent('run_mismatch')
        registered = device(value['device_id'])
        if topic_name != topic(run_id, 'telemetry', registered.device_id):
            raise InvalidEvent('topic_mismatch')
        field = value['sensor_field']
        if field not in registered.sensor_fields:
            raise InvalidEvent('unknown_sensor_field')
        if value['unit'] != SENSOR_UNITS[field]:
            raise InvalidEvent('unit_mismatch')
        # PR 02 specifies UTC ISO timestamps. Limit fractions to SQL's six digits
        # so Python and PostgreSQL retain exactly the same observation instant.
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z', value['timestamp']):
            raise InvalidEvent('invalid_timestamp')
        moment = datetime.fromisoformat(value['timestamp'].replace('Z', '+00:00'))
        if field == 'motion_status':
            if type(value.get('value')) is not bool:
                raise InvalidEvent('boolean_value_required')
            numeric = None
        else:
            if type(value.get('value')) not in (int, float):
                raise InvalidEvent('numeric_value_required')
            # Decode the numeric token separately to avoid binary float rounding
            # when writing NUMERIC. Raw JSON is retained verbatim in both stores.
            exact = json.loads(text, parse_float=Decimal)
            numeric = Decimal(exact['value'])
            if not numeric.is_finite():
                raise InvalidEvent('non_finite_number')
        for key in ('supplier', 'source_id', 'status'):
            if key in value and (type(value[key]) is not str or not value[key].strip()):
                raise InvalidEvent('invalid_' + key)
        if 'source_payload' in value and not isinstance(value['source_payload'], dict):
            raise InvalidEvent('invalid_source_payload')
        raw = RawEvent(run_id, value['event_id'], value['device_id'], moment,
                       datetime.now(timezone.utc), cast(JSONObject, value))
        return ValidatedEvent(raw, text, numeric)
    except InvalidEvent:
        raise
    except UnicodeDecodeError:
        raise InvalidEvent('invalid_utf8') from None
    except json.JSONDecodeError:
        raise InvalidEvent('invalid_json') from None
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise InvalidEvent('invalid_telemetry') from None
