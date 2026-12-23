"""Settings both shipped Stage 1 configurations need to stay recoverable."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

STAGE1 = Path(__file__).resolve().parent.parent / "esphome" / "stage1"


class _Loader(yaml.SafeLoader):
    """SafeLoader that accepts ESPHome's ``!secret`` tag."""


_Loader.add_constructor("!secret", lambda loader, node: f"!secret {node.value}")


@pytest.mark.parametrize("name", ["poobot-stage1.yaml", "poobot-stage1-improv.yaml"])
def test_stage1_can_back_up_all_flash_and_roll_back(name: str) -> None:
    config: dict[str, Any] = yaml.load((STAGE1 / name).read_text(), Loader=_Loader)
    # The default is 4MB: half the robot's flash would be missing from the backup.
    assert config["esp32"]["flash_size"] == "8MB"
    # safe_mode is what keeps bootloader rollback armed; NVS holds the stock data.
    assert config["safe_mode"].get("disabled", False) is False
    options = config["esp32"]["framework"]["sdkconfig_options"]
    assert options["CONFIG_ESP_PHY_CALIBRATION_AND_DATA_STORAGE"] == "n"
