"""Lets the firmware live through many simulated months, several robots at a time.

    python tests/firmware/sim/many_lives.py [robots] [spoiled messages per 1000] [first seed]

Every robot lives for 30 days and can be repeated: the same seed gives the same life. To follow one event
by event, run the simulator itself: `sim 30 1 <spoiled> <seed> v`.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).parent
COMPONENT = HERE.parents[2] / "esphome" / "components" / "poobot_lr4"


def compile_for_this_computer(output: Path, *arguments: str) -> Path:
    """Compiles C++ the way both firmware tests need it."""
    compiler = shutil.which("g++") or shutil.which("clang++")
    if compiler is None:
        raise FileNotFoundError("no C++ compiler")
    subprocess.run([compiler, "-std=c++20", "-Wall", "-Wextra", *arguments, "-o", str(output)], check=True)
    return output


def build_simulator(folder: Path) -> Path:
    """The whole component, with a pretend robot instead of ESPHome and the mainboard."""
    sources = [COMPONENT / "poobot_lr4.h", COMPONENT / "poobot_lr4.cpp"]
    for name in {name for source in sources for name in re.findall(r'"(esphome/[^"]*)"', source.read_text())}:
        header = folder / name
        header.parent.mkdir(parents=True, exist_ok=True)
        header.write_text(f'#include "{HERE / "esphome.h"}"\n')
    return compile_for_this_computer(
        folder / "sim",
        "-O2",
        "-Wno-unused-parameter",
        f"-I{folder}",
        f"-I{COMPONENT}",
        str(sources[1]),
        str(HERE / "sim_litter_robot.cpp"),
    )


def main(robots: int = 200, spoiled: int = 1, first: int = 1) -> int:
    """Runs them all and prints what went wrong, and the totals."""

    def live(seed: int) -> list[str]:
        command = [str(simulator), "30", "1", str(spoiled), str(seed)]
        return subprocess.run(command, capture_output=True, text=True, check=False).stdout.splitlines()

    totals: dict[str, int] = {}
    with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor(os.cpu_count()) as pool:
        simulator = build_simulator(Path(folder))
        for lines in pool.map(live, range(first, first + robots)):
            print(*lines[:-1], sep="\n", end="\n" if lines[1:] else "")
            for part in lines[-1].split(", "):
                number, _, what = part.partition(" ")
                before = totals.get(what, 0)
                totals[what] = max(before, int(number)) if "worst" in what else before + int(number)
    print(", ".join(f"{number} {what}" for what, number in totals.items()))
    return int(totals["violations"] > 0)


if __name__ == "__main__":
    sys.exit(main(*map(int, sys.argv[1:4])))
