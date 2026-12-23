"""Migration checkpoints and the generated Stage 2 configuration."""

from __future__ import annotations

from typing import Any

import pytest
import yaml

from custom_components.poobots import ota_manager
from custom_components.poobots.ota_manager import (
    CheckpointStore,
    RobotCheckpoint,
    generate_stage2_yaml,
)
from tests.conftest import InMemoryHAStore

SERIAL = "LR4S000001"
OTHER = "LR4S000002"


def _stored() -> InMemoryHAStore:
    return InMemoryHAStore({"robots": {OTHER: {"backup_verified": True, "stage1_port": 8123}}})


# ---------------------------------------------------------------------------
# Checkpoints
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("operation", ["update", "save", "reset"])
async def test_writing_before_loading_keeps_the_other_robots(operation: str) -> None:
    """A fresh store must not wipe another robot's verified-backup record."""
    backend = _stored()
    store = CheckpointStore(store=backend)
    if operation == "update":
        await store.async_update(SERIAL, stage1_flashed=True)
    elif operation == "save":
        await store.async_save()
    else:
        await store.async_reset(SERIAL)
    assert backend.data is not None
    assert backend.data["robots"][OTHER]["backup_verified"] is True


async def test_checkpoints_round_trip() -> None:
    backend = InMemoryHAStore()
    store = CheckpointStore(store=backend)
    await store.async_update(SERIAL.lower(), stage1_token="t", stage1_port=81)
    loaded = (await CheckpointStore(store=backend).async_load())[SERIAL]
    assert (loaded.stage1_token, loaded.stage1_port) == ("t", 81)
    assert loaded.updated_at is not None
    await store.async_reset(SERIAL)
    assert await CheckpointStore(store=backend).async_load() == {}


async def test_peek_does_not_create_and_get_does() -> None:
    store = CheckpointStore()
    assert store.peek(SERIAL) is None and store.peek("") is None and store.all() == {}
    assert store.get(SERIAL) == RobotCheckpoint(serial=SERIAL)
    assert store.peek(SERIAL) is not None and list(store.all()) == [SERIAL]
    with pytest.raises(ValueError):
        store.get(" ")


async def test_unknown_fields_change_nothing() -> None:
    backend = InMemoryHAStore()
    store = CheckpointStore(store=backend)
    with pytest.raises(ValueError):
        await store.async_update(SERIAL, stage1_flashed=True, typo=1)
    assert backend.save_count == 0 and store.peek(SERIAL) is None


async def test_damaged_storage_loads_safely() -> None:
    backend = InMemoryHAStore({SERIAL: {"stage1_port": "junk"}, OTHER: "not a dict"})
    loaded = await CheckpointStore(store=backend).async_load()
    assert list(loaded) == [SERIAL] and loaded[SERIAL].stage1_port == 8099
    assert await CheckpointStore().async_load() == {}


async def test_home_assistant_storage_is_private(monkeypatch: pytest.MonkeyPatch) -> None:
    """The checkpoint holds the Stage 1 token, so the file must not be world readable."""
    options: dict[str, Any] = {}

    class FakeStore:
        def __init__(self, *_args: object, **kwargs: Any) -> None:
            options.update(kwargs)

        def __class_getitem__(cls, _item: object) -> type[FakeStore]:
            return cls

    monkeypatch.setattr("homeassistant.helpers.storage.Store", FakeStore)
    CheckpointStore(object())  # type: ignore[arg-type]
    assert options == {"private": True}


async def test_memory_store_is_used_without_home_assistant() -> None:
    store = CheckpointStore()
    await store.async_update(SERIAL, hub_ready=True)
    assert (await store.async_load())[SERIAL].hub_ready


# ---------------------------------------------------------------------------
# Stage 2 configuration
# ---------------------------------------------------------------------------


class _Loader(yaml.SafeLoader):
    """SafeLoader that keeps ``!secret`` tags as readable strings."""


_Loader.add_constructor("!secret", lambda loader, node: f"!secret {node.value}")


def load(text: str) -> dict[str, Any]:
    data = yaml.load(text, Loader=_Loader)
    assert isinstance(data, dict)
    return data


@pytest.mark.parametrize(
    "hostile",
    [
        'x"\nweb_server:\n  port: 80',
        "a: b # c",
        "!secret wifi_password",
        "${poobots_version} $name /etc/passwd",
        "\x00\x07\x1b[31m\u2028\u2029\u0085",
        "- [1, 2]\n---\n*alias &anchor",
        "é" * 400,
        "",
    ],
)
def test_hostile_names_stay_inside_their_two_values(hostile: str) -> None:
    config = load(generate_stage2_yaml(hostile, hostile, enable_ble_proxy=True))
    assert set(config) == {"substitutions", "packages", "api", "ota", "wifi"}
    substitutions = config["substitutions"]
    name = substitutions["name"]
    assert 0 < len(name) <= 23 and set(name) <= set("abcdefghijklmnopqrstuvwxyz0123456789-")
    assert not name.startswith("-") and not name.endswith("-")
    friendly = substitutions["friendly_name"]
    assert 0 < len(friendly.encode()) <= 120
    assert friendly.isprintable() and "$" not in friendly and "/" not in friendly


def test_generated_config_pins_the_release_and_keeps_secrets_out() -> None:
    config = load(generate_stage2_yaml("Poobot One", "Poobot One"))
    assert config["substitutions"] == {
        "name": "poobot-one",
        "friendly_name": "Poobot One",
        "poobots_version": ota_manager.VERSION,
    }
    package = config["packages"]["poobots"]
    assert package["ref"] == f"v{ota_manager.VERSION}"
    assert package["files"] == ["esphome/stage2/poobot-base.yaml"]
    assert config["api"]["encryption"]["key"] == "!secret api_key"
    assert config["ota"][0]["password"] == "!secret ota_password"
    assert config["wifi"] == {
        "ssid": "!secret wifi_ssid",
        "password": "!secret wifi_password",
        "ap": {"password": "!secret ap_password"},
    }


def test_ble_proxy_adds_its_package() -> None:
    files = load(generate_stage2_yaml("a", "b", True))["packages"]["poobots"]["files"]
    assert files[-1] == "esphome/stage2/poobot-ble-proxy.yaml"


def test_yaml_quote_escapes_what_yaml_would_reject() -> None:
    value = 'q" \\ \n \x7f \u2028 é'
    assert yaml.safe_load(ota_manager._yaml_quote(value)) == value
