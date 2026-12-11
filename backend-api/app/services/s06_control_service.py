"""Authorize S06 commands, persist intent, dispatch and aggregate actual reports."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from s06_simulator.device import COMMANDS
from s06_simulator.registry import DEVICES, GROUPS, group_members
from s06_simulator.transport import check_run_id


class S06ControlError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def parse_group_actor_allowlist(value):
    """Parse `GROUP-01=<actor UUID>,<actor UUID>;GROUP-02=<actor UUID>` config."""
    result = {}
    if not value:
        return result
    for entry in value.split(";"):
        if not entry or entry.count("=") != 1:
            raise ValueError("Invalid S06 control group allowlist")
        group_id, actor_list = entry.split("=", 1)
        if group_id not in GROUPS or group_id in result or not actor_list:
            raise ValueError("Invalid S06 control group allowlist")
        actors = set()
        for raw_actor in actor_list.split(","):
            try:
                actor_id = UUID(raw_actor)
            except (ValueError, TypeError, AttributeError):
                raise ValueError("Invalid S06 control actor ID") from None
            if str(actor_id) != raw_actor:
                raise ValueError("Invalid S06 control actor ID")
            actors.add(actor_id)
        if not actors:
            raise ValueError("Invalid S06 control group allowlist")
        result[group_id] = frozenset(actors)
    return result


class S06ControlService:
    """The only public application path that publishes S06 device commands."""

    def __init__(self, identity, writer, reader, publisher, run_id=None,
                 group_actor_allowlist=None, command_id_factory=uuid4,
                 utcnow=lambda: datetime.now(timezone.utc)):
        self.identity, self.writer, self.reader, self.publisher = identity, writer, reader, publisher
        self.run_id = check_run_id(run_id) if run_id else None
        self.group_actor_allowlist = group_actor_allowlist or {}
        self.command_id_factory, self.utcnow = command_id_factory, utcnow

    def _actor_for_group(self, authorization_headers, group_id):
        try:
            actor = self.identity.resolve_actor(authorization_headers)
        except Exception:
            raise S06ControlError(503, "service_unavailable", "Control authorization is unavailable.") from None
        if actor is None:
            raise S06ControlError(401, "unauthenticated", "A valid demo identity is required.")
        if actor.actor_id not in self.group_actor_allowlist.get(group_id, frozenset()):
            raise S06ControlError(403, "not_authorized", "Control is not authorized for this group.")
        return actor

    def _actor_for_device(self, authorization_headers, group_ids):
        """Resolve identity once and allow a device covered by any authorized group."""
        try:
            actor = self.identity.resolve_actor(authorization_headers)
        except Exception:
            raise S06ControlError(503, "service_unavailable", "Control authorization is unavailable.") from None
        if actor is None:
            raise S06ControlError(401, "unauthenticated", "A valid demo identity is required.")
        if not any(actor.actor_id in self.group_actor_allowlist.get(group_id, frozenset())
                   for group_id in group_ids):
            raise S06ControlError(403, "not_authorized", "Control is not authorized for this device.")
        return actor, next(group_id for group_id in group_ids
                           if actor.actor_id in self.group_actor_allowlist.get(group_id, frozenset()))

    @staticmethod
    def _command_name(payload):
        if type(payload) is not dict or set(payload) != {"command"}:
            raise S06ControlError(400, "invalid_request", "Expected exactly a command field.")
        command = payload["command"]
        if type(command) is not str or command not in COMMANDS:
            raise S06ControlError(400, "invalid_request", "Unsupported S06 command.")
        return command

    def _configured_run(self):
        if self.run_id is None:
            raise S06ControlError(503, "controller_unavailable", "S06 control is not configured for a run.")
        return self.run_id

    def _dispatch(self, actor, target_type, target_id, group_id, device_ids, command):
        run_id = self._configured_run()
        command_event_id = str(self.command_id_factory())
        now = self.utcnow()
        metadata = {
            "source": "manual",
            "target_type": target_type,
            "target_id": target_id,
            "group_id": group_id,
            "actor_id": str(actor.actor_id),
        }
        payloads = [dict(event_id=command_event_id, run_id=run_id,
                         device_id=device_id, command=command) for device_id in device_ids]

        # Persist the full target set before the first network side effect. A write
        # failure therefore cannot leave a partially published group command.
        for payload in payloads:
            try:
                inserted = self.writer.record_command(payload, metadata=metadata, recorded_at=now)
            except Exception:
                raise S06ControlError(503, "service_unavailable", "Command history is unavailable.") from None
            if not inserted:
                raise S06ControlError(409, "command_id_conflict", "The command could not be recorded safely.")

        devices = []
        for payload in payloads:
            try:
                acknowledged = self.publisher.publish(payload) is not False
            except Exception:
                acknowledged = False
            devices.append({"device_id": payload["device_id"],
                            "dispatch_status": "acknowledged" if acknowledged else "unconfirmed"})
        return {"run_id": run_id, "target": {"type": target_type, "id": target_id},
                "command_event_id": command_event_id, "command": command, "devices": devices}

    def command_group(self, authorization_headers, group_id, payload):
        try:
            device_ids = group_members(group_id)
        except ValueError:
            raise S06ControlError(400, "invalid_request", "Unknown device group.") from None
        actor = self._actor_for_group(authorization_headers, group_id)
        command = self._command_name(payload)
        return self._dispatch(actor, "group", group_id, group_id, device_ids, command)

    def command_device(self, authorization_headers, device_id, payload):
        if type(device_id) is not str or device_id not in DEVICES:
            raise S06ControlError(400, "invalid_request", "Unknown device.")
        groups = [group_id for group_id, members in GROUPS.items() if device_id in members]
        if not groups:
            raise S06ControlError(400, "invalid_request", "Device is not assigned to a controllable group.")
        actor, group_id = self._actor_for_device(authorization_headers, groups)
        command = self._command_name(payload)
        return self._dispatch(actor, "device", device_id, group_id, (device_id,), command)

    @staticmethod
    def _command_id(value):
        if type(value) is not str or not value.strip() or not value.isprintable() or len(value) > 200:
            raise S06ControlError(400, "invalid_request", "Invalid command ID.")
        return value

    def _device_result(self, device_id, command_event_id):
        rows = self.reader.command_history(self._configured_run(), device_id=device_id,
                                           command_event_id=command_event_id, limit=1)
        if not rows:
            return {"device_id": device_id, "command_recorded": False,
                    "report_count": 0, "report_status": "not_recorded", "report": None}
        row = rows[0]
        report = row.get("latest_report")
        if type(report) is not dict:
            report = None
        public_report = None
        if report is not None:
            public_report = {key: report.get(key) for key in (
                "event_id", "command_event_id", "command", "status", "reason",
                "reported_state", "effect", "actuators", "reported_at")}
        return {"device_id": device_id, "command_recorded": True,
                "command": row.get("command"), "report_count": row.get("report_count", 0),
                "report_status": row.get("report_status", "awaiting_report"),
                "report": public_report}

    def group_result(self, authorization_headers, group_id, command_event_id):
        try:
            device_ids = group_members(group_id)
        except ValueError:
            raise S06ControlError(400, "invalid_request", "Unknown device group.") from None
        actor = self._actor_for_group(authorization_headers, group_id)
        command_event_id = self._command_id(command_event_id)
        try:
            devices = [self._device_result(device_id, command_event_id) for device_id in device_ids]
        except S06ControlError:
            raise
        except Exception:
            raise S06ControlError(503, "service_unavailable", "Command reports are unavailable.") from None
        if not any(device["command_recorded"] for device in devices):
            raise S06ControlError(404, "not_found", "Command is not available for this group.")
        return {"run_id": self._configured_run(), "group_id": group_id,
                "command_event_id": command_event_id,
                "complete": all(device["report"] is not None for device in devices),
                "devices": devices}

    def device_result(self, authorization_headers, device_id, command_event_id):
        if type(device_id) is not str or device_id not in DEVICES:
            raise S06ControlError(400, "invalid_request", "Unknown device.")
        groups = [group_id for group_id, members in GROUPS.items() if device_id in members]
        if not groups:
            raise S06ControlError(400, "invalid_request", "Device is not assigned to a controllable group.")
        actor, _group_id = self._actor_for_device(authorization_headers, groups)
        command_event_id = self._command_id(command_event_id)
        try:
            result = self._device_result(device_id, command_event_id)
        except Exception:
            raise S06ControlError(503, "service_unavailable", "Command reports are unavailable.") from None
        if not result["command_recorded"]:
            raise S06ControlError(404, "not_found", "Command is not available for this device.")
        return {"run_id": self._configured_run(), **result}
