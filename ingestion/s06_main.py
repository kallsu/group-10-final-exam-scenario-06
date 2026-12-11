"""Run S06 telemetry ingestion independently of the Lesson 11 entry point."""

import argparse
import logging
import os
import signal
import sqlite3
from typing import Protocol

import paho.mqtt.client as mqtt

from ingestion.s06_pipeline import IngestionPipeline
from ingestion.s06_raw_store import SQLiteRawStore
from ingestion.s06_sql_store import PostgreSQLSink
from s06_simulator import transport

LOGGER = logging.getLogger('s06.ingestion')


class MessageHandler(Protocol):
    def handle(self, payload: bytes, topic: str) -> str: ...


class TelemetrySubscriber:
    def __init__(self, run_id: str, pipeline: MessageHandler, *, role: str = 'ingestion'):
        self.run_id = transport.check_run_id(run_id)
        self.pipeline = pipeline
        self.failed = False
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=transport.client_id(run_id, role),
                                  clean_session=False, manual_ack=True)
        self.client.reconnect_delay_set(transport.RETRY_MIN_DELAY, transport.RETRY_MAX_DELAY)
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_subscribe = self.on_subscribe
        self.client.on_message = self.on_message

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            LOGGER.warning('mqtt_connection_rejected run=%s', self.run_id)
            return
        result, _ = client.subscribe(f'{transport.namespace(self.run_id)}/telemetry/+', qos=1)
        if result != mqtt.MQTT_ERR_SUCCESS:
            self.failed = True
            client.disconnect()

    def on_disconnect(self, client, userdata, flags, reason_code, properties):
        LOGGER.info('mqtt_disconnected run=%s code=%s', self.run_id, reason_code.value)

    def on_subscribe(self, client, userdata, mid, reason_codes, properties):
        if not reason_codes or any(code.value != 1 for code in reason_codes):
            LOGGER.error('mqtt_subscription_failed run=%s', self.run_id)
            self.failed = True
            client.disconnect()
            return
        LOGGER.info('subscribed run=%s qos=1', self.run_id)

    def on_message(self, client, userdata, message):
        if message.qos != 1:
            LOGGER.warning('rejected run=%s reason=qos_1_required', self.run_id)
            return
        outcome = self.pipeline.handle(message.payload, message.topic)
        if outcome in ('raw_failed', 'storage_failed'):
            # Do not acknowledge undurable data. Exit; restarting with this
            # persistent client ID lets the broker redeliver the QoS 1 packet.
            self.failed = True
            client.disconnect()
            return
        if client.ack(message.mid, message.qos) != mqtt.MQTT_ERR_SUCCESS:
            LOGGER.error('mqtt_ack_failed run=%s', self.run_id)
            self.failed = True
            client.disconnect()

    def run(self) -> int:
        host, port = transport.broker()
        try:
            LOGGER.info('connecting run=%s', self.run_id)
            self.client.connect_async(host, port, keepalive=60)
            self.client.loop_forever(retry_first_connection=True)
        finally:
            self.client.disconnect()
        return 1 if self.failed else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-id', default=os.getenv('S06_RUN_ID'))
    parser.add_argument('--raw-db', default=os.getenv('S06_RAW_DB'),
                        help='durable SQLite path; keep outside the repository/evidence')
    args = parser.parse_args(argv)
    try:
        run_id = transport.check_run_id(args.run_id)
    except ValueError:
        parser.error('set S06_RUN_ID or --run-id')
    if not args.raw_db:
        parser.error('set S06_RAW_DB or --raw-db to a persistent file')
    database_url = os.getenv('DATABASE_URL')
    if not database_url:
        parser.error('set DATABASE_URL')
    logging.basicConfig(level=logging.INFO, format='%(message)s')
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        pipeline = IngestionPipeline(run_id, SQLiteRawStore(args.raw_db), PostgreSQLSink(database_url))
        return TelemetrySubscriber(run_id, pipeline).run()
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, sqlite3.Error):
        LOGGER.error('ingestion_start_failed run=%s', run_id)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
