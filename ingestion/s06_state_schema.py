"""Apply additive PR 08 command/state migration; no startup wiring changes."""
import os
from pathlib import Path

import psycopg

MIGRATION = Path(__file__).resolve().parents[1] / 'database/s06_008_state.sql'


def ensure_schema(connection):
    with connection.transaction():
        connection.execute('SELECT pg_advisory_xact_lock(354, 6008)')
        connection.execute(MIGRATION.read_text(encoding='utf-8'))


if __name__ == '__main__':
    with psycopg.connect(os.environ['DATABASE_URL']) as connection:
        ensure_schema(connection)
