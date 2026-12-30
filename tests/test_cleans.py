"""Cleans, faults and the fault that keeps coming back."""

from __future__ import annotations

from homeassistant.core import State

from custom_components.poobots.cleans import (
    Clean,
    Fault,
    cleans_message,
    fault_kind,
    trouble,
)

PINCH = "Pinch detected"
EVERY = 3_600_000
SECONDS = 200


def history(pattern: str) -> tuple[list[Clean], list[Fault]]:
    """One clean a letter: "." smooth, "F" one fault, "2" two, "S" one and stopped early."""
    cleans, faults = [], []
    for index, letter in enumerate(pattern):
        at = (index + 1) * EVERY
        result = "Stopped early" if letter == "S" else "Completed"
        cleans.append(Clean(at, SECONDS, result, 300.0))
        began = at - SECONDS * 1000
        offsets = {"F": [9 + index % 2], "S": [9], "2": [9, 60]}.get(letter, [])
        faults += [Fault(began + offset * 1000, PINCH, 2) for offset in offsets]
    return cleans, faults


def test_three_in_five_cleans_begin_it_and_five_smooth_ones_end_it() -> None:
    real = "." * 39 + "F.FF." + "F" * 15
    assert trouble(*history(real[:42])) is None
    assert trouble(*history(real[:43])) is not None
    assert trouble(*history(real)) == {
        "kind": PINCH,
        "since": 40 * EVERY,
        "cleans": 18,
        "of": 20,
        "tries": 1,
        "stopped": 0,
        "spot": 10,
        "level": 1,
    }
    assert trouble(*history(real + "....")) is not None
    assert trouble(*history(real + ".....")) is None


def test_two_tries_or_a_stopped_clean_make_it_worse() -> None:
    twice = trouble(*history("FF2"))
    assert twice is not None
    assert (twice["tries"], twice["level"], twice["spot"]) == (2, 2, None)
    stopped = trouble(*history("FSF"))
    assert stopped is not None
    assert (stopped["stopped"], stopped["level"], stopped["spot"]) == (1, 2, 9)


def test_only_the_kind_with_the_most_cleans_is_told() -> None:
    cleans, faults = history("FFFF")
    faults += [Fault(clean.at - 1000, "Undervoltage", 1) for clean in cleans[1:]]
    faults.sort(key=lambda fault: fault.at)
    found = trouble(cleans, faults)
    assert found is not None
    assert (found["kind"], found["cleans"]) == (PINCH, 4)


def test_a_fault_belongs_to_the_clean_it_happened_in() -> None:
    clean = Clean(1_000_000, 100, None, None)
    unknown = Clean(3_000_000, None, None, None)
    faults = [
        Fault(884_000, "too early"),
        Fault(886_000, "just before"),
        Fault(2_400_000, "during"),
        Fault(3_100_000, "after"),
    ]
    assert [one["faults"] for one in cleans_message([clean, unknown], faults, 0)] == [
        ["just before"],
        ["during"],
    ]


def test_what_robots_say_is_a_fault() -> None:
    def says(role: str, value: str) -> str | None:
        return fault_kind(role, State("sensor.x", value))

    assert [says("fault", value) for value in ("None", "none", "ok", "")] == [None] * 4
    assert says("fault", "Undervoltage") == "Undervoltage"
    assert says("motor_fault", "on") == "Globe motor fault"
    assert says("motor_fault", "off") is None
    assert says("status_code", "otf") == "Globe motor over-torque"
    assert says("status_code", "rdy") is None
