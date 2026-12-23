"""Builds the firmware's own code for this computer and tries it out."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from tests.firmware.sim.many_lives import build_simulator, compile_for_this_computer

pytestmark = pytest.mark.skipif(not (shutil.which("g++") or shutil.which("clang++")), reason="no C++ compiler")


def test_firmware_decision_logic(tmp_path: Path) -> None:
    """The rules that judge visits, cycles, the hopper and the drawer hold on real data."""
    source = Path(__file__).parent / "firmware" / "test_poobot_logic.cpp"
    binary = compile_for_this_computer(
        tmp_path / "logic", "-Werror", "-fsanitize=undefined", "-fno-sanitize-recover", str(source)
    )
    result = subprocess.run([str(binary)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture(scope="module")
def simulator(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The pretend robot, built once."""
    return build_simulator(tmp_path_factory.mktemp("simulator"))


@pytest.mark.parametrize("spoiled", [0, 3])
def test_firmware_lives_with_cats(simulator: Path, spoiled: int) -> None:
    """Months of cats, outages, power cuts and spoiled messages break none of the promises.

    No used box stays dirty without an alarm, no alarm comes for nothing, nothing moves with a cat near,
    and Home Assistant hears of every visit exactly once.
    """
    result = subprocess.run([str(simulator), "20", "6", str(spoiled)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
