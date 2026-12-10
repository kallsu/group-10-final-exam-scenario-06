"""Apply PR 03's additive migration explicitly, without changing startup wiring.

Run from the repository root: python -m ingestion.s06_schema
Uses DATABASE_URL; no MQTT subscription or fixture seeding occurs.
"""

import os
from pathlib import Path

MIGRATION = Path(__file__).resolve().parents[1] / 'database' / 's06_003_storage.sql'


def ensure_schema(connection) -> None:
    """Apply atomically; serialize concurrent schema initialization."""
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(354, 6003)")
        connection.execute(MIGRATION.read_text(encoding='utf-8'))


def main() -> None:
    import psycopg

    with psycopg.connect(os.environ['DATABASE_URL']) as connection:
        ensure_schema(connection)


if __name__ == '__main__':
    main()
