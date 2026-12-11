"""QoS 1 publisher for server-authorized S06 commands."""
from s06_simulator import transport
from mqtt_connection import MqttConnection


class S06ControlMqtt:
    def __init__(self, run_id=None):
        self.run_id = transport.check_run_id(run_id) if run_id else None
        self.connection = None

    def start(self):
        if self.run_id is None or self.connection is not None:
            return
        # Use the existing async connection lifecycle. A broker outage must not
        # hold API startup for the blocking transport.connect handshake timeout.
        host, port = transport.broker()
        self.connection = MqttConnection(transport.client_id(self.run_id, "controller"),
                                         host=host, port=port)
        self.connection.client.reconnect_delay_set(transport.RETRY_MIN_DELAY,
                                                    transport.RETRY_MAX_DELAY)
        try:
            self.connection.start()
        except Exception:
            self.stop()
            raise

    def stop(self):
        connection, self.connection = self.connection, None
        if connection is not None:
            connection.stop()

    def publish(self, payload):
        connection = self.connection
        if self.run_id is None or connection is None or not connection.connected.is_set():
            return False
        topic_name = transport.topic(self.run_id, "command", payload["device_id"])
        transport.publish(connection, topic_name, payload)
        return True
