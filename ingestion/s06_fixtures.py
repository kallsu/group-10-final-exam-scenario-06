"""Typed, explicitly temporary PR 04 fixtures; never seed production storage.

These describe original readings from S06-X01–X04 and X20. They are not
device reports and make no claim that an end-to-end acceptance case passed.
"""

import copy
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import cast

from ingestion.s06_data import JSONObject, ProcessedReading, RawEvent, SensorField

MATRIX = Path(__file__).resolve().parents[1] / 'fixtures' / 'scenario-cases.yml'
FIXTURE_IDS = ('S06-X01', 'S06-X02', 'S06-X03', 'S06-X04', 'S06-X20')


@dataclass(frozen=True, slots=True)
class StorageFixture:
    fixture_id: str
    raw: RawEvent
    reading: ProcessedReading


def typed_fixtures(run_id: str = 'synthetic-run-01') -> tuple[StorageFixture, ...]:
    """Return fresh copies on each call; only run_id differs from the matrix.

    Fixture receive/process times equal observation time for deterministic
    mock display. Real receipt/processing timestamps are assigned in PR 05.
    """
    matrix = json.loads(MATRIX.read_text(encoding='utf-8'))
    by_id = {item['id']: item for item in matrix['fixtures']}
    result = []
    for fixture_id in FIXTURE_IDS:
        payload = copy.deepcopy(by_id[fixture_id]['payload'])
        payload['run_id'] = run_id
        moment = datetime.fromisoformat(payload['timestamp'].replace('Z', '+00:00'))
        moment = moment.astimezone(timezone.utc)
        value = payload['value']
        raw = RawEvent(run_id, payload['event_id'], payload['device_id'], moment,
                       moment, cast(JSONObject, payload))
        reading = ProcessedReading(
            run_id, raw.event_id, raw.device_id, moment, moment,
            cast(SensorField, payload['sensor_field']),
            None if type(value) is bool else Decimal(str(value)),
            value if type(value) is bool else None,
            payload['unit'], 'accepted',
        )
        result.append(StorageFixture(fixture_id, raw, reading))
    return tuple(result)
