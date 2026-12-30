"""Privacy-first support report ("Copy report for GitHub") for Poobots.

Produces a concise Markdown summary (versions, certificate health, robot status,
onboarding checkpoints, and recent integration log lines) with all private details
scrubbed before the text leaves Home Assistant: LR4 serial numbers, MAC and IP
addresses, PEM certificates/keys, secrets/tokens, Wi-Fi SSIDs, hostnames, emails,
and personal names. BLE GATT UUIDs and 8-hex LR4 register opcodes are preserved
so Bluetooth and protocol troubleshooting remains actionable.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import logging
import re
import time
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import ISSUES_URL, VERSION

_PACKAGE = __name__.rsplit(".", 1)[0]
NEW_ISSUE_URL = f"{ISSUES_URL}/new?template=bug_report.yml"

LOG_KEEP = 400
LOG_SHOWN = 150
ENTRY_MAX = 2000
REPORT_MAX = 30000

LogEntry = tuple[float, str, str, str]  # timestamp, level, module, message


class ReportLog(logging.Handler):
    """Keeps the newest Poobots log entries in memory for the support report."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.entries: deque[LogEntry] = deque(maxlen=LOG_KEEP)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = record.getMessage()
            if record.exc_info:
                text += "\n" + logging.Formatter().formatException(record.exc_info)
        except Exception:  # noqa: BLE001 - a logging handler must never raise
            self.handleError(record)
            return
        module = record.name.removeprefix(f"{_PACKAGE}.")
        # `Handler.handle` holds the handler lock here; `snapshot` takes the same one.
        self.entries.append((record.created, record.levelname, module, text))

    def snapshot(self) -> list[LogEntry]:
        """Copy the entries; other threads may be logging."""
        self.acquire()
        try:
            return list(self.entries)
        finally:
            self.release()


REPORT_LOG = ReportLog()


def install_report_log() -> None:
    """Attach the ring-buffer handler to the integration logger."""
    logger = logging.getLogger(_PACKAGE)
    if REPORT_LOG not in logger.handlers:
        logger.addHandler(REPORT_LOG)


def normalize_mac(raw: str) -> str:
    """Normalize a MAC address to lowercase colon-free hex for stable lookups."""
    return re.sub(r"[^0-9a-fA-F]", "", raw).lower()


# Multi-line PEM certificate / key blocks
_PEM_BLOCK = re.compile(
    r"-----BEGIN [A-Z0-9 ]+-----[\s\S]*?-----END [A-Z0-9 ]+-----",
    re.MULTILINE,
)

# Keyed fields in log lines, JSON, or YAML snippets
_KEYED_FIELDS = (
    r"(?:[a-z0-9]+_)?(?:password|passwd|secret|token|key|ssid|host|hostname|broker|wifi|serial|name|email)"
)
_KEYED_JSON = re.compile(
    rf'(["\'])({_KEYED_FIELDS})\1\s*:\s*("[^"]*"|\'[^\']*\'|[^\s,}}\]]+)',
    re.IGNORECASE,
)
_KEYED_KV = re.compile(
    rf"(?<![\w-])({_KEYED_FIELDS})\s*=\s*('[^']*'|\"[^\"]*\"|[^\s,;)\]}}]+)",
    re.IGNORECASE,
)
_KEYED_YAML = re.compile(
    r"(?<![\w-])((?:[a-z0-9]+_)?(?:password|passwd|secret|token|api_key|ssid|broker_host|hostname|email))"
    r"\s*:\s*(?!\s*(?:!secret\b|\[removed\]))('[^']*'|\"[^\"]*\"|[^\s,;)\]\}]+)",
    re.IGNORECASE,
)

# Home directory usernames
_HOME_DIR = re.compile(r"(/home/|/Users/)[^/\s]+")

# Standalone email addresses
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# UUIDs are matched FIRST so BLE GATT service/characteristic UUIDs pass through untouched.
# 8-hex register frames like 0x02A00000 are shorter than 12 hex digits and also pass through.
_TOKEN = re.compile(
    r"(?P<uuid>\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b)"
    r"|(?P<serial>(?<![A-Za-z0-9])LR4[A-Z0-9]{4,}(?![A-Za-z0-9]))"
    r"|(?P<mac>\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b)"
    r"|(?P<ip>\b(?:\d{1,3}\.){3}\d{1,3}\b)"
    r"|(?P<hex>\b(?:0x)?[0-9a-f]{12,}\b)"
    r"|(?P<b64>(?<![\w/.-])[A-Za-z0-9+/=_-]{28,}(?![\w/.-]))",
    re.IGNORECASE,
)

# Common words that should never be treated as private names even if passed in.
_PLAIN_WORDS = frozenset(
    {
        "robot",
        "poobot",
        "poobots",
        "litter",
        "litter-robot",
        "litter-robot 4",
        "whisker",
        "home",
        "ready",
        "idle",
        "auto",
        "relay",
        "manual",
        "esphome",
        "stock",
        "local",
        "status",
        "drawer",
        "hopper",
        "globe",
        "bonnet",
        "sleep",
    }
)

SENSITIVE_DICT_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "key",
        "api_key",
        "ota_password",
        "ap_password",
        "backup_token",
        "eab_kid",
        "eab_hmac",
        "cert_pem",
        "key_pem",
        "private_key",
        "client_key",
        "client_cert",
        "ca_key",
        "ssid",
        "wifi_ssid",
        "wifi_password",
        "broker_host",
        "host",
        "hostname",
        "broker",
        "email",
        "authorization",
        "access_token",
        "refresh_token",
    }
)


def _looks_like_secret_b64(token: str) -> bool:
    """Return True when a long token looks like an encoded secret/key/JWT."""
    if token.isdigit():
        return False
    # Avoid redacting snake_case identifiers or plain lowercase/uppercase words
    if "_" in token and token.replace("_", "").isalpha():
        return False
    if token.isalpha():
        return False
    has_upper = any(c.isupper() for c in token)
    has_lower = any(c.islower() for c in token)
    has_digit = any(c.isdigit() for c in token)
    has_b64_sym = any(c in "+/=" for c in token)
    return (has_upper and has_lower and has_digit) or (has_b64_sym and (has_digit or has_upper))


class Redactor:
    """Replaces private details with stable placeholders so logs remain readable."""

    def __init__(
        self,
        names: Mapping[str, str] | Iterable[str] | None = None,
        serials: Mapping[str, str] | Iterable[str] | None = None,
        macs: Mapping[str, str] | Iterable[str] | None = None,
    ) -> None:
        self._serials: dict[str, str] = {}
        self._serial_seq = 0
        if isinstance(serials, Mapping):
            for raw, label in serials.items():
                if raw:
                    self._serials[str(raw).strip().upper()] = label
        elif serials is not None:
            for raw in serials:
                if raw:
                    self._serial_placeholder(str(raw))

        self._macs: dict[str, str] = {}
        self._mac_seq = 0
        if isinstance(macs, Mapping):
            for raw, label in macs.items():
                norm = normalize_mac(str(raw))
                if norm:
                    self._macs[norm] = label
        elif macs is not None:
            for raw in macs:
                if raw:
                    self._mac_placeholder(str(raw))

        raw_names: dict[str, str] = {}
        if isinstance(names, Mapping):
            for raw, label in names.items():
                cleaned = str(raw or "").strip()
                if len(cleaned) >= 3 and cleaned.lower() not in _PLAIN_WORDS:
                    raw_names[cleaned.lower()] = label
        elif names is not None:
            for raw in names:
                cleaned = str(raw or "").strip()
                if len(cleaned) >= 3 and cleaned.lower() not in _PLAIN_WORDS:
                    raw_names[cleaned.lower()] = "[redacted]"

        self._names = raw_names
        longest_first = sorted(self._names, key=len, reverse=True)
        self._name_re = (
            re.compile(
                "|".join(rf"(?<!\w){re.escape(name)}(?!\w)" for name in longest_first),
                re.IGNORECASE,
            )
            if longest_first
            else None
        )

    def _serial_placeholder(self, raw: str) -> str:
        key = raw.strip().upper()
        if key not in self._serials:
            self._serial_seq += 1
            self._serials[key] = f"[serial {self._serial_seq}]"
        return self._serials[key]

    def _mac_placeholder(self, raw: str) -> str:
        key = normalize_mac(raw)
        if key not in self._macs:
            self._mac_seq += 1
            self._macs[key] = f"[mac {self._mac_seq}]"
        return self._macs[key]

    def _token(self, match: re.Match[str]) -> str:
        text = match.group(0)
        if match.group("uuid"):
            return text
        if match.group("serial"):
            return self._serial_placeholder(text)
        if match.group("mac"):
            return self._mac_placeholder(text)
        if match.group("ip"):
            return "[ip]"
        if match.group("hex"):
            raw_hex = text[2:] if text.lower().startswith("0x") else text
            if raw_hex.isdigit():
                return text
            if len(raw_hex) == 12 and not text.lower().startswith("0x"):
                return self._mac_placeholder(raw_hex)
            return f"[{len(raw_hex)} hex chars]"
        if match.group("b64"):
            if _looks_like_secret_b64(text):
                return "[redacted secret]"
            return text
        return text

    def __call__(self, text: str) -> str:
        if not text:
            return text
        text = _PEM_BLOCK.sub("[redacted PEM]", text)
        text = _KEYED_JSON.sub(lambda m: f'{m.group(1)}{m.group(2)}{m.group(1)}: "[removed]"', text)
        text = _KEYED_KV.sub(lambda m: f"{m.group(1)}=[removed]", text)
        text = _KEYED_YAML.sub(lambda m: f"{m.group(1)}: [removed]", text)
        if self._name_re is not None:
            text = self._name_re.sub(lambda m: self._names[m.group(0).lower()], text)
        text = _HOME_DIR.sub(r"\1[user]", text)
        text = _EMAIL.sub("[email]", text)
        return _TOKEN.sub(self._token, text)

    def redact_obj(self, value: Any) -> Any:
        """Recursively redact strings and sensitive keys in nested structures."""
        if isinstance(value, str):
            return self(value)
        if isinstance(value, Mapping):
            out: dict[str, Any] = {}
            for raw_k, raw_v in value.items():
                key_str = str(raw_k)
                safe_k = self(key_str)
                lower_k = key_str.lower()
                if lower_k in SENSITIVE_DICT_KEYS or any(
                    lower_k.endswith(suffix)
                    for suffix in ("_password", "_secret", "_token", "_key", "_pem", "_hmac")
                ):
                    out[safe_k] = "[removed]" if raw_v else raw_v
                else:
                    out[safe_k] = self.redact_obj(raw_v)
            return out
        if isinstance(value, list):
            return [self.redact_obj(item) for item in value]
        if isinstance(value, tuple):
            return [self.redact_obj(item) for item in value]
        if isinstance(value, set):
            return [self.redact_obj(item) for item in sorted(value, key=str)]
        return value


def _age(now: float, then: float | None) -> str:
    if not then:
        return "never"
    seconds = max(0, int(now - then))
    if seconds < 120:
        return f"{seconds}s ago"
    minutes = seconds // 60
    if minutes < 120:
        return f"{minutes} min ago"
    if minutes < 2880:
        return f"{minutes // 60} h ago"
    return f"{minutes // 1440} days ago"


def _field(obj: Any, *names: str, default: Any = None) -> Any:
    containers: list[Any] = [obj]
    state = obj.get("state") if isinstance(obj, Mapping) else getattr(obj, "state", None)
    if state is not None:
        containers.append(state)
    for container in containers:
        for name in names:
            if isinstance(container, Mapping):
                if name in container and container[name] is not None:
                    return container[name]
            else:
                val = getattr(container, name, None)
                if val is not None:
                    return val
    return default


def _iter_devices(devices: Mapping[str, Any] | Iterable[Any] | None) -> list[tuple[str, Any]]:
    if not devices:
        return []
    if isinstance(devices, Mapping):
        return [(str(serial), dev) for serial, dev in devices.items()]
    result: list[tuple[str, Any]] = []
    for dev in devices:
        serial = str(_field(dev, "serial", "device_id", default="") or "")
        result.append((serial, dev))
    return result


# ESPHome diagnostics that may be copied into a public report. Matching is on whole
# words of the entity id and name; anything that identifies a network or person is
# refused even when an allowed word also matches.
_DEVICE_FACT_WORDS = (
    ("reset", "reason"),
    ("uptime",),
    ("heap",),
    ("disconnect",),
    ("disconnects",),
    ("fault",),
    ("status",),
    ("mainboard",),
    ("overdue",),
    ("cycle",),
    ("hopper",),
    ("last", "restart"),
    ("loop", "time"),
)
_DEVICE_PRIVATE_WORDS = frozenset({"ip", "mac", "ssid", "bssid", "name", "dns", "address"})


@dataclass(frozen=True, slots=True)
class EsphomeDeviceFacts:
    """Diagnostics of one ESPHome device, limited to what a public report may hold."""

    model: str | None
    sw_version: str | None
    states: tuple[tuple[str, str], ...]
    private_names: tuple[str, ...]


def _is_reportable_entity(text: str) -> bool:
    words = set(re.split(r"[^a-z0-9]+", text.lower()))
    if words & _DEVICE_PRIVATE_WORDS:
        return False
    return any(words.issuperset(group) for group in _DEVICE_FACT_WORDS)


@callback
def async_esphome_device_facts(
    hass: HomeAssistant, device_id: str
) -> EsphomeDeviceFacts | None:
    """Collect report facts for an ESPHome device; None for other integrations.

    Raises LookupError when the device does not exist.
    """
    device = dr.async_get(hass).async_get(device_id)
    if device is None:
        raise LookupError(device_id)
    entries = (hass.config_entries.async_get_entry(i) for i in device.config_entries)
    if not any(entry is not None and entry.domain == "esphome" for entry in entries):
        return None

    names = tuple(name for name in (device.name, device.name_by_user) if name)
    states: list[tuple[str, str]] = []
    for item in er.async_entries_for_device(er.async_get(hass), device_id):
        if item.platform != "esphome":
            continue
        label = item.original_name or item.entity_id.partition(".")[2]
        if not _is_reportable_entity(f"{item.entity_id.partition('.')[2]} {label}"):
            continue
        if (state := hass.states.get(item.entity_id)) is None:
            continue
        unit = state.attributes.get("unit_of_measurement")
        states.append((label, f"{state.state} {unit}" if unit else state.state))
    # Child devices (sub-devices of a parent) carry no model or firmware of their own.
    full = device if isinstance(device, dr.DeviceEntry) else None
    return EsphomeDeviceFacts(
        model=full.model if full else None,
        sw_version=full.sw_version if full else None,
        states=tuple(sorted(states)),
        private_names=names,
    )


def build_support_report(
    ha_version: str,
    integration_version: str | None,
    cert_status: Mapping[str, Any] | None,
    devices: Mapping[str, Any] | Iterable[Any] | None,
    checkpoints: Mapping[str, Any] | Iterable[str] | None,
    extra_names: Mapping[str, str] | Iterable[str] | None = None,
    extra_note: str = "",
    *,
    entries: Iterable[LogEntry] | None = None,
    now: float | None = None,
    device: EsphomeDeviceFacts | None = None,
    diary: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Build a redacted GitHub issue support report payload.

    Returns a dictionary containing:
      - ``markdown``: Ready-to-paste redacted Markdown report
      - ``issue_url``: Pre-filled GitHub issue template URL
      - ``entries_included``: Count of log lines included in the report
      - ``redacted``: Always ``True``
    """
    now = time.time() if now is None else now
    version = integration_version or VERSION
    device_list = _iter_devices(devices)

    private_names: dict[str, str] = {}
    if isinstance(extra_names, Mapping):
        for raw, label in extra_names.items():
            if raw:
                private_names[str(raw)] = str(label)
    elif extra_names is not None:
        for raw in extra_names:
            if raw:
                private_names[str(raw)] = "[redacted]"

    serials: dict[str, str] = {}
    macs: dict[str, str] = {}
    for idx, (serial, dev) in enumerate(device_list, 1):
        if serial:
            serials[serial] = f"[serial {idx}]"
        dev_name = _field(dev, "name", "friendly_name")
        if dev_name:
            private_names[str(dev_name)] = f"[robot {idx}]"
        dev_mac = _field(dev, "mac", "ble_mac", "wifi_mac")
        if dev_mac:
            macs[str(dev_mac)] = f"[mac {idx}]"

    if isinstance(cert_status, Mapping):
        for host_key in ("broker_host", "hostname", "domain", "common_name"):
            host_val = cert_status.get(host_key)
            if host_val:
                private_names[str(host_val)] = "[host]"

    if device is not None:
        for name in device.private_names:
            private_names[name] = "[device name]"
    redact = Redactor(names=private_names, serials=serials, macs=macs)

    head: list[str] = [
        "### Poobots support report",
        "",
        f"- Poobots {version}, Home Assistant {ha_version}",
        f"- Generated {time.strftime('%Y-%m-%d %H:%M', time.gmtime(now))} UTC",
    ]

    if isinstance(cert_status, Mapping) and cert_status.get("mode") == "not_used":
        head.append("- TLS certificate: not used (ESPHome-only mode)")
    elif isinstance(cert_status, Mapping) and cert_status:
        cert_parts: list[str] = []
        if cert_status.get("mode"):
            cert_parts.append(f"mode {cert_status['mode']}")
        if "ready" in cert_status:
            cert_parts.append("ready" if cert_status["ready"] else "not ready")
        if cert_status.get("days_remaining") is not None:
            cert_parts.append(f"{cert_status['days_remaining']} days remaining")
        if cert_status.get("issuer"):
            cert_parts.append(f"issuer {cert_status['issuer']}")
        if cert_status.get("error"):
            cert_parts.append(f"error: {cert_status['error']}")
        head.append(f"- TLS certificate: {', '.join(cert_parts) if cert_parts else 'configured'}")
    else:
        head.append("- TLS certificate: not configured")

    head.append(f"- Robots tracked: {len(device_list)}")
    for idx, (serial, dev) in enumerate(device_list, 1):
        label = serials.get(serial, f"[serial {idx}]") if serial else f"robot {idx}"
        facts: list[str] = []
        mode = _field(dev, "mode")
        if mode:
            facts.append(f"mode {mode}")
        reachable = _field(dev, "reachable", "connected")
        if reachable is not None:
            facts.append("online" if reachable else "offline")
        status = _field(dev, "status", "robot_status")
        if status:
            facts.append(f"status {status}")
        esp_fw = _field(dev, "esp_firmware", "esp_version", "firmware_version")
        if esp_fw:
            facts.append(f"ESP {esp_fw}")
        mb_fw = _field(dev, "mainboard_firmware", "mainboard_version", "pic_version", "stm32_version")
        if mb_fw:
            facts.append(f"MB {mb_fw}")
        rssi = _field(dev, "wifi_rssi", "rssi", "wifi_signal")
        if rssi is not None:
            facts.append(f"RSSI {rssi} dBm")
        last_seen = _field(dev, "last_seen")
        if last_seen is not None:
            facts.append(f"last seen {_age(now, float(last_seen))}")
        head.append(f"  - {label}: {', '.join(facts) if facts else 'no telemetry yet'}")

    body: list[str] = []
    if device is not None:
        body.extend(["", "#### ESPHome device", ""])
        body.append(f"- Model: {device.model or 'unknown'}")
        body.append(f"- Firmware: {device.sw_version or 'unknown'}")
        body.extend(f"- {label}: {value}" for label, value in device.states)
    if checkpoints:
        body.extend(["", "#### Onboarding checkpoints", ""])
        if isinstance(checkpoints, Mapping):
            for key, val in checkpoints.items():
                done = ("done" if val else "pending") if isinstance(val, bool) else val
                body.append(f"- {key}: {done}")
        else:
            for item in checkpoints:
                body.append(f"- {item}: done")

    for idx, box in enumerate(diary, 1):
        visits = ", ".join(f"{by} {count}" for by, count in box["visits_named_by"].items())
        body.extend(["", f"#### Litter box diary {idx}", ""])
        body.append(f"- Recogniser: {box['recogniser']}")
        body.append(f"- Camera: {'yes' if box['camera'] else 'no'}")
        if box["keeps_videos"]:
            body.append(
                f"- Videos kept: {box['videos']}, failed recordings: {box['failed_recordings']}"
            )
        body.append(f"- Failed looks in a row: {box['failed_looks_in_a_row']}")
        body.append(f"- Robot entities found: {', '.join(box['robot_entities']) or 'none'}")
        body.append(f"- Visits by who named them: {visits or 'none yet'}")
        faults = ", ".join(f"{kind} {count}" for kind, count in box["faults"].items())
        alarms = ", ".join(f"{reason} {count}" for reason, count in box["alarms"].items())
        body.append(f"- Cleans kept: {box['cleans']}, faults: {faults or 'none'}")
        if trouble := box["trouble"]:
            body.append(
                f"- Recurring fault: {trouble['kind']}, "
                f"{trouble['cleans']} of {trouble['of']} cleans"
            )
        body.append(f"- Alarms on unusual visits: {alarms or 'none'}")

    if extra_note and extra_note.strip():
        body.extend(["", "#### Additional notes", "", extra_note.strip()])

    foot = [
        "",
        "Redacted automatically before export: LR4 serial numbers, MAC and IP addresses, "
        "PEM certificates/keys, passwords/tokens/secrets, Wi-Fi SSIDs, private hostnames, "
        "emails, and custom names. BLE GATT UUIDs are kept for Bluetooth diagnostics.",
    ]

    raw_entries = list(REPORT_LOG.snapshot() if entries is None else entries)
    shown = [
        f"{time.strftime('%m-%d %H:%M:%S', time.gmtime(created))} {level} {module}: {redact(text)[:ENTRY_MAX]}"
        for created, level, module, text in raw_entries
    ][-LOG_SHOWN:]

    fixed = redact("\n".join(head + body))
    room = REPORT_MAX - len(fixed) - len(foot[1]) - 220
    while shown and sum(len(line) + 1 for line in shown) > room:
        del shown[0]

    if shown:
        log_section = [
            "",
            f"<details><summary>Log: newest {len(shown)} entries (UTC)</summary>",
            "",
            "```text",
            *shown,
            "```",
            "",
            "</details>",
        ]
    else:
        log_section = ["", "Log: no Poobots entries recorded since Home Assistant started."]

    markdown = "\n".join([fixed, *log_section, *foot]) + "\n"
    return {
        "markdown": markdown,
        "issue_url": NEW_ISSUE_URL,
        "entries_included": len(shown),
        "redacted": True,
    }
