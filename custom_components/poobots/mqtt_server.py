"""In-process pure-Python TLS 1.2+ mTLS MQTT 3.1.1 broker for Litter-Robot 4.

- Strict mTLS (`CERT_REQUIRED`) against the Poobots Local Device CA; the client
  certificate's CN is the robot's identity, whatever `client_id` it sends.
- A second connection for the same serial takes over and the first is dropped.
- A robot may subscribe only to its own topics; nothing is forwarded between robots.
- Every outbound command passes the allowlist in `protocol`.
- Local AWS IoT Jobs publisher and job status listener for the Stage 1 OTA.
- Renewing the server certificate swaps the listener without dropping sessions.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Sequence
import contextlib
from dataclasses import dataclass, field
import json
import logging
import re
import socket
import ssl
import time
from typing import TypedDict

from .certs import PoobotsCertStore
from .const import (
    AWS_JOBS_GET_ACCEPTED_FMT,
    AWS_JOBS_GET_FMT,
    AWS_JOBS_NOTIFY_NEXT_FMT,
    DEFAULT_CLIENT_IDLE_TIMEOUT_S,
    DEFAULT_HANDSHAKE_TIMEOUT_S,
    DEFAULT_MQTT_PORT,
    LR4_ACTIVITY_TOPIC_FMT,
    LR4_CMD_TOPIC_FMT,
    LR4_STATE_TOPIC_FMT,
    RECONNECT_GRACE_S,
    REFRESH_COMMANDS,
    SOCKET_CLOSE_TIMEOUT_S,
)
from .protocol import (
    MQTT_CONNECT,
    MQTT_DISCONNECT,
    MQTT_PINGREQ,
    MQTT_PUBLISH,
    MQTT_PUBREL,
    MQTT_SUBSCRIBE,
    MQTT_UNSUBSCRIBE,
    JsonDict,
    RobotState,
    apply_lr4_payload,
    build_command_payload,
    build_mqtt_connack,
    build_mqtt_pingresp,
    build_mqtt_puback,
    build_mqtt_pubcomp,
    build_mqtt_publish,
    build_mqtt_pubrec,
    build_mqtt_suback,
    build_mqtt_unsuback,
    parse_mqtt_connect,
    parse_mqtt_publish,
    parse_mqtt_subscribe,
    parse_mqtt_unsubscribe,
    read_mqtt_packet,
)

_LOGGER = logging.getLogger(__name__)
_CONNECT_TIMEOUT_S = 20.0
_MAX_CLIENT_IDLE_TIMEOUT_S = 300.0
_WRITE_TIMEOUT_S = 10.0
_MAX_SESSIONS = 16
_MAX_SUBSCRIPTIONS = 32
_JOB_UPDATE_RE = re.compile(r"^\$aws/things/([^/]+)/jobs/([^/]{1,128})/update$")
_TERMINAL_JOB_STATUSES = frozenset({"SUCCEEDED", "FAILED", "REJECTED", "CANCELED", "TIMED_OUT"})


class JobStatus(TypedDict):
    """Last AWS IoT Jobs status reported by a robot."""

    job_id: str
    status: str
    status_details: object
    timestamp: float


type StateListener = Callable[["PoobotsDevice"], None]
type JobListener = Callable[[str, str, JobStatus], None]


def robot_tag(serial: str) -> str:
    """Label a robot in logs without writing its full serial."""
    return f"LR4 …{serial[-4:]}"


@dataclass(eq=False)
class _Session:
    """One live connection; writes to a superseded or stuck peer never block others."""

    writer: asyncio.StreamWriter
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def send(self, packet: bytes) -> None:
        async with self.lock:
            if self.writer.is_closing():
                raise ConnectionError("Robot connection is closing")
            self.writer.write(packet)
            try:
                await asyncio.wait_for(self.writer.drain(), timeout=_WRITE_TIMEOUT_S)
            except TimeoutError:
                self.writer.transport.abort()
                raise ConnectionError("Robot stopped reading; connection dropped") from None


@dataclass
class PoobotsDevice:
    """Live connection and decoded state for one Litter-Robot 4 unit."""

    serial: str
    peer_ip: str = ""
    connected: bool = False
    last_seen: float = 0.0
    link_lost_at: float | None = None
    state: RobotState = field(default_factory=RobotState)
    last_job_status: JobStatus | None = None
    session: _Session | None = None
    subscriptions: set[str] = field(default_factory=set)
    next_packet_id: int = 1
    pending_ota_job: JsonDict | None = None
    initial_sync_sent: bool = False
    unavailable_logged: bool = False

    def __post_init__(self) -> None:
        if not self.state.serial:
            self.state.serial = self.serial

    @property
    def reachable(self) -> bool:
        """Connected, or disconnected within `RECONNECT_GRACE_S` (90 s)."""
        if self.connected:
            return True
        return (
            self.link_lost_at is not None
            and (time.monotonic() - self.link_lost_at) < RECONNECT_GRACE_S
        )

    def alloc_packet_id(self) -> int:
        pid = self.next_packet_id
        self.next_packet_id = (pid % 65535) + 1
        return pid


def _extract_peer_cn(ssl_obj: ssl.SSLObject | None) -> str:
    """Extract the client certificate Common Name (`serial`) from an SSLObject."""
    if ssl_obj is None:
        return ""
    cert = ssl_obj.getpeercert()
    if not cert:
        return ""
    for rdn in cert.get("subject", ()):
        if isinstance(rdn, tuple):
            for pair in rdn:
                if len(pair) == 2 and pair[0] == "commonName":
                    return str(pair[1]).strip()
    return ""


def _configure_client_socket(raw_sock: socket.socket | None) -> None:
    """Enable TCP_NODELAY and OS TCP keepalive for fast dead-peer detection."""
    if raw_sock is None:
        return
    for level, opt, val in (
        (socket.IPPROTO_TCP, socket.TCP_NODELAY, 1),
        (socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1),
        (socket.IPPROTO_TCP, getattr(socket, "TCP_KEEPIDLE", None), 30),
        (socket.IPPROTO_TCP, getattr(socket, "TCP_KEEPINTVL", None), 10),
        (socket.IPPROTO_TCP, getattr(socket, "TCP_KEEPCNT", None), 3),
        (socket.IPPROTO_TCP, getattr(socket, "TCP_USER_TIMEOUT", None), 15000),
    ):
        if opt is None:
            continue
        with contextlib.suppress(OSError):
            raw_sock.setsockopt(level, opt, val)


def _topic_matches_filter(topic_filter: str, topic: str) -> bool:
    """Match an MQTT topic against a subscription filter (`+` and `#` wildcards)."""
    if topic_filter == topic:
        return True
    f_parts = topic_filter.split("/")
    t_parts = topic.split("/")
    for idx, f_part in enumerate(f_parts):
        if f_part == "#":
            return True
        if idx >= len(t_parts):
            return False
        if f_part != "+" and f_part != t_parts[idx]:
            return False
    return len(f_parts) == len(t_parts)


def _subscription_allowed_for_serial(topic_filter: str, serial: str) -> bool:
    """Ensure an authenticated LR4 unit only subscribes to its own topics."""
    return topic_filter.startswith((f"prod/LR4/{serial}/", f"$aws/things/{serial}/"))


async def _close_writer(writer: asyncio.StreamWriter) -> None:
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), timeout=SOCKET_CLOSE_TIMEOUT_S)
    except TimeoutError:
        writer.transport.abort()
    except OSError:  # includes ssl.SSLError: the peer is already gone
        pass


class PoobotsMqttBroker:
    """Pure-Python multi-device TLS 1.2+ mTLS MQTT 3.1.1 broker for LR4 units."""

    def __init__(
        self,
        cert_store: PoobotsCertStore,
        *,
        bind_host: str = "0.0.0.0",
        port: int = DEFAULT_MQTT_PORT,
    ) -> None:
        self._certs = cert_store
        self.bind_host = bind_host
        self.port = port
        self.devices: dict[str, PoobotsDevice] = {}
        self._server: asyncio.Server | None = None
        self._stopped = True
        self._tasks: set[asyncio.Task[None]] = set()
        self._writers: set[asyncio.StreamWriter] = set()
        self._grace_timers: dict[str, asyncio.TimerHandle] = {}
        self._state_listeners: list[StateListener] = []
        self._job_listeners: list[JobListener] = []

    @property
    def is_running(self) -> bool:
        return self._server is not None

    def register_listener(self, callback: StateListener) -> Callable[[], None]:
        """Call `callback` on every state or link change, including new robots."""
        self._state_listeners.append(callback)

        def _remove() -> None:
            if callback in self._state_listeners:
                self._state_listeners.remove(callback)

        return _remove

    def add_job_listener(self, callback: JobListener) -> Callable[[], None]:
        """Register a listener invoked on `$aws/things/<serial>/jobs/<jobId>/update`."""
        self._job_listeners.append(callback)

        def _remove() -> None:
            if callback in self._job_listeners:
                self._job_listeners.remove(callback)

        return _remove

    def seed_device(
        self,
        serial: str,
        *,
        esp_version: str | None = None,
        mainboard_version: str | None = None,
    ) -> PoobotsDevice:
        """Pre-register a known robot serial from storage on startup."""
        clean_serial = serial.strip()
        dev = self.devices.get(clean_serial)
        if dev is None:
            dev = self.devices[clean_serial] = PoobotsDevice(serial=clean_serial)
        if esp_version and not dev.state.esp_version:
            dev.state.esp_version = esp_version
        if mainboard_version and not dev.state.mainboard_version:
            dev.state.mainboard_version = mainboard_version
        return dev

    def forget_device(self, serial: str) -> None:
        """Drop a robot that is not connected."""
        dev = self.devices.get(serial)
        if dev is not None and not dev.connected:
            self._cancel_grace_timer(serial)
            del self.devices[serial]

    async def async_start(self) -> None:
        """Start the TLS 1.2+ mTLS MQTT listener."""
        if self._server is None:
            await self._async_listen(await self._certs.async_build_mqtt_ssl_context())

    async def _async_listen(self, ssl_ctx: ssl.SSLContext) -> None:
        self._stopped = False
        self._server = await asyncio.start_server(
            self._client_connected,
            host=self.bind_host,
            port=self.port,
            ssl=ssl_ctx,
            ssl_handshake_timeout=DEFAULT_HANDSHAKE_TIMEOUT_S,
            ssl_shutdown_timeout=SOCKET_CLOSE_TIMEOUT_S,
            reuse_address=True,
        )
        if self._server.sockets:
            self.port = int(self._server.sockets[0].getsockname()[1])
        _LOGGER.info(
            "Poobots mTLS MQTT broker listening on port %s (TLS 1.2+, strict Device CA)",
            self.port,
        )

    async def async_reload_tls(self) -> None:
        """Listen with a renewed server certificate, keeping live sessions (and OTA)."""
        ssl_ctx = await self._certs.async_build_mqtt_ssl_context()
        if self._server is not None:
            # Closes the listening socket only; established sessions continue.
            self._server.close()
            self._server = None
        _LOGGER.info("Reloading Poobots mTLS MQTT broker with renewed server certificate")
        await self._async_listen(ssl_ctx)

    async def async_stop(self) -> None:
        """Stop listening, drop every session and leave no task or timer behind."""
        self._stopped = True
        if self._server is not None:
            self._server.close()
            self._server = None
        for handle in self._grace_timers.values():
            handle.cancel()
        self._grace_timers.clear()

        for dev in self.devices.values():
            was_reachable = dev.reachable
            dev.session = None
            dev.connected = False
            dev.link_lost_at = None
            if was_reachable:
                self._notify_state(dev)

        await asyncio.gather(*(_close_writer(writer) for writer in list(self._writers)))
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    def _spawn_task(self, coro: Coroutine[object, object, None]) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _client_connected(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        if self._stopped or len(self._writers) >= _MAX_SESSIONS:
            writer.transport.abort()
            return
        self._writers.add(writer)
        self._spawn_task(self._handle_client(reader, writer))

    def _notify_state(self, dev: PoobotsDevice) -> None:
        for callback in list(self._state_listeners):
            try:
                callback(dev)
            except Exception:  # one listener must not end a robot session
                _LOGGER.exception("Error in Poobots broker listener")

    def _notify_job(self, serial: str, job_id: str, status: JobStatus) -> None:
        for callback in list(self._job_listeners):
            try:
                callback(serial, job_id, status)
            except Exception:  # one listener must not end a robot session
                _LOGGER.exception("Error in Poobots broker job listener")

    def _cancel_grace_timer(self, serial: str) -> None:
        handle = self._grace_timers.pop(serial, None)
        if handle is not None:
            handle.cancel()

    def _schedule_grace_expiry(self, dev: PoobotsDevice) -> None:
        self._cancel_grace_timer(dev.serial)
        self._grace_timers[dev.serial] = asyncio.get_running_loop().call_later(
            RECONNECT_GRACE_S + 0.5, self._grace_expired, dev
        )

    def _grace_expired(self, dev: PoobotsDevice) -> None:
        self._grace_timers.pop(dev.serial, None)
        if dev.connected:
            return
        dev.link_lost_at = None
        dev.unavailable_logged = True
        _LOGGER.info("%s is unavailable", robot_tag(dev.serial))
        self._notify_state(dev)

    def _bind_device(self, serial: str, session: _Session, peer_ip: str) -> PoobotsDevice:
        self._cancel_grace_timer(serial)
        dev = self.devices.get(serial)
        if dev is None:
            dev = self.devices[serial] = PoobotsDevice(serial=serial)

        # A robot has one session: the newest wins and the old socket is cut at once.
        if dev.session is not None:
            dev.session.writer.transport.abort()

        dev.session = session
        dev.peer_ip = peer_ip
        dev.connected = True
        dev.link_lost_at = None
        dev.last_seen = time.time()
        dev.subscriptions.clear()
        dev.initial_sync_sent = False

        if dev.unavailable_logged:
            dev.unavailable_logged = False
            _LOGGER.info("%s is available again", robot_tag(serial))
        else:
            _LOGGER.debug("%s connected", robot_tag(serial))
        self._notify_state(dev)
        return dev

    async def _send_initial_sync(self, dev: PoobotsDevice) -> None:
        """Request full state and versions right after the robot subscribes."""
        try:
            await self.async_send_commands(dev.serial, REFRESH_COMMANDS)
        except OSError as err:
            _LOGGER.debug("Initial sync for %s did not complete: %s", robot_tag(dev.serial), err)

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        _configure_client_socket(writer.get_extra_info("socket"))
        peer = writer.get_extra_info("peername")
        peer_ip = str(peer[0]) if isinstance(peer, tuple) and peer else "unknown"
        serial = _extract_peer_cn(writer.get_extra_info("ssl_object"))

        session = _Session(writer)
        dev: PoobotsDevice | None = None
        reason = ""
        try:
            first = await read_mqtt_packet(reader, timeout_s=_CONNECT_TIMEOUT_S)
            if first is None or first[0] != MQTT_CONNECT:
                _LOGGER.warning("Closing a robot connection that did not start with CONNECT")
                return
            connect = parse_mqtt_connect(first[2])
            if not serial:
                _LOGGER.warning("Rejecting a client certificate without a common name")
                await session.send(build_mqtt_connack(return_code=5))
                return
            keepalive = connect["keepalive"]
            idle_timeout = DEFAULT_CLIENT_IDLE_TIMEOUT_S
            if keepalive > 0:
                idle_timeout = min(_MAX_CLIENT_IDLE_TIMEOUT_S, max(90.0, keepalive * 2.5))

            # Accept before the robot shows as connected, so no command can precede it.
            await session.send(build_mqtt_connack(0))
            dev = self._bind_device(serial, session, peer_ip)

            while True:
                packet = await read_mqtt_packet(reader, timeout_s=idle_timeout)
                if packet is None or dev.session is not session:
                    break
                pkt_type, flags, body = packet
                if pkt_type == MQTT_DISCONNECT:
                    break
                dev.last_seen = time.time()
                await self._handle_packet(dev, session, pkt_type, flags, body)
        except TimeoutError:
            reason = "timed out"
        except (asyncio.IncompleteReadError, ValueError, OSError) as err:
            reason = type(err).__name__
        except Exception:  # a session task is a boundary: log and drop the robot
            reason = "unexpected error"
            _LOGGER.exception("Unexpected error in a Poobots LR4 session")
        finally:
            if dev is not None and dev.session is session:
                dev.session = None
                dev.connected = False
                dev.link_lost_at = time.monotonic()
                _LOGGER.debug("%s disconnected %s", robot_tag(dev.serial), reason)
                self._notify_state(dev)
                if not self._stopped:
                    self._schedule_grace_expiry(dev)
            try:
                await _close_writer(writer)
            finally:
                self._writers.discard(writer)

    async def _handle_packet(
        self, dev: PoobotsDevice, session: _Session, pkt_type: int, flags: int, body: bytes
    ) -> None:
        if pkt_type == MQTT_PINGREQ:
            await session.send(build_mqtt_pingresp())
        elif pkt_type == MQTT_PUBREL:
            if len(body) >= 2:
                await session.send(build_mqtt_pubcomp(int.from_bytes(body[:2], "big")))
        elif pkt_type == MQTT_UNSUBSCRIBE:
            pid, topics = parse_mqtt_unsubscribe(body)
            dev.subscriptions.difference_update(topics)
            await session.send(build_mqtt_unsuback(pid))
        elif pkt_type == MQTT_SUBSCRIBE:
            await self._handle_subscribe(dev, session, body)
        elif pkt_type == MQTT_PUBLISH:
            topic, qos, packet_id, payload = parse_mqtt_publish(flags, body)
            if packet_id is not None:
                ack = build_mqtt_puback if qos == 1 else build_mqtt_pubrec
                await session.send(ack(packet_id))
            await self._handle_publish(dev, topic, payload)

    async def _handle_subscribe(
        self, dev: PoobotsDevice, session: _Session, body: bytes
    ) -> None:
        pid, topics = parse_mqtt_subscribe(body)
        command_topic = LR4_CMD_TOPIC_FMT.format(serial=dev.serial)
        codes: list[int] = []
        wants_commands = False
        for topic_filter, qos in topics:
            full = (
                topic_filter not in dev.subscriptions
                and len(dev.subscriptions) >= _MAX_SUBSCRIPTIONS
            )
            if full or not _subscription_allowed_for_serial(topic_filter, dev.serial):
                _LOGGER.warning("%s was refused a subscription", robot_tag(dev.serial))
                codes.append(0x80)
                continue
            dev.subscriptions.add(topic_filter)
            codes.append(min(qos, 1))
            wants_commands = wants_commands or _topic_matches_filter(topic_filter, command_topic)
        await session.send(build_mqtt_suback(pid, codes))
        if wants_commands and not dev.initial_sync_sent:
            dev.initial_sync_sent = True
            self._spawn_task(self._send_initial_sync(dev))

    async def _handle_publish(self, dev: PoobotsDevice, topic: str, payload: bytes) -> None:
        serial = dev.serial
        things = f"$aws/things/{serial}/jobs"

        # 1. Robot polling AWS IoT Jobs ($next/get or start-next)
        if topic == AWS_JOBS_GET_FMT.format(serial=serial):
            await self._publish_json(
                dev,
                AWS_JOBS_GET_ACCEPTED_FMT.format(serial=serial),
                dev.pending_ota_job or {},
                qos=1 if dev.pending_ota_job else 0,
            )
            return

        if topic == f"{things}/start-next":
            reply: JsonDict = {}
            execution = (dev.pending_ota_job or {}).get("execution")
            if isinstance(execution, dict):
                reply_document = dict(execution.get("jobDocument") or {})
                reply_document.setdefault("operation", "esp")
                reply = {
                    "execution": {
                        "jobId": execution.get("jobId", ""),
                        "status": "IN_PROGRESS",
                        "jobDocument": reply_document,
                    }
                }
            await self._publish_json(
                dev, f"{things}/start-next/accepted", reply, qos=1 if reply else 0
            )
            return

        # 2. Robot reporting AWS IoT Job status update
        if job := _JOB_UPDATE_RE.match(topic):
            job_serial, job_id = job.groups()
            if job_serial != serial:
                _LOGGER.warning("%s reported a job for another robot", robot_tag(serial))
                return
            report = _json_object(payload)
            record = JobStatus(
                job_id=job_id,
                status=str((report or {}).get("status", ""))[:32],
                status_details=(report or {}).get("statusDetails"),
                timestamp=time.time(),
            )
            dev.last_job_status = record
            if record["status"].upper() in _TERMINAL_JOB_STATUSES:
                dev.pending_ota_job = None
            _LOGGER.info(
                "%s OTA job status: %s", robot_tag(serial), record["status"] or "<unknown>"
            )
            await self._publish_json(dev, f"{things}/{job_id}/update/accepted", {}, qos=0)
            self._notify_job(serial, job_id, record)
            return

        # 3. Robot /state or /activity telemetry
        if topic not in (
            LR4_STATE_TOPIC_FMT.format(serial=serial),
            LR4_ACTIVITY_TOPIC_FMT.format(serial=serial),
        ):
            _LOGGER.debug("Ignoring an unrecognized topic from %s", robot_tag(serial))
            return
        data = _json_object(payload)
        if data is None:
            _LOGGER.debug("Ignoring a non-JSON payload from %s", robot_tag(serial))
            return
        apply_lr4_payload(dev.state, data)
        self._notify_state(dev)

    async def _publish_json(
        self, dev: PoobotsDevice, topic: str, body: JsonDict, *, qos: int = 1
    ) -> None:
        raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
        await self._publish(dev, topic, raw, qos=qos)

    async def _publish(
        self, dev: PoobotsDevice, topic: str, payload: bytes, *, qos: int = 1
    ) -> None:
        session = dev.session
        if session is None or not dev.connected:
            raise ConnectionError(f"{robot_tag(dev.serial)} is not connected")
        pid = dev.alloc_packet_id() if qos > 0 else None
        await session.send(build_mqtt_publish(topic, payload, qos=qos, packet_id=pid))

    async def async_send_commands(self, serial: str, commands: Sequence[str]) -> None:
        """Validate every command against the allowlist and publish to the robot."""
        # Validate first so a blocked command fails loudly even when offline.
        payload = build_command_payload(serial, commands)
        dev = self.devices.get(serial)
        if dev is None:
            raise ConnectionError(f"{robot_tag(serial)} is not connected")
        await self._publish(dev, LR4_CMD_TOPIC_FMT.format(serial=serial), payload)

    async def async_publish_ota_job(self, serial: str, job_id: str, firmware_url: str) -> None:
        """Publish an AWS IoT Jobs OTA document to trigger stock ESP 1.4.4 HTTPS OTA.

        Publishes to `notify-next` and `$next/get/accepted`, and caches the job so a
        follow-up `$next/get` or `start-next` poll receives it until it ends.
        """
        clean_serial = serial.strip()
        clean_job_id = job_id.strip()
        clean_url = firmware_url.strip()
        if not clean_serial or not clean_job_id:
            raise ValueError("serial and job_id are required for OTA job publication")
        if not clean_url.startswith("https://"):
            raise ValueError("Stock ESP 1.4.4 OTA requires an https:// firmware URL")

        dev = self.devices.get(clean_serial)
        if dev is None or not dev.connected or dev.session is None:
            raise ConnectionError(f"{robot_tag(clean_serial)} is not connected")

        document: JsonDict = {
            "execution": {
                "jobId": clean_job_id,
                "status": "QUEUED",
                "jobDocument": {"firmware": clean_url},
            }
        }
        dev.pending_ota_job = document
        for template in (AWS_JOBS_NOTIFY_NEXT_FMT, AWS_JOBS_GET_ACCEPTED_FMT):
            await self._publish_json(dev, template.format(serial=clean_serial), document)
        _LOGGER.info("Published an OTA job for %s", robot_tag(clean_serial))

    def clear_ota_job(self, serial: str) -> None:
        """Stop offering a job whose firmware server is gone."""
        if (dev := self.devices.get(serial)) is not None:
            dev.pending_ota_job = None


def _json_object(payload: bytes) -> JsonDict | None:
    """Decode a JSON object, or None for anything else (including hostile nesting)."""
    try:
        data = json.loads(payload.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None
