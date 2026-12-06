#!/usr/bin/env python3
"""Provision a Litter-Robot 4 locally through an ESPHome Bluetooth Proxy.

Uses ``aioesphomeapi``, ``habluetooth``, and ``bleak-esphome`` so
``whiskerless``'s native BLE scan and Protocomm provisioning flow run cleanly
across the LAN without needing a local Bluetooth adapter near the robot.

Built on ``SisyphusMD/whiskerless`` (MIT License).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path

from aioesphomeapi import APIClient, BluetoothProxyFeature
from bleak_esphome import connect_scanner
from habluetooth import BluetoothManager, set_manager
from habluetooth.usage import (
    install_multiple_bleak_catcher,
    uninstall_multiple_bleak_catcher,
)
from whiskerless import pki
from whiskerless.ble import ProvisioningConfig, provision_robot
from whiskerless.ble.transport import DiscoveredRobot, scan
from whiskerless.robot_profiles import (
    AuthMode,
    RobotProfile,
    RobotProfileStore,
    Serial,
)

log = logging.getLogger("poobots.provision_via_proxy")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run whiskerless BLE provisioning through an ESPHome Bluetooth Proxy."
    )
    parser.add_argument(
        "--proxy-host",
        default=os.environ.get("ESPHOME_PROXY_HOST", ""),
        help="ESPHome proxy hostname or IP (or ESPHOME_PROXY_HOST env var)",
    )
    parser.add_argument(
        "--proxy-port",
        type=int,
        default=int(os.environ.get("ESPHOME_PROXY_PORT", "6053")),
        help="ESPHome native API port (default: 6053)",
    )
    parser.add_argument(
        "--proxy-psk",
        default=os.environ.get("ESPHOME_PROXY_PSK", ""),
        help="ESPHome Noise encryption key (or ESPHOME_PROXY_PSK env var)",
    )
    parser.add_argument(
        "--proxy-password",
        default=os.environ.get("ESPHOME_PROXY_PASSWORD", ""),
        help="Legacy ESPHome API password if no Noise PSK is configured",
    )
    parser.add_argument(
        "--whiskerless-home",
        default=os.environ.get("WHISKERLESS_HOME", ""),
        help="Path to whiskerless store containing broker.json and CA (or WHISKERLESS_HOME)",
    )
    parser.add_argument(
        "--serial",
        default=os.environ.get("LR4_SERIAL", ""),
        help="Litter-Robot 4 serial, e.g. LR4C123456",
    )
    parser.add_argument(
        "--name",
        default="",
        help="Optional friendly name stored in whiskerless RobotProfile",
    )
    parser.add_argument(
        "--address",
        default=None,
        help="Optional BLE MAC address filter for targeted provisioning",
    )
    parser.add_argument(
        "--wifi-ssid",
        default=os.environ.get("LR4_WIFI_SSID", ""),
        help="2.4 GHz Wi-Fi SSID for the robot (or LR4_WIFI_SSID)",
    )
    parser.add_argument(
        "--wifi-pass",
        default=os.environ.get("LR4_WIFI_PASS", ""),
        help="Wi-Fi passphrase (or LR4_WIFI_PASS)",
    )
    parser.add_argument(
        "--scan-timeout",
        type=float,
        default=15.0,
        help="Seconds per BLE scan round (default: 15)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip interactive confirmation before writing to the robot",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging",
    )

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--info-only",
        action="store_true",
        help="Read-only ESPHome API device_info & proxy capability check (safe while HA is connected)",
    )
    mode.add_argument(
        "--scan-only",
        action="store_true",
        help="Scan via ESPHome BLE proxy for an LR4 in pairing mode (temporarily disable HA proxy entry first)",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Connect over BLE and read endpoints/MAC without writing NVS config",
    )
    return parser.parse_args()


def _decode_feature_flags(api: APIClient, info: object) -> list[str]:
    flags = info.bluetooth_proxy_feature_flags_compat(api.api_version)  # type: ignore[attr-defined]
    return [f.name for f in BluetoothProxyFeature if f.name and (flags & f)]


@contextlib.asynccontextmanager
async def _proxy_ble_bridge(
    host: str,
    port: int,
    password: str,
    noise_psk: str | None,
) -> AsyncIterator[tuple[APIClient, list[str], object]]:
    """Attach habluetooth + bleak-esphome to an ESPHome proxy cleanly."""
    api = APIClient(host, port, password, noise_psk=noise_psk or None)
    await api.connect(login=True)
    info = await api.device_info()
    flags = _decode_feature_flags(api, info)
    if "ACTIVE_CONNECTIONS" not in flags:
        await api.disconnect()
        raise RuntimeError(
            f"Proxy {info.name!r} does not advertise ACTIVE_CONNECTIONS (flags={flags})"
        )

    manager = BluetoothManager()
    await manager.async_setup()
    set_manager(manager)
    install_multiple_bleak_catcher()

    client_data = connect_scanner(api, info, True)
    assert client_data.scanner is not None
    unsetup_scanner = client_data.scanner.async_setup()
    unregister = manager.async_register_scanner(client_data.scanner)

    try:
        yield api, flags, client_data
    finally:
        with contextlib.suppress(Exception):
            unsetup_scanner()
        with contextlib.suppress(Exception):
            unregister()
        with contextlib.suppress(Exception):
            client_data.bluetooth_device.async_set_unavailable()
        with contextlib.suppress(Exception):
            uninstall_multiple_bleak_catcher()
        with contextlib.suppress(Exception):
            await manager.async_stop()
        with contextlib.suppress(Exception):
            await api.disconnect()


async def _run_info_only(args: argparse.Namespace) -> int:
    api = APIClient(
        args.proxy_host,
        args.proxy_port,
        args.proxy_password,
        noise_psk=args.proxy_psk or None,
    )
    await api.connect(login=True)
    try:
        info = await api.device_info()
        flags = _decode_feature_flags(api, info)
        print(f"Proxy name:      {info.name}")
        print(f"ESPHome version: {info.esphome_version}")
        print(f"API version:     {api.api_version}")
        print(f"Wi-Fi MAC:       {info.mac_address}")
        print(f"BLE MAC:         {info.bluetooth_mac_address}")
        print(f"Proxy features:  {', '.join(flags) or 'none'}")
        if "ACTIVE_CONNECTIONS" not in flags or "RAW_ADVERTISEMENTS" not in flags:
            print("WARNING: Proxy is missing ACTIVE_CONNECTIONS or RAW_ADVERTISEMENTS.", file=sys.stderr)
            return 2
        return 0
    finally:
        await api.disconnect()


def _pick_robot(found: list[DiscoveredRobot], address: str | None) -> DiscoveredRobot:
    if not found:
        raise RuntimeError(
            "No LR4 in pairing mode seen over proxy. Ensure Connect was held ~3s (blinking yellow) "
            "AND that Home Assistant's ESPHome integration for this proxy is temporarily disabled "
            "while provisioning (ESPHome allows one active BLE raw-advertisement subscriber at a time)."
        )
    if address:
        for robot in found:
            if robot.address.lower() == address.lower():
                return robot
    return found[0]


async def _run_scan_or_provision(args: argparse.Namespace) -> int:
    async with _proxy_ble_bridge(
        args.proxy_host, args.proxy_port, args.proxy_password, args.proxy_psk or None
    ) as (api, flags, client_data):
        info = await api.device_info()
        # Give raw-advertisement packets & connection slot allocations a beat to settle
        await asyncio.sleep(1.5)
        free_slots = client_data.bluetooth_device.ble_connections_free  # type: ignore[attr-defined]
        print(
            f"Connected to proxy {info.name!r} (free_slots={free_slots}, features={', '.join(flags)})",
            flush=True,
        )
        print("Scanning via proxy for LR4 in pairing mode...", flush=True)
        found = await scan(timeout=args.scan_timeout, rounds=2, address=args.address)
        if args.scan_only:
            if not found:
                print(
                    "No advertising LR4 in pairing mode found. (Reminder: if HA is still "
                    "connected to this proxy, HA holds the single BLE subscriber slot.)"
                )
                return 1
            for r in found:
                print(f"  LR4 candidate: address={r.address} name={r.name!r} rssi={r.rssi}")
            return 0

        if not args.serial:
            raise SystemExit("--serial is required for provisioning or --dry-run")
        if not args.whiskerless_home:
            raise SystemExit("--whiskerless-home (or WHISKERLESS_HOME) is required")

        env = {**os.environ, "WHISKERLESS_HOME": str(Path(args.whiskerless_home).expanduser())}
        store = RobotProfileStore.from_env(env)
        broker = store.load_broker()
        store.assert_usable(broker)
        ca_pem = store.ca_path.read_text(encoding="utf-8")

        serial = ProvisioningConfig.check_serial(args.serial)
        identity = None
        if broker.auth is AuthMode.MUTUAL:
            identity = store.robot_identity(serial, persist=False)
        elif broker.auth is AuthMode.SUPPLIED:
            identity = store.load_robot_identity(serial)

        if not args.dry_run and not args.wifi_ssid:
            raise SystemExit("--wifi-ssid is required for non-interactive proxy provisioning")

        config = ProvisioningConfig(
            serial=serial,
            host=broker.host,
            ca_pem=ca_pem,
            wifi_ssid=args.wifi_ssid,
            wifi_pass=args.wifi_pass,
            client_cert=identity.cert_pem if identity else None,
            client_key=identity.key_pem if identity else None,
            write_wifi=bool(args.wifi_ssid),
        )

        target = _pick_robot(found, args.address)
        print(f"Selected LR4: {target.address} (rssi={target.rssi})")

        def _confirm(settled: ProvisioningConfig, mac: str | None) -> bool:
            print("\nProvisioning summary:")
            print(f"  BLE target: {target.address} (MAC {mac or 'unknown'})")
            print(f"  Serial:     {settled.serial}")
            print(f"  Broker:     {settled.host}:8883")
            print(f"  Wi-Fi SSID: {settled.wifi_ssid or '<unchanged>'}")
            print(f"  mTLS cert:  {'yes (ca-signed)' if identity else 'no (anonymous)'}")
            if args.dry_run:
                print("  Mode:       DRY RUN (reads only, zero NVS writes)")
            if args.yes:
                return True
            return input("Proceed? Type 'yes': ").strip().lower() == "yes"

        result = await provision_robot(
            target.address,
            config,
            dry_run=args.dry_run,
            on_step=lambda msg: print(f"  ▸ {msg}"),
            confirm=_confirm,
        )
        print(f"\nResult: success={result.success} message={result.message}")
        if args.dry_run:
            return 0 if result.message else 1
        if not result.success:
            return 1

        store.save_broker(broker)
        if identity is not None:
            store.save_robot_identity(serial, identity)
        cert_serial = pki.issued_serial(identity) if identity else None
        store.save(
            RobotProfile(
                serial=Serial(serial),
                name=args.name or serial,
                wifi_ssid=args.wifi_ssid,
                cert_serial=cert_serial,
            )
        )
        print(f"Saved whiskerless profile for {serial} in {store.root}")
        return 0


def main() -> int:
    args = _parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    if not args.proxy_host:
        raise SystemExit("--proxy-host (or ESPHOME_PROXY_HOST) is required")
    if args.info_only:
        return asyncio.run(_run_info_only(args))
    return asyncio.run(_run_scan_or_provision(args))


if __name__ == "__main__":
    raise SystemExit(main())
