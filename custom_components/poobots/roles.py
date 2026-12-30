"""Which entity of a litter robot plays which part, and how to read it.

Works with the Poobots firmware, the Poobots and whiskerless local integrations and the core
litterrobot integration. The card has the same kind of table in `card/src/core/roles.ts`.
"""

from __future__ import annotations

from datetime import datetime

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfMass
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify
from homeassistant.util.unit_conversion import MassConverter

# role: (domain, names by preference). A name is a translation key, the slug of the entity's
# original name, or the end of its entity id.
ROLES: dict[str, tuple[str, tuple[str, ...]]] = {
    "inside": ("binary_sensor", ("weight_detected", "cat_detected")),
    "entrance": ("binary_sensor", ("curtain_detected",)),
    "status_code": ("sensor", ("status_code",)),  # litterrobot: "cd" means a cat is inside
    "last_visit": ("sensor", ("last_visit",)),
    "visit_weight": ("sensor", ("last_visit_weight",)),
    "visit_seconds": ("sensor", ("last_visit_duration",)),
    "cat_weight": ("sensor", ("last_cat_weight", "pet_weight")),
    "status": ("sensor", ("robot_status", "status", "status_code")),
    "last_cycle": ("sensor", ("last_cycle",)),
    "last_cycle_result": ("sensor", ("last_cycle_result",)),
    "last_cycle_seconds": ("sensor", ("last_cycle_duration",)),
    "last_cycle_peak": ("sensor", ("last_cycle_peak_current",)),
    "fault": ("sensor", ("fault",)),
    "motor_fault": ("binary_sensor", ("globe_motor_fault",)),
    "clean_cycles": ("sensor", ("clean_cycles", "clean_cycle_count", "total_cycles")),
}
# Entity id endings that must never pass for a shorter one: "hopper_status" is not "status".
_LONGER = {
    "hopper_status": True,
    "sub_status": True,
    "wifi_status": True,
    "globe_motor_fault": True,
    "motor_fault": True,
    "motor_retract_fault": True,
    "usb_fault": True,
    "usb_port_fault": True,
}


def _ends_with(entity_id: str, name: str) -> bool:
    object_id = entity_id.partition(".")[2]
    if object_id != name and not object_id.endswith(f"_{name}"):
        return False
    return not any(
        longer != name and longer.endswith(name) and object_id.endswith(longer)
        for longer in _LONGER
    )


@callback
def find_roles(hass: HomeAssistant, device_id: str) -> dict[str, str]:
    """The entity id of every role the robot's device has."""
    entries = er.async_entries_for_device(er.async_get(hass), device_id)
    found: dict[str, str] = {}
    for role, (domain, names) in ROLES.items():
        ours = [entry for entry in entries if entry.domain == domain]
        match = next(
            (
                entry
                for name in names
                for entry in ours
                if name == entry.translation_key or name == slugify(entry.original_name or "")
            ),
            None,
        ) or next(
            (entry for name in names for entry in ours if _ends_with(entry.entity_id, name)), None
        )
        if match:
            found[role] = match.entity_id
    return found


def known(state: State | None) -> str | None:
    """The state, or None when it says nothing."""
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE, ""):
        return None
    return state.state


def timestamp(state: State | None) -> datetime | None:
    value = known(state)
    return None if value is None else dt_util.parse_datetime(value)


def number(state: State | None) -> float | None:
    value = known(state)
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def pounds(state: State | None) -> float | None:
    """A weight in lb, from the entity's own unit. A pound or less is no cat on the scale."""
    value = number(state)
    if value is None or state is None:
        return None
    unit = state.attributes.get("unit_of_measurement")
    if unit in MassConverter.VALID_UNITS:
        value = MassConverter.convert(value, unit, UnitOfMass.POUNDS)
    return round(value, 2) if value > 1 else None
