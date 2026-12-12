"""Authorize S06 commands, persist intent, dispatch and aggregate actual reports."""
from datetime import datetime, timezone
from copy import deepcopy
from threading import RLock
from uuid import UUID, uuid4

from s06_simulator.device import COMMANDS
from s06_simulator.registry import DEVICES, GROUPS, group_members
from s06_simulator.transport import check_run_id
from app.services.s06_automation import S06RuleEngine, arbitrate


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
        self._ticks = {}
        self._tick_lock = RLock()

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

    def _queue_manual(self, actor, group_id, device_ids, payload):
        if type(payload) is not dict or set(payload) != {"command", "tick_id"}:
            raise S06ControlError(409, "tick_required", "Submit manual commands to an open tick using command and tick_id.")
        if (type(payload["tick_id"]) is not str or not payload["tick_id"].strip()
                or not payload["tick_id"].isprintable() or len(payload["tick_id"]) > 120):
            raise S06ControlError(400, "invalid_request", "Invalid tick ID.")
        command = self._command_name({"command": payload["command"]})
        with self._tick_lock:
            tick = self._ticks.get((group_id, payload["tick_id"]))
            if tick is not None and tick["actor_id"] != actor.actor_id:
                raise S06ControlError(403, "not_authorized", "Only the tick owner may add candidates.")
            if tick is None or tick["closed"]:
                raise S06ControlError(409, "tick_closed", "The tick is not open.")
            schedule = S06RuleEngine.evaluate(
                {device_id: {} for device_id in device_ids}, utc_time=tick["timestamp"])
            for device_id in device_ids:
                candidates = tick["evaluations"].setdefault(device_id, [])
                candidates.extend(schedule[device_id])
                candidates.append(
                    (command, "manual", "manual_request"))
            return {"run_id": self._configured_run(), "tick_id": payload["tick_id"],
                    "status": "collecting", "devices": list(device_ids)}

    def run_automation_tick(self, authorization_headers, group_id, request):
        try:
            device_ids = group_members(group_id)
        except ValueError:
            raise S06ControlError(400, "invalid_request", "Unknown device group.") from None
        actor = self._actor_for_group(authorization_headers, group_id)
        required, optional = {"tick_id", "utc_time", "readings"}, {"vacancy_seconds", "manual_command"}
        if type(request) is not dict or not required <= set(request) or set(request) - required - optional:
            raise S06ControlError(400, "invalid_request", "Invalid automation tick request.")
        tick_id = request["tick_id"]
        if type(tick_id) is not str or not tick_id.strip() or not tick_id.isprintable() or len(tick_id) > 120:
            raise S06ControlError(400, "invalid_request", "Invalid tick ID.")
        try:
            timestamp = request["utc_time"]
            if type(timestamp) is str:
                timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            readings = request["readings"]
            if type(readings) is not dict or not readings or set(readings) - set(device_ids):
                raise ValueError("Invalid device readings")
            evaluations = S06RuleEngine.evaluate(
                readings, utc_time=timestamp, vacancy_seconds=request.get("vacancy_seconds"),
                manual_command=request.get("manual_command"))
        except (TypeError, ValueError):
            raise S06ControlError(400, "invalid_request", "Invalid automation tick inputs.") from None

        with self._tick_lock:
            self._configured_run()
            key = (group_id, tick_id)
            tick = self._ticks.get(key)
            if tick is None:
                tick = {"timestamp": timestamp, "evaluations": {}, "closed": False, "actor_id": actor.actor_id}
                self._ticks[key] = tick
            if tick["actor_id"] != actor.actor_id:
                raise S06ControlError(403, "not_authorized", "Only the tick owner may add candidates.")
            if tick["closed"] or tick["timestamp"] != timestamp:
                raise S06ControlError(409, "tick_closed", "Tick is closed or its timestamp differs.")
            for device_id, candidates in evaluations.items():
                tick["evaluations"].setdefault(device_id, []).extend(candidates)
            return {"run_id": self._configured_run(), "group_id": group_id,
                    "tick_id": tick_id, "status": "collecting"}

    def finalize_tick(self, authorization_headers, group_id, tick_id):
        actor = self._actor_for_group(authorization_headers, group_id)
        with self._tick_lock:
            tick = self._ticks.get((group_id, tick_id))
            if tick is None:
                raise S06ControlError(404, "not_found", "Tick not found.")
            if tick["actor_id"] != actor.actor_id:
                raise S06ControlError(403, "not_authorized", "Only the tick owner may finalize it.")
            if tick["closed"]:
                if "result" in tick:
                    return deepcopy(tick["result"])
                raise S06ControlError(409, "tick_closed", "Tick was closed; inspect history before starting a new tick.")
            # Close before storage/network calls. Retries must never dispatch twice,
            # including when a write or publish fails part way through.
            tick["closed"] = True
            result = self._resolve_tick(actor, group_id, tick_id, tick["evaluations"])
            tick["result"] = deepcopy(result)
            return result

    def _resolve_tick(self, actor, group_id, tick_id, evaluations):
        run_id = self._configured_run()
        device_ids = group_members(group_id)
        pending, public_devices = [], []
        candidate_event_ids = {}
        for device_id in device_ids:
            if device_id not in evaluations:
                continue
            candidates = sorted(set(evaluations[device_id]))
            winners = arbitrate(candidates)
            winner_by_actuator = {COMMANDS[command][0]: (command, source, reason)
                                  for command, source, reason in winners}
            candidate_rows = []
            for command, source, reason in candidates:
                candidate_key = (command, source, reason)
                if candidate_key not in candidate_event_ids:
                    candidate_event_ids[candidate_key] = str(self.command_id_factory())
                event_id = candidate_event_ids[candidate_key]
                winning_candidate = winner_by_actuator[COMMANDS[command][0]]
                is_selected = (command, source, reason) == winning_candidate
                decision = {"tick_id": tick_id, "candidate_commands": [row[0] for row in candidates],
                            "selected_command": winning_candidate[0],
                            "selection_reason": winning_candidate[2]}
                metadata = {"source": source, "target_type": "group", "target_id": group_id,
                            "group_id": group_id, "actor_id": str(actor.actor_id),
                            "automation": decision, "candidate_reason": reason,
                            "selected": is_selected}
                payload = {"event_id": event_id, "run_id": run_id,
                           "device_id": device_id, "command": command}
                pending.append((payload, metadata, is_selected, reason))
                candidate_rows.append({"command_event_id": event_id, "command": command,
                                       "source": source, "reason": reason, "selected": is_selected})
            public_devices.append({"device_id": device_id, "candidates": candidate_rows,
                                   "selected_commands": [{"command": command, "reason": reason}
                                                         for command, _source, reason in winners]})

        # Persist every candidate, including losers, before publishing any winner.
        now = self.utcnow()
        for payload, metadata, _selected, _reason in pending:
            try:
                inserted = self.writer.record_command(payload, metadata=metadata, recorded_at=now)
            except Exception:
                raise S06ControlError(503, "service_unavailable", "Command history is unavailable.") from None
            if not inserted:
                raise S06ControlError(409, "command_id_conflict", "The command could not be recorded safely.")

        for device in public_devices:
            for candidate in device["candidates"]:
                match = next(row for row in pending
                             if row[0]["event_id"] == candidate["command_event_id"]
                             and row[0]["device_id"] == device["device_id"])
                if not match[2]:
                    continue
                try:
                    acknowledged = self.publisher.publish(match[0]) is not False
                except Exception:
                    acknowledged = False
                candidate["dispatch_status"] = "acknowledged" if acknowledged else "unconfirmed"
        return {"run_id": run_id, "group_id": group_id, "tick_id": tick_id, "devices": public_devices}

    def command_group(self, authorization_headers, group_id, payload):
        try:
            device_ids = group_members(group_id)
        except ValueError:
            raise S06ControlError(400, "invalid_request", "Unknown device group.") from None
        actor = self._actor_for_group(authorization_headers, group_id)
        return self._queue_manual(actor, group_id, device_ids, payload)

    def command_device(self, authorization_headers, device_id, payload):
        if type(device_id) is not str or device_id not in DEVICES:
            raise S06ControlError(400, "invalid_request", "Unknown device.")
        groups = [group_id for group_id, members in GROUPS.items() if device_id in members]
        if not groups:
            raise S06ControlError(400, "invalid_request", "Device is not assigned to a controllable group.")
        actor, group_id = self._actor_for_device(authorization_headers, groups)
        return self._queue_manual(actor, group_id, (device_id,), payload)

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
        metadata = row.get("metadata") if type(row.get("metadata")) is dict else {}
        automation = metadata.get("automation") if type(metadata.get("automation")) is dict else None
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
                "automation": automation, "selected": metadata.get("selected"),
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
