"""Deterministic S06 environmental rules and same-tick arbitration."""
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation

from s06_simulator.device import COMMANDS
from s06_simulator.registry import DEVICES


SAFETY_OFF = frozenset(("turn lights off", "switch non-essential load off"))


def _number(value, name):
    if type(value) not in (int, float, Decimal) or isinstance(value, bool):
        raise ValueError(f"{name} must be numeric")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{name} must be numeric") from None
    if not number.is_finite():
        raise ValueError(f"{name} must be finite")
    return number


def _priority(command, source):
    actuator = COMMANDS[command][0]
    return (2 if source == "automatic" and command in SAFETY_OFF else
            1 if source == "manual" else 0, actuator, command)


class S06RuleEngine:
    """Evaluate fixture readings against the agreed thresholds and UTC rules."""

    @staticmethod
    def evaluate(readings, *, utc_time, vacancy_seconds=None, manual_command=None):
        if not isinstance(utc_time, datetime) or utc_time.tzinfo is None:
            raise ValueError("utc_time must include a timezone")
        utc_time = utc_time.astimezone(timezone.utc)
        if not isinstance(readings, dict) or not readings:
            raise ValueError("readings must map at least one device to sensor values")
        if any(type(device_id) is not str or device_id not in DEVICES for device_id in readings):
            raise ValueError("unknown device in readings")
        if any(not isinstance(values, dict) for values in readings.values()):
            raise ValueError("each reading set must be an object")
        if vacancy_seconds is not None:
            seconds = _number(vacancy_seconds, "vacancy_seconds")
            if seconds < 0:
                raise ValueError("vacancy_seconds cannot be negative")
        else:
            seconds = None
        if manual_command is not None and (type(manual_command) is not str or manual_command not in COMMANDS):
            raise ValueError("unsupported manual command")

        per_device = {device_id: [] for device_id in readings}
        for device_id, values in readings.items():
            if set(values) - {"room_temperature", "room_humidity", "motion_status",
                              "electricity_consumption"}:
                raise ValueError("unknown sensor field")
            if "room_temperature" in values and _number(values["room_temperature"], "temperature") > 28:
                per_device[device_id].append(("cool", "automatic", "temperature_above_28"))
            if "room_humidity" in values and _number(values["room_humidity"], "humidity") > 70:
                per_device[device_id].append(("ventilate", "automatic", "humidity_above_70"))
            if "motion_status" in values:
                if type(values["motion_status"]) is not bool:
                    raise ValueError("motion_status must be Boolean")
                if values["motion_status"]:
                    per_device[device_id].append(("turn lights on", "automatic", "motion_detected"))
            if "electricity_consumption" in values and _number(
                    values["electricity_consumption"], "electricity_consumption") > 1000:
                per_device[device_id].append(("switch non-essential load off", "automatic",
                                              "power_above_1000"))
            if not time(9, 0) <= utc_time.timetz().replace(tzinfo=None) < time(18, 0):
                per_device[device_id].append(("switch non-essential load off", "automatic",
                                              "outside_09_00_to_18_00_utc"))
            if seconds is not None and seconds >= 60:
                per_device[device_id].append(("turn lights off", "automatic", "vacant_at_least_60_seconds"))
            if manual_command is not None:
                per_device[device_id].append((manual_command, "manual", "manual_request"))
        return per_device


def arbitrate(candidates):
    """Select one candidate per actuator; deterministic safety OFF precedence."""
    by_actuator = {}
    for candidate in candidates:
        command, source, reason = candidate
        actuator = COMMANDS[command][0]
        current = by_actuator.get(actuator)
        ranked = (_priority(command, source), command, source, reason)
        if current is None or ranked > current:
            by_actuator[actuator] = ranked
    return [(row[1], row[2], row[3]) for _, row in sorted(by_actuator.items())]
