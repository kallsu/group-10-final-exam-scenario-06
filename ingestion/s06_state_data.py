"""PR 07-compatible report types and PR 08 persistence/read boundaries."""
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from ingestion.s06_data import JSONObject


@dataclass(frozen=True, slots=True)
class StateReport:
    run_id: str
    device_id: str
    event_id: str
    payload_hash: str
    command_event_id: str
    command: str | None
    status: str
    reported_at: datetime
    received_at: datetime
    payload: JSONObject


class CommandHistoryWriter(Protocol):
    def record_command(self, payload: JSONObject, *, metadata: JSONObject | None = None,
                       recorded_at: datetime | None = None) -> bool:
        """Persist a controller-owned record. Does not authorize or dispatch."""
        ...


class StateReportWriter(Protocol):
    def insert_report(self, report: StateReport) -> bool:
        """Commit actual received report; false for an identical redelivery."""
        ...


class ControlReadStore(Protocol):
    def command_history(self, run_id: str, *, device_id: str | None = None,
                        command_event_id: str | None = None, limit: int = 100) -> list[dict]: ...
    def reports(self, run_id: str, *, device_id: str | None = None,
                command_event_id: str | None = None, limit: int = 100) -> list[dict]: ...
    def device_state(self, run_id: str, device_id: str) -> dict: ...
