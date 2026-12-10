"""Fictional S06 sites, devices and groups.

All names are synthetic. The device IDs match the fixtures in
fixtures/scenario-cases.yml, where each site has one simulated device whose ID
is the site ID (for example SITE-01).
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

# Sensor field -> unit. These are the four readings in the S06 cases.
SENSOR_UNITS: Mapping[str, str] = MappingProxyType({
    "room_temperature": "deg C",
    "room_humidity": "%RH",
    "motion_status": "boolean",
    "electricity_consumption": "W",
})

# The four simulated actuators at every site (effects are added in PR 07).
ACTUATORS = ("air_conditioner", "ventilation_fan", "lighting", "smart_power_switch")

SITES: Mapping[str, str] = MappingProxyType({
    "SITE-01": "Fictional site 01",
    "SITE-02": "Fictional site 02",
})


@dataclass(frozen=True)
class Device:
    """One simulated site device with its sensors and actuators."""

    device_id: str
    site_id: str
    sensor_fields: tuple[str, ...] = tuple(SENSOR_UNITS)
    actuators: tuple[str, ...] = ACTUATORS


DEVICES: Mapping[str, Device] = MappingProxyType({
    "SITE-01": Device("SITE-01", "SITE-01"),
    "SITE-02": Device("SITE-02", "SITE-02"),
})

# GROUP-01 spans two sites, as required by S06-C06.
GROUPS: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "GROUP-01": ("SITE-01", "SITE-02"),
})


def device(device_id: str) -> Device:
    """Return a registered device or raise ValueError for an unknown ID."""
    if type(device_id) is not str or device_id not in DEVICES:
        raise ValueError(f"Unknown device_id: {device_id!r}")
    return DEVICES[device_id]


def group_members(group_id: str) -> tuple[str, ...]:
    """Return the device IDs in a group or raise ValueError."""
    if type(group_id) is not str or group_id not in GROUPS:
        raise ValueError(f"Unknown group_id: {group_id!r}")
    return GROUPS[group_id]


def _check_registry() -> None:
    """Stop at import time if the registry is inconsistent."""
    for device_id, entry in DEVICES.items():
        if entry.device_id != device_id or entry.site_id not in SITES:
            raise RuntimeError(f"Invalid registry entry: {device_id}")
    for group_id, members in GROUPS.items():
        if not members or any(member not in DEVICES for member in members):
            raise RuntimeError(f"Group {group_id} has an unknown device")


_check_registry()
