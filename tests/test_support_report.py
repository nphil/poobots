"""Tests for privacy-first support report redaction and Markdown export."""

from __future__ import annotations

from custom_components.poobots.const import LR4_PROV_SERVICE_UUID
from custom_components.poobots.support_report import Redactor, build_support_report


def test_redactor_scrubs_all_private_details_while_preserving_uuids_and_opcodes() -> None:
    """Redactor strips serials, MACs, IPs, PEMs, Wi-Fi creds, keys, home paths, custom names."""
    redactor = Redactor(
        names={"FluffyBot": "[robot 1]", "AliceHome": "[home]"},
    )

    sample = "\n".join(
        [
            f"Discovered service {LR4_PROV_SERVICE_UUID} on LR4S123456 and LR4C987654",
            "Device MAC AA:BB:CC:DD:EE:FF alt aa-bb-cc-dd-ee-ff at 192.0.2.10",
            "Sending command 0x02010201 and macro 0x02A00000 to FluffyBot in AliceHome",
            "wifi_ssid=SecretHome24 wifi_password=SuperSecretWifiPass99",
            '{"ssid": "JsonWifi24", "password": "JsonPassword123", "api_key": "MyShortApiKey99"}',
            "api_key=AbCdEf0123456789GhIjKlMnOpQrStUvWxYz012345==",
            "Loaded config from /home/exampleuser/ha/config and /Users/macuser/certs",
            "Contact user@example.com for details",
            "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSj\n-----END PRIVATE KEY-----",
            "-----BEGIN CERTIFICATE-----\nMIIDXTCCAkWgAwIBAgIJALa8\n-----END CERTIFICATE-----",
        ]
    )

    out = redactor(sample)

    # Every sensitive value MUST be completely absent
    for secret in (
        "LR4S123456",
        "LR4C987654",
        "AA:BB:CC:DD:EE:FF",
        "aa-bb-cc-dd-ee-ff",
        "192.0.2.10",
        "FluffyBot",
        "AliceHome",
        "SecretHome24",
        "SuperSecretWifiPass99",
        "JsonWifi24",
        "JsonPassword123",
        "MyShortApiKey99",
        "AbCdEf0123456789GhIjKlMnOpQrStUvWxYz012345==",
        "exampleuser",
        "macuser",
        "user@example.com",
        "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSj",
        "MIIDXTCCAkWgAwIBAgIJALa8",
    ):
        assert secret not in out, f"Secret leaked into redacted output: {secret!r}"

    # BLE GATT UUID and 8-hex opcodes MUST be preserved for troubleshooting
    assert LR4_PROV_SERVICE_UUID in out
    assert "0x02010201" in out
    assert "0x02A00000" in out
    assert "[redacted PEM]" in out
    assert "/home/[user]" in out
    assert "/Users/[user]" in out


def test_build_support_report_returns_redacted_markdown_and_issue_url() -> None:
    """build_support_report returns redacted Markdown and GitHub bug_report.yml issue URL."""
    entries = [
        (
            1700000000.0,
            "INFO",
            "mqtt_server",
            f"LR4S123456 connected from 192.0.2.10 with UUID {LR4_PROV_SERVICE_UUID} cmd 0x02010201",
        ),
        (
            1700000005.0,
            "WARNING",
            "ble_provisioning",
            "wifi_ssid=PrivateNet wifi_password=TopSecretPass mac=AA:BB:CC:DD:EE:FF host=broker.example.com",
        ),
    ]

    report = build_support_report(
        ha_version="2026.12.2",
        integration_version="0.3.0",
        cert_status={
            "mode": "relay",
            "ready": True,
            "days_remaining": 45,
            "broker_host": "broker.example.com",
        },
        devices={
            "LR4S123456": {
                "name": "BasementBox",
                "mac": "AA:BB:CC:DD:EE:FF",
                "connected": True,
                "status": "Ready",
                "esp_version": "1.4.4",
                "mainboard_version": "1.1.2",
                "rssi": -57,
            }
        },
        checkpoints={"hub_ready": True, "ble_paired": True, "mqtt_connected": True},
        extra_names=["CustomSecretName"],
        extra_note="Testing note for CustomSecretName at 192.0.2.10 on LR4S123456",
        entries=entries,
        now=1700000100.0,
    )

    assert report["redacted"] is True
    assert report["entries_included"] == 2
    assert "bug_report.yml" in report["issue_url"]
    assert report["issue_url"].startswith("https://github.com/nphil/poobots/issues/new")

    md = report["markdown"]
    assert "### Poobots support report" in md
    assert "Poobots 0.3.0, Home Assistant 2026.12.2" in md
    assert LR4_PROV_SERVICE_UUID in md
    assert "0x02010201" in md

    for leaked in (
        "LR4S123456",
        "AA:BB:CC:DD:EE:FF",
        "192.0.2.10",
        "broker.example.com",
        "BasementBox",
        "CustomSecretName",
        "PrivateNet",
        "TopSecretPass",
    ):
        assert leaked not in md, f"Leaked private value in support report: {leaked!r}"
