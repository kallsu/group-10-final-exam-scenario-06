"""Receive actual PR 07 state reports. Commands are recorded by the controller."""
import argparse
import logging
import os
import signal

import psycopg

from ingestion.s06_main import TelemetrySubscriber
from ingestion.s06_state_store import StateRepository
from ingestion.s06_state_validation import validate_report
from ingestion.s06_validation import InvalidEvent
from s06_simulator import transport

LOGGER = logging.getLogger('s06.state')


class StatePipeline:
    def __init__(self, run_id, repository):
        self.run_id, self.repository = run_id, repository

    def handle(self, payload, topic_name):
        try:
            report = validate_report(payload, topic_name, self.run_id)
        except InvalidEvent as exc:
            LOGGER.warning('rejected run=%s reason=%s', self.run_id, exc)
            return 'rejected'
        try:
            inserted = self.repository.insert_report(report)
        except psycopg.Error:
            LOGGER.error('state_sql_failed run=%s', self.run_id)
            return 'storage_failed'  # Do not acknowledge; exit to restore SQL.
        LOGGER.info('%s run=%s report=%s', 'stored' if inserted else 'duplicate',
                    self.run_id, report.event_id)
        return 'stored' if inserted else 'duplicate'


class StateSubscriber(TelemetrySubscriber):
    def __init__(self, run_id, pipeline):
        # Separate persistent session from PR 05 telemetry ingestion.
        super().__init__(run_id, pipeline, role='state-ingestion')

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            return
        result, _ = client.subscribe(f'{transport.namespace(self.run_id)}/state/+', qos=1)
        if result != 0:
            self.failed = True
            client.disconnect()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', default=os.getenv('S06_RUN_ID'))
    args = parser.parse_args(argv)
    try:
        run_id = transport.check_run_id(args.run_id)
    except ValueError:
        parser.error('set S06_RUN_ID or --run-id')
    url = os.getenv('DATABASE_URL')
    if not url:
        parser.error('set DATABASE_URL')
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        return StateSubscriber(run_id, StatePipeline(run_id, StateRepository(url))).run()
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError):
        LOGGER.error('state_ingestion_start_failed run=%s', run_id)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
