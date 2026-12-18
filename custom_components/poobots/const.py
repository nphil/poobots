"""Constants for the Poobots (Litter-Robot 4) Home Assistant integration."""

from __future__ import annotations

DOMAIN = "poobots"
VERSION = "0.3.2"
ISSUES_URL = "https://github.com/nphil/poobots/issues"
REPO_URL = "https://github.com/nphil/poobots"

# Bundled Lovelace card
CARD_FILENAME = "poobot-card.js"
CARD_STATIC_URL_PATH = "/poobots_static"
CARD_RESOURCE_URL = f"{CARD_STATIC_URL_PATH}/{CARD_FILENAME}?v={VERSION}"

# Certificate & domain modes (reused from Openix)
CERT_MODE_RELAY = "relay"
CERT_MODE_AWS_ACME = "aws_acme"
CERT_MODE_MANUAL = "manual"
CERT_MODE_ESPHOME_ONLY = "esphome_only"
DEFAULT_RELAY_URL = "https://poobots.15ch.uk"
DEFAULT_CERT_RENEW_BEFORE_DAYS = 15

# Config entry keys
CONF_CERT_MODE = "cert_mode"
CONF_RELAY_URL = "relay_url"
CONF_BROKER_HOST = "broker_host"
CONF_MQTT_PORT = "mqtt_port"
CONF_OTA_HTTPS_PORT = "ota_https_port"
CONF_ACME_DIRECTORY = "acme_directory"
CONF_EAB_KID = "eab_kid"
CONF_EAB_HMAC = "eab_hmac"
CONF_CERT_PEM = "cert_pem"
CONF_KEY_PEM = "key_pem"
CONF_SKIP_DNS_CHECK = "skip_dns_check"

# Network defaults
# Note: Stock LR4 firmware hardcodes MQTT TLS port 8883; configurable here for tests/proxies.
DEFAULT_MQTT_PORT = 8883
DEFAULT_OTA_HTTPS_PORT = 8443
DEFAULT_STAGE1_HTTP_PORT = 8099
DEFAULT_HANDSHAKE_TIMEOUT_S = 30.0
DEFAULT_CLIENT_IDLE_TIMEOUT_S = 180.0
RECONNECT_GRACE_S = 90.0
SOCKET_CLOSE_TIMEOUT_S = 3.0

# LR4 BLE Protocomm constants
LR4_PROV_SERVICE_UUID = "b7ee1c20-dcfd-4208-8813-14845cac5212"
LR4_ADVERTISER_NAME = "LitterRobot4"
LR4_CERT_CHUNK_BYTES = 100
LR4_SCAN_MAX_PAGE = 4

# LR4 MQTT topic templates (compiled into stock ESP 1.4.4 firmware)
LR4_CMD_TOPIC_FMT = "prod/LR4/{serial}/command"
LR4_STATE_TOPIC_FMT = "prod/LR4/{serial}/state"
LR4_ACTIVITY_TOPIC_FMT = "prod/LR4/{serial}/activity"
AWS_JOBS_NOTIFY_NEXT_FMT = "$aws/things/{serial}/jobs/notify-next"
AWS_JOBS_GET_FMT = "$aws/things/{serial}/jobs/$next/get"
AWS_JOBS_GET_ACCEPTED_FMT = "$aws/things/{serial}/jobs/$next/get/accepted"
AWS_JOBS_UPDATE_PREFIX_FMT = "$aws/things/{serial}/jobs/"

# LR4 panel action commands (register 0x01)
CMD_CLEAN_CYCLE = "0x02010201"
CMD_RESET = "0x02010401"
CMD_EMPTY_CYCLE = "0x02010801"
CMD_POWER_TOGGLE = "0x02010101"

# LR4 safe read-only macros (TT=02)
MACRO_REQUEST_STATE = "0x02A00000"
MACRO_REQUEST_RSSI = "0x02A10000"
MACRO_REQUEST_WIFI_EVENT = "0x02A70000"
MACRO_REQUEST_TOF_BURST = "0x02A90000"
MACRO_REQUEST_VERSIONS = "0x02AE0000"

# STRICT SAFETY BLOCKLIST: Never allow sending these opcodes over MQTT
UNSAFE_WRITE_OPCODES: frozenset[int] = frozenset({
    0xA3,  # Unresolved / reset-adjacent macro
    0xA4,  # Globe-motor OTA staging
    0xAC,  # Mainboard MCU flash erase/write
    0xAD,  # Hardware reset pulse
})

# LR4 writable settings registers (safe standard UART protocol)
REG_NIGHT_LIGHT_MODE = 0x18
REG_NIGHT_LIGHT_BRIGHTNESS = 0x19
REG_PANEL_BRIGHTNESS = 0x0E
REG_CLEAN_CYCLE_WAIT = 0x11
REG_CONTROL_LOCK = 0x13
REG_SLEEP_MODE = 0x14
REG_HOPPER_ENABLE = 0x0C
REG_USB_PORT_POWER = 0x38
REG_SCALE_TARE = 0x03

# STRICT ANTI-BRICK ALLOWLIST FOR OPTION B WIRELESS ESPHOME OTA
# Only hardware revisions & stock ESP versions proven on real hardware with an 8 MiB
# dual-2 MiB OTA partition table are permitted to start wireless Stage 1 OTA.
OTA_ALLOWED_SERIAL_PREFIXES: tuple[str, ...] = ("LR4S",)
OTA_ALLOWED_ESP_VERSIONS: frozenset[str] = frozenset({"1.4.4"})
OTA_REQUIRED_FLASH_SIZE_BYTES = 8 * 1024 * 1024  # 8 MiB
OTA_MIN_SLOT_SIZE_BYTES = 0x1C0000  # 1,835,008 bytes (1.75 MiB app slot)
OTA_MAX_IMAGE_SIZE_BYTES = 0x1B0000  # Leave 64 KiB margin below slot size
ESP32_IMAGE_MAGIC = 0xE9
ESP32_PART_TABLE_OFFSET = 0x8000
ESP32_PART_ENTRY_MAGIC = b"\xAA\x50"

# Resumable onboarding / migration checkpoints
CHECKPOINT_HUB_READY = "hub_ready"
CHECKPOINT_BLE_PAIRED = "ble_paired"
CHECKPOINT_MQTT_CONNECTED = "mqtt_connected"
CHECKPOINT_STAGE1_FLASHED = "stage1_flashed"
CHECKPOINT_BACKUP_VERIFIED = "backup_verified"
CHECKPOINT_STAGE2_COMPLETE = "stage2_complete"

# Operating modes
MODE_LOCAL_STOCK = "local_stock"
MODE_ESPHOME = "esphome"

# Storage keys
STORAGE_VERSION = 1
STORAGE_CERTS_KEY = f"{DOMAIN}.certs"
STORAGE_STATE_KEY = f"{DOMAIN}.state"

# Upstream ESPHome package defaults
ESPHOME_UPSTREAM_REPO = "https://codeberg.org/Joseph-DiGiovanni/esphome-litter-robot.git"
ESPHOME_UPSTREAM_REF = "LR4/2026.11.0"
