"""Validate -> commit raw -> process into SQL; no automatic replay."""

import logging
import sqlite3
from typing import Literal

import psycopg

from ingestion.s06_sql_store import StoredEventConflict
from ingestion.s06_validation import InvalidEvent, validate_message

LOGGER = logging.getLogger('s06.ingestion')
Outcome = Literal['rejected', 'duplicate', 'raw_failed', 'sql_failed', 'stored']


class IngestionPipeline:
    def __init__(self, run_id, raw_store, sql_sink):
        self.run_id, self.raw_store, self.sql_sink = run_id, raw_store, sql_sink

    def handle(self, payload: bytes, topic: str) -> Outcome:
        try:
            event = validate_message(payload, topic, self.run_id)
        except InvalidEvent as exc:
            LOGGER.warning('rejected run=%s reason=%s', self.run_id, exc)
            return 'rejected'
        try:
            inserted = self.raw_store.insert_wire(event.raw, event.wire_json)
        except (sqlite3.Error, OSError):
            LOGGER.error('raw_failed run=%s', self.run_id)
            return 'raw_failed'
        if not inserted:
            LOGGER.info('duplicate run=%s event=%s', self.run_id, event.raw.event_id)
            return 'duplicate'
        try:
            inserted = self.sql_sink.write(event)
        except (psycopg.Error, StoredEventConflict):
            # Do not log credentials, exception text or supplied source payloads.
            LOGGER.error('sql_failed raw_retained run=%s event=%s',
                         self.run_id, event.raw.event_id)
            return 'sql_failed'
        if not inserted:
            LOGGER.info('duplicate_sql run=%s event=%s', self.run_id, event.raw.event_id)
            return 'duplicate'
        LOGGER.info('stored run=%s event=%s', self.run_id, event.raw.event_id)
        return 'stored'
