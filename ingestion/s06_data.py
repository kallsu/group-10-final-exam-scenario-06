"""PR 03 data contracts; runtime validation and persistence adapters follow later.

All lookups include run_id. A fixture event ID may recur in another run.
Source readings never contain command outcomes or simulated effects.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, NotRequired, Protocol, TypedDict

JSONValue = None | bool | int | float | str | list['JSONValue'] | dict[str, 'JSONValue']
JSONObject = dict[str, JSONValue]
SensorField = Literal['room_temperature', 'room_humidity', 'motion_status',
                      'electricity_consumption']


class TelemetryPayload(TypedDict):
    """PR 02 normalized shape; fixture extras remain in the raw payload."""

    event_id: str
    run_id: str
    device_id: str
    timestamp: str
    sensor_field: SensorField
    value: int | float | bool
    unit: str
    supplier: NotRequired[str]
    source_id: NotRequired[str]
    source_payload: NotRequired[JSONObject]
    status: NotRequired[str]


@dataclass(frozen=True, slots=True)
class RawEvent:
    run_id: str
    event_id: str
    device_id: str
    observed_at: datetime
    received_at: datetime
    payload: JSONObject


@dataclass(frozen=True, slots=True)
class ProcessedReading:
    run_id: str
    event_id: str
    device_id: str
    observed_at: datetime
    processed_at: datetime
    sensor_field: SensorField
    numeric_value: Decimal | None
    boolean_value: bool | None
    unit: str
    status: Literal['accepted']
    supplier: str | None = None
    source_id: str | None = None
    source_status: str | None = None

    @property
    def value(self) -> Decimal | bool:
        """Original typed value, including false and numeric zero."""
        if self.boolean_value is not None:
            return self.boolean_value
        if self.numeric_value is None:
            raise ValueError('Reading has no value')
        return self.numeric_value


class RawEventStore(Protocol):
    def insert(self, event: RawEvent) -> bool:
        """Commit raw acceptance; false means the run/event already exists.

        Never overwrite a duplicate. The commit must survive a later processed
        write failure. Runtime validation must finish before this call (PR 05).
        """
        ...

    def get(self, run_id: str, event_id: str) -> RawEvent | None:
        """Return this run's accepted payload/time, or None when absent."""
        ...


class ProcessedReadingStore(Protocol):
    def insert(self, reading: ProcessedReading) -> bool:
        """Commit separately from raw; false on an existing run/event key."""
        ...

    def get(self, run_id: str, event_id: str) -> ProcessedReading | None:
        ...

    def list_readings(self, run_id: str, *, device_id: str | None = None,
                      sensor_field: SensorField | None = None,
                      limit: int = 100) -> list[ProcessedReading]:
        """Newest observed_at first, event_id ascending for ties; limit 1–100.

        SITE-01/SITE-02 device IDs are the PR 02 site filter. Read failures
        propagate to the later API boundary; they must not become empty lists.
        """
        ...
