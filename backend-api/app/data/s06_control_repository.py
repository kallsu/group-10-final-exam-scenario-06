"""Use PR 08's append-only command writer and read-only report adapter."""
import os

from ingestion.s06_read_store import ControlReadAdapter
from ingestion.s06_state_store import StateRepository


class S06ControlRepository:
    def __init__(self, database_url=None):
        self.database_url = database_url or os.getenv("DATABASE_URL")
        self.writer = StateRepository(self.database_url) if self.database_url else None
        self.reader = ControlReadAdapter(self.database_url) if self.database_url else None

    def record_command(self, payload, *, metadata=None, recorded_at=None):
        if self.writer is None:
            raise RuntimeError("S06 command store is not configured")
        return self.writer.record_command(payload, metadata=metadata, recorded_at=recorded_at)

    def command_history(self, run_id, *, device_id=None, command_event_id=None, limit=100):
        if self.reader is None:
            raise RuntimeError("S06 command read is not configured")
        return self.reader.command_history(run_id, device_id=device_id,
                                           command_event_id=command_event_id, limit=limit)
