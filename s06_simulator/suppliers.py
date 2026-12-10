"""Fictional supplier formats SUP-A and SUP-B and their adapters (S06-C05).

Both adapters produce the same typed telemetry event:

    event_id, run_id, device_id, timestamp, sensor_field, value, unit,
    supplier, source_id, source_payload

The adapters only change the shape (field names, codes and timestamp format).
They keep the reading value unchanged, keep the supplier's own source ID, and
keep a copy of the original supplier message in source_payload. Checking the
value itself (for example a missing or non-numeric reading) is left to
ingestion validation.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone

from s06_simulator.registry import SENSOR_UNITS, device

SUPPLIERS = ("SUP-A", "SUP-B")

# Short codes used in fictional source IDs and by SUP-B.
FIELD_CODES = {
    "room_temperature": "TEMP",
    "room_humidity": "RH",
    "motion_status": "PIR",
    "electricity_consumption": "PWR",
}
CODE_FIELDS = {code: field for field, code in FIELD_CODES.items()}

# SUP-B unit codes -> unit names used in the typed event.
SUP_B_UNITS = {"C": "deg C", "RH": "%RH", "BOOL": "boolean", "W": "W"}
SUP_B_UNIT_CODES = {unit: code for code, unit in SUP_B_UNITS.items()}


def iso_utc(moment: datetime) -> str:
    """Format a timezone-aware time in UTC, preserving fractional seconds."""
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_iso_utc(text: object) -> datetime:
    """Parse an ISO 8601 time that states its timezone."""
    if type(text) is not str:
        raise ValueError("timestamp must be an ISO 8601 string")
    moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return moment


def _check_field_and_unit(site: object, field: object, unit: object) -> None:
    device(site)  # raises ValueError for an unknown site device
    if field not in SENSOR_UNITS:
        raise ValueError(f"Unknown sensor field: {field!r}")
    if unit != SENSOR_UNITS[field]:
        raise ValueError(f"Unexpected unit {unit!r} for {field}")


def _typed_event(*, event_id, run_id, device_id, timestamp, sensor_field, value,
                 supplier, source_id, source_payload) -> dict:
    return {
        "event_id": event_id,
        "run_id": run_id,
        "device_id": device_id,
        "timestamp": timestamp,
        "sensor_field": sensor_field,
        "value": value,
        "unit": SENSOR_UNITS[sensor_field],
        "supplier": supplier,
        "source_id": source_id,
        "source_payload": copy.deepcopy(source_payload),
    }


# ---------------------------------------------------------------- SUP-A
# Flat message with ISO time:
# {"supplier": "SUP-A", "sensor_id": "SUPA-SITE-01-TEMP", "site": "SITE-01",
#  "field": "room_temperature", "reading": 31, "uom": "deg C",
#  "read_at": "2026-11-25T12:05:00Z"}

SUP_A_KEYS = {"supplier", "sensor_id", "site", "field", "reading", "uom", "read_at"}


def sup_a_sample(site: str, field: str, value, timestamp: str) -> dict:
    """Build a synthetic SUP-A message (used for S06-C05 and tests)."""
    return {
        "supplier": "SUP-A",
        "sensor_id": f"SUPA-{site}-{FIELD_CODES[field]}",
        "site": site,
        "field": field,
        "reading": value,
        "uom": SENSOR_UNITS[field],
        "read_at": iso_utc(parse_iso_utc(timestamp)),
    }


def from_sup_a(payload: object, *, event_id: str, run_id: str) -> dict:
    """Normalise one SUP-A message into the typed event."""
    if not isinstance(payload, dict) or set(payload) != SUP_A_KEYS or payload["supplier"] != "SUP-A":
        raise ValueError("Not a SUP-A message")
    _check_field_and_unit(payload["site"], payload["field"], payload["uom"])
    return _typed_event(
        event_id=event_id, run_id=run_id, device_id=payload["site"],
        timestamp=iso_utc(parse_iso_utc(payload["read_at"])),
        sensor_field=payload["field"], value=payload["reading"],
        supplier="SUP-A", source_id=payload["sensor_id"], source_payload=payload,
    )


# ---------------------------------------------------------------- SUP-B
# Nested message with short codes and Unix seconds:
# {"vendor": "SUP-B", "ref": "SUPB-SITE-01-TEMP", "loc": {"site": "SITE-01"},
#  "data": {"type": "TEMP", "val": 31, "unit": "C"}, "epoch": 1764072300}

SUP_B_KEYS = {"vendor", "ref", "loc", "data", "epoch"}


def sup_b_sample(site: str, field: str, value, timestamp: str) -> dict:
    """Build a synthetic SUP-B message (used for S06-C05 and tests)."""
    return {
        "vendor": "SUP-B",
        "ref": f"SUPB-{site}-{FIELD_CODES[field]}",
        "loc": {"site": site},
        "data": {"type": FIELD_CODES[field], "val": value,
                 "unit": SUP_B_UNIT_CODES[SENSOR_UNITS[field]]},
        "epoch": int(parse_iso_utc(timestamp).timestamp()),
    }


def from_sup_b(payload: object, *, event_id: str, run_id: str) -> dict:
    """Normalise one SUP-B message into the typed event."""
    if not isinstance(payload, dict) or set(payload) != SUP_B_KEYS or payload["vendor"] != "SUP-B":
        raise ValueError("Not a SUP-B message")
    loc, data, epoch = payload["loc"], payload["data"], payload["epoch"]
    if not isinstance(loc, dict) or set(loc) != {"site"}:
        raise ValueError("SUP-B loc must contain only site")
    if not isinstance(data, dict) or set(data) != {"type", "val", "unit"}:
        raise ValueError("SUP-B data must contain type, val and unit")
    if type(epoch) is not int or epoch < 0:
        raise ValueError("SUP-B epoch must be non-negative Unix seconds")
    field = CODE_FIELDS.get(data["type"])
    _check_field_and_unit(loc["site"], field, SUP_B_UNITS.get(data["unit"]))
    return _typed_event(
        event_id=event_id, run_id=run_id, device_id=loc["site"],
        timestamp=iso_utc(datetime.fromtimestamp(epoch, timezone.utc)),
        sensor_field=field, value=data["val"],
        supplier="SUP-B", source_id=payload["ref"], source_payload=payload,
    )


ADAPTERS = {"SUP-A": from_sup_a, "SUP-B": from_sup_b}
SAMPLES = {"SUP-A": sup_a_sample, "SUP-B": sup_b_sample}


def normalise(supplier: str, payload: object, *, event_id: str, run_id: str) -> dict:
    """Normalise a message from the named supplier profile."""
    if supplier not in ADAPTERS:
        raise ValueError(f"Unknown supplier profile: {supplier!r}")
    try:
        return ADAPTERS[supplier](payload, event_id=event_id, run_id=run_id)
    except (KeyError, TypeError, OverflowError, OSError) as exc:
        raise ValueError(f"Malformed {supplier} message") from exc
