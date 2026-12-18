"""In-process pure-Python TLS 1.2+ mTLS MQTT 3.1.1 broker for Litter-Robot 4.

Supports multiple LR4 units simultaneously with:
- Strict mTLS (`CERT_REQUIRED`) against Home Assistant's Poobots Local Device CA
- Peer client CN (`serial`) extraction bound to MQTT `client_id`
- Automatic `MACRO_REQUEST_STATE` (`0x02A00000`) + `MACRO_REQUEST_VERSIONS` (`0x02AE0000`)
  sync on robot connect/subscribe so HA learns firmware versions and live state immediately
- Strict `UNSAFE_WRITE_OPCODES` validation on every outbound command
- Local AWS IoT Jobs OTA publisher (`notify-next`, `$next/get/accepted`, `start-next/accepted`)
  and live job status listener (`$aws/things/<serial>/jobs/<jobId>/update`)
- Clean live TLS reload on server certificate renewal
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
import inspect
import json
import logging
import re
import socket
import ssl
import time
from typing import Any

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
    MACRO_REQUEST_STATE,
    MACRO_REQUEST_VERSIONS,
    RECONNECT_GRACE_S,
    SOCKET_CLOSE_TIMEOUT_S,
)
from .protocol import (
    MQTT_CONNECT,
    MQTT_DISCONNECT,
    MQTT_PINGREQ,
    MQTT_PUBACK,
    MQTT_PUBLISH,
    MQTT_PUBREL,
    MQTT_SUBSCRIBE,
    MQTT_UNSUBSCRIBE,
    RobotState,
    apply_lr4_activity_payload,
    apply_lr4_state_payload,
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
_MAX_CLIENT_IDLE_TIMEOUT_S = 300.0
_JOB_UPDATE_RE = re.compile(r"^\$aws/things/([^/]+)/jobs/([^/]+)/update$")
_TERMINAL_JOB_STATUSES = frozenset({"SUCCEEDED", "FAILED", "REJECTED", "CANCELED", "TIMED_OUT"})

StateListener = Callable[["PoobotsDevice"], Any]
JobListener = Callable[[str, str, dict[str, Any]], Any]


@dataclass
class PoobotsDevice:
    """Live connection and decoded state for one Litter-Robot 4 unit."""

    serial: str
    peer_ip: str = ""
    client_cn: str = ""
    connected: bool = False
    last_seen: float = 0.0
    link_lost_at: float | None = None
    state: RobotState = field(default_factory=RobotState)
    last_job_status: dict[str, Any] | None = None
    writer: asyncio.StreamWriter | None = None
    write_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    subscriptions: set[str] = field(default_factory=set)
    next_packet_id: int = 1
    pending_ota_job: dict[str, Any] | None = None
    initial_sync_sent: bool = False

    def __post_init__(self) -> None:
        if self.serial and not self.state.serial:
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


def _extract_peer_cn(ssl_obj: Any) -> str:
    """Extract the client certificate Common Name (`serial`) from an SSLObject."""
    if ssl_obj is None:
        return ""
    try:
        cert = ssl_obj.getpeercert()
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(cert, dict):
        return ""
    for rdn in cert.get("subject", ()):
        for key, val in rdn:
            if key == "commonName":
                return str(val).strip()
    return ""


def _configure_client_socket(raw_sock: Any) -> None:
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
        try:
            raw_sock.setsockopt(level, opt, val)
        except OSError:
            pass


def _topic_matches_filter(topic_filter: str, topic: str) -> bool:
    """Match an MQTT topic against a subscription filter (`+` and `#` wildcards)."""
    if topic_filter == "#" or topic_filter == topic:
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
    if topic_filter in ("#", f"prod/LR4/{serial}/#", f"$aws/things/{serial}/#"):
        return True
    if topic_filter.startswith(f"prod/LR4/{serial}/"):
        return True
    if topic_filter.startswith(f"$aws/things/{serial}/"):
        return True
    return False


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
        self._server: asyncio.AbstractServer | None = None
        self._active_tasks: set[asyncio.Task[Any]] = set()
        self._grace_timers: dict[str, asyncio.TimerHandle] = {}
        self._state_listeners: list[StateListener] = []
        self._device_listeners: list[StateListener] = []
        self._job_listeners: list[JobListener] = []

    @property
    def is_running(self) -> bool:
        return self._server is not None

    def add_state_listener(self, callback: StateListener) -> Callable[[], None]:
        """Register a listener invoked whenever a robot's state or link status changes."""
        self._state_listeners.append(callback)

        def _remove() -> None:
            if callback in self._state_listeners:
                self._state_listeners.remove(callback)

        return _remove

    def add_device_listener(self, callback: StateListener) -> Callable[[], None]:
        """Register a listener invoked when a new LR4 serial connects for the first time."""
        self._device_listeners.append(callback)

        def _remove() -> None:
            if callback in self._device_listeners:
                self._device_listeners.remove(callback)

        return _remove

    def add_job_listener(self, callback: JobListener) -> Callable[[], None]:
        """Register a listener invoked on `$aws/things/<serial>/jobs/<jobId>/update`."""
        self._job_listeners.append(callback)

        def _remove() -> None:
            if callback in self._job_listeners:
                self._job_listeners.remove(callback)

        return _remove

    def register_listener(self, callback: StateListener) -> Callable[[], None]:
        """Register a combined state + new-device listener (used by HA entity platforms)."""
        u1 = self.add_state_listener(callback)
        u2 = self.add_device_listener(callback)

        def _remove() -> None:
            u1()
            u2()

        return _remove

    def seed_device(
        self,
        serial: str,
        *,
        esp_version: str | None = None,
        mainboard_version: str | None = None,
        tof_version: str | None = None,
    ) -> PoobotsDevice:
        """Pre-register a known robot serial from storage/registry on startup."""
        clean_serial = serial.strip()
        dev = self.devices.get(clean_serial)
        if dev is None:
            dev = PoobotsDevice(serial=clean_serial)
            self.devices[clean_serial] = dev
        if esp_version and not dev.state.esp_version:
            dev.state.esp_version = esp_version
        if mainboard_version and not dev.state.mainboard_version:
            dev.state.mainboard_version = mainboard_version
        if tof_version and not dev.state.tof_version:
            dev.state.tof_version = tof_version
        return dev

    async def async_start(self) -> None:
        """Start the TLS 1.2+ mTLS MQTT listener."""
        if self._server is not None:
            return
        ssl_ctx = await self._certs.async_build_mqtt_ssl_context()
        await self._async_listen(ssl_ctx)

    async def _async_listen(self, ssl_ctx: ssl.SSLContext) -> None:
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
            "Poobots mTLS MQTT broker listening on %s:%s (TLS 1.2+, strict Device CA)",
            self.bind_host,
            self.port,
        )

    async def async_reload_tls(self) -> None:
        """Restart the listener with a newly renewed server certificate.

        Builds the new SSLContext first so an invalid cert never interrupts the live broker.
        """
        ssl_ctx = await self._certs.async_build_mqtt_ssl_context()
        _LOGGER.info("Reloading Poobots mTLS MQTT broker with renewed server certificate")
        await self.async_stop()
        await self._async_listen(ssl_ctx)

    async def async_stop(self) -> None:
        """Stop the broker and cleanly close all connected robot sockets."""
        server = self._server
        self._server = None
        for handle in list(self._grace_timers.values()):
            handle.cancel()
        self._grace_timers.clear()
        if server is not None:
            server.close()
            if hasattr(server, "close_clients"):
                server.close_clients()

        writers: list[asyncio.StreamWriter] = []
        for dev in self.devices.values():
            if dev.writer is not None:
                writers.append(dev.writer)
                dev.writer = None
            if dev.connected:
                dev.connected = False
                dev.link_lost_at = time.monotonic()
                self._notify_state(dev)

        for task in list(self._active_tasks):
            task.cancel()
        if writers:
            await asyncio.gather(*(self._close_writer(w) for w in writers))
        if self._active_tasks:
            await asyncio.gather(*self._active_tasks, return_exceptions=True)
        self._active_tasks.clear()
        for handle in list(self._grace_timers.values()):
            handle.cancel()
        self._grace_timers.clear()

        if server is not None:
            try:
                await asyncio.wait_for(server.wait_closed(), timeout=2.0)
            except Exception:  # noqa: BLE001
                pass

    def _spawn_task(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._active_tasks.add(task)
        task.add_done_callback(self._active_tasks.discard)
        return task

    def _client_connected(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self._spawn_task(self._handle_client(reader, writer))

    async def _close_writer(self, writer: asyncio.StreamWriter) -> None:
        try:
            writer.close()
            await asyncio.wait_for(writer.wait_closed(), timeout=SOCKET_CLOSE_TIMEOUT_S)
        except Exception:  # noqa: BLE001
            pass

    async def _write_packet(self, dev: PoobotsDevice, packet: bytes) -> None:
        async with dev.write_lock:
            writer = dev.writer
            if writer is None or not dev.connected:
                raise ConnectionError(f"Robot {dev.serial} is not connected")
            writer.write(packet)
            await writer.drain()

    def _invoke_callback(self, callback: Callable[..., Any], *args: Any) -> None:
        try:
            res = callback(*args)
            if inspect.isawaitable(res):
                self._spawn_task(self._run_async_callback(res))
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Error in Poobots broker callback")

    async def _run_async_callback(self, coro: Any) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Error in async Poobots broker callback")

    def _notify_state(self, dev: PoobotsDevice) -> None:
        for cb in list(self._state_listeners):
            self._invoke_callback(cb, dev)

    def _notify_new_device(self, dev: PoobotsDevice) -> None:
        for cb in list(self._device_listeners):
            self._invoke_callback(cb, dev)

    def _notify_job(
        self, serial: str, job_id: str, status_payload: dict[str, Any]
    ) -> None:
        for cb in list(self._job_listeners):
            self._invoke_callback(cb, serial, job_id, status_payload)

    def _cancel_grace_timer(self, serial: str) -> None:
        handle = self._grace_timers.pop(serial, None)
        if handle is not None:
            handle.cancel()

    def _schedule_grace_expiry(self, dev: PoobotsDevice) -> None:
        self._cancel_grace_timer(dev.serial)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        def _on_grace_expired(target: PoobotsDevice = dev) -> None:
            self._grace_timers.pop(target.serial, None)
            if not target.connected and not target.reachable:
                self._notify_state(target)

        self._grace_timers[dev.serial] = loop.call_later(
            RECONNECT_GRACE_S + 0.5,
            _on_grace_expired,
        )

    def _bind_device(
        self,
        *,
        serial: str,
        writer: asyncio.StreamWriter,
        peer_ip: str,
        client_cn: str,
    ) -> PoobotsDevice:
        self._cancel_grace_timer(serial)
        is_new = serial not in self.devices
        dev = self.devices.get(serial)
        if dev is None:
            dev = PoobotsDevice(serial=serial)
            self.devices[serial] = dev

        # Cleanly close any superseded socket for this same serial
        if dev.writer is not None and dev.writer is not writer:
            self._spawn_task(self._close_writer(dev.writer))

        dev.writer = writer
        dev.peer_ip = peer_ip
        dev.client_cn = client_cn
        dev.connected = True
        dev.link_lost_at = None
        dev.last_seen = time.time()
        dev.subscriptions.clear()
        dev.initial_sync_sent = False

        _LOGGER.info(
            "LR4 %s connected from %s (cn=%s)",
            serial,
            peer_ip,
            client_cn or "<none>",
        )
        if is_new:
            self._notify_new_device(dev)
        self._notify_state(dev)
        return dev

    async def _send_initial_sync(self, dev: PoobotsDevice) -> None:
        """Request full state and firmware versions right after the robot connects/subscribes."""
        try:
            await self.async_send_commands(
                dev.serial, [MACRO_REQUEST_STATE, MACRO_REQUEST_VERSIONS]
            )
            _LOGGER.debug(
                "Sent initial state & version sync macros to LR4 %s", dev.serial
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug(
                "Initial sync for LR4 %s did not complete: %s", dev.serial, err
            )

    def _maybe_trigger_initial_sync(self, dev: PoobotsDevice) -> None:
        if dev.initial_sync_sent or not dev.connected:
            return
        dev.initial_sync_sent = True
        self._spawn_task(self._send_initial_sync(dev))

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        _configure_client_socket(writer.get_extra_info("socket"))

        peer = writer.get_extra_info("peername")
        peer_ip = peer[0] if isinstance(peer, tuple) and peer else "unknown"
        ssl_obj = writer.get_extra_info("ssl_object")
        client_cn = _extract_peer_cn(ssl_obj)

        _LOGGER.debug(
            "Accepted mTLS connection from %s (client_cn=%s)",
            peer_ip,
            client_cn or "<none>",
        )

        bound_device: PoobotsDevice | None = None
        idle_timeout = DEFAULT_CLIENT_IDLE_TIMEOUT_S
        reason = ""

        try:
            first = await read_mqtt_packet(reader, timeout_s=20.0)
            if first is None or first[0] != MQTT_CONNECT:
                _LOGGER.warning("Closing %s: expected MQTT CONNECT", peer_ip)
                return

            conn = parse_mqtt_connect(first[2])
            client_id = str(conn.get("client_id", "")).strip()
            serial = client_cn or client_id
            if not serial:
                _LOGGER.warning(
                    "Rejecting MQTT CONNECT from %s: missing client CN and client_id",
                    peer_ip,
                )
                writer.write(build_mqtt_connack(return_code=2))
                await writer.drain()
                return

            if client_cn and client_id and client_cn != client_id:
                _LOGGER.warning(
                    "Client %s presented client_id=%s differing from mTLS CN=%s; binding to CN",
                    peer_ip,
                    client_id,
                    client_cn,
                )

            keepalive = int(conn.get("keepalive", 60))
            if keepalive > 0:
                idle_timeout = min(
                    _MAX_CLIENT_IDLE_TIMEOUT_S, max(90.0, keepalive * 2.5)
                )

            bound_device = self._bind_device(
                serial=serial,
                writer=writer,
                peer_ip=peer_ip,
                client_cn=client_cn,
            )

            async with bound_device.write_lock:
                writer.write(build_mqtt_connack(0))
                await writer.drain()

            cmd_topic = LR4_CMD_TOPIC_FMT.format(serial=serial)

            while True:
                pkt = await read_mqtt_packet(reader, timeout_s=idle_timeout)
                if pkt is None:
                    break
                pkt_type, flags, body = pkt

                if pkt_type == MQTT_PINGREQ:
                    await self._write_packet(bound_device, build_mqtt_pingresp())
                    bound_device.last_seen = time.time()
                    continue

                if pkt_type == MQTT_DISCONNECT:
                    break

                if pkt_type == MQTT_PUBACK:
                    bound_device.last_seen = time.time()
                    continue

                if pkt_type == MQTT_PUBREL:
                    if len(body) >= 2:
                        pid = int.from_bytes(body[:2], "big")
                        await self._write_packet(bound_device, build_mqtt_pubcomp(pid))
                    continue

                if pkt_type == MQTT_UNSUBSCRIBE:
                    pid, topics = parse_mqtt_unsubscribe(body)
                    for t in topics:
                        bound_device.subscriptions.discard(t)
                    await self._write_packet(bound_device, build_mqtt_unsuback(pid))
                    continue

                if pkt_type == MQTT_SUBSCRIBE:
                    pid, topics = parse_mqtt_subscribe(body)
                    return_codes: list[int] = []
                    subscribed_cmd = False
                    for topic_filter, qos in topics:
                        if _subscription_allowed_for_serial(topic_filter, serial):
                            bound_device.subscriptions.add(topic_filter)
                            return_codes.append(min(qos, 1))
                            if _topic_matches_filter(topic_filter, cmd_topic):
                                subscribed_cmd = True
                        else:
                            _LOGGER.warning(
                                "LR4 %s attempted unauthorized subscribe to %s",
                                serial,
                                topic_filter,
                            )
                            return_codes.append(0x80)
                    await self._write_packet(
                        bound_device, build_mqtt_suback(pid, return_codes)
                    )
                    bound_device.last_seen = time.time()
                    if subscribed_cmd:
                        self._maybe_trigger_initial_sync(bound_device)
                    continue

                if pkt_type == MQTT_PUBLISH:
                    topic, qos, pid, payload = parse_mqtt_publish(flags, body)
                    if qos == 1 and pid is not None:
                        await self._write_packet(bound_device, build_mqtt_puback(pid))
                    elif qos == 2 and pid is not None:
                        await self._write_packet(bound_device, build_mqtt_pubrec(pid))

                    bound_device.last_seen = time.time()
                    await self._handle_publish(bound_device, topic, payload)
                    continue

        except asyncio.TimeoutError:
            reason = f"timed out after {idle_timeout:.0f}s idle"
            _LOGGER.debug(
                "LR4 %s (%s) %s",
                bound_device.serial if bound_device else "unknown",
                peer_ip,
                reason,
            )
        except asyncio.CancelledError:
            raise
        except (asyncio.IncompleteReadError, ssl.SSLError, ValueError, OSError) as err:
            reason = str(err) or type(err).__name__
            _LOGGER.debug(
                "LR4 %s (%s) disconnected: %s",
                bound_device.serial if bound_device else "unknown",
                peer_ip,
                err,
            )
        except Exception:  # noqa: BLE001
            reason = "unexpected error"
            _LOGGER.exception("Unexpected error in Poobots LR4 session from %s", peer_ip)
        finally:
            lost = bound_device or next(
                (dev for dev in self.devices.values() if dev.writer is writer), None
            )
            if lost is not None and lost.writer is writer:
                lost.writer = None
                lost.connected = False
                lost.link_lost_at = time.monotonic()
                _LOGGER.info(
                    "LR4 %s disconnected%s",
                    lost.serial,
                    f" ({reason})" if reason else "",
                )
                self._notify_state(lost)
                if self._server is not None:
                    self._schedule_grace_expiry(lost)
            await self._close_writer(writer)

    async def _handle_publish(
        self, dev: PoobotsDevice, topic: str, payload: bytes
    ) -> None:
        serial = dev.serial
        state_topic = LR4_STATE_TOPIC_FMT.format(serial=serial)
        activity_topic = LR4_ACTIVITY_TOPIC_FMT.format(serial=serial)
        jobs_get_topic = AWS_JOBS_GET_FMT.format(serial=serial)
        jobs_start_next_topic = f"$aws/things/{serial}/jobs/start-next"

        # 1. Robot polling AWS IoT Jobs ($next/get or start-next)
        if topic == jobs_get_topic:
            if dev.pending_ota_job is not None:
                await self._publish_json(
                    dev,
                    AWS_JOBS_GET_ACCEPTED_FMT.format(serial=serial),
                    dev.pending_ota_job,
                    qos=1,
                )
            else:
                await self._publish_json(
                    dev,
                    AWS_JOBS_GET_ACCEPTED_FMT.format(serial=serial),
                    {},
                    qos=0,
                )
            return

        if topic == jobs_start_next_topic:
            if dev.pending_ota_job is not None:
                exec_obj = dev.pending_ota_job.get("execution", {})
                job_doc = dict(exec_obj.get("jobDocument", {}))
                job_doc.setdefault("operation", "esp")
                reply = {
                    "execution": {
                        "jobId": exec_obj.get("jobId", ""),
                        "status": "IN_PROGRESS",
                        "jobDocument": job_doc,
                    }
                }
                await self._publish_json(
                    dev,
                    f"$aws/things/{serial}/jobs/start-next/accepted",
                    reply,
                    qos=1,
                )
            else:
                await self._publish_json(
                    dev,
                    f"$aws/things/{serial}/jobs/start-next/accepted",
                    {},
                    qos=0,
                )
            return

        # 2. Robot reporting AWS IoT Job status update
        job_match = _JOB_UPDATE_RE.match(topic)
        if job_match:
            job_serial, job_id = job_match.group(1), job_match.group(2)
            if job_serial != serial:
                _LOGGER.warning(
                    "Ignoring job update from %s for mismatched serial %s",
                    serial,
                    job_serial,
                )
                return
            try:
                status_data = json.loads(payload.decode("utf-8")) if payload else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                status_data = {"raw": payload.decode("utf-8", errors="replace")}
            if not isinstance(status_data, dict):
                status_data = {"value": status_data}

            record: dict[str, Any] = {
                "job_id": job_id,
                "status": str(status_data.get("status", "")),
                "status_details": status_data.get("statusDetails"),
                "timestamp": time.time(),
                "payload": status_data,
            }
            dev.last_job_status = record
            if record["status"].upper() in _TERMINAL_JOB_STATUSES:
                dev.pending_ota_job = None

            _LOGGER.info(
                "LR4 %s OTA job %s status: %s",
                serial,
                job_id,
                record["status"] or "<unknown>",
            )
            # Acknowledge job update per AWS IoT Jobs contract
            await self._publish_json(
                dev,
                f"$aws/things/{serial}/jobs/{job_id}/update/accepted",
                {},
                qos=0,
            )
            self._notify_job(serial, job_id, record)
            return

        # 3. Robot /state or /activity telemetry
        if topic not in (state_topic, activity_topic):
            _LOGGER.debug("Ignoring unrecognized topic %s from LR4 %s", topic, serial)
            return

        try:
            data = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            _LOGGER.debug("Ignoring non-JSON payload on %s from %s", topic, serial)
            return
        if not isinstance(data, dict):
            return

        if topic == state_topic:
            apply_lr4_state_payload(dev.state, data)
        else:
            apply_lr4_activity_payload(dev.state, data)

        self._notify_state(dev)

    async def _publish_json(
        self,
        dev: PoobotsDevice,
        topic: str,
        body: dict[str, Any],
        *,
        qos: int = 1,
    ) -> None:
        raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
        pid = dev.alloc_packet_id() if qos > 0 else None
        pkt = build_mqtt_publish(topic, raw, qos=qos, packet_id=pid)
        await self._write_packet(dev, pkt)

    async def async_send_commands(self, serial: str, commands: list[str]) -> None:
        """Validate every command against `UNSAFE_WRITE_OPCODES` and publish to robot."""
        # Always validate commands first so unsafe opcodes fail loudly even if offline
        payload = build_command_payload(serial, commands)

        dev = self.devices.get(serial)
        if dev is None or not dev.connected or dev.writer is None:
            raise ConnectionError(f"Litter-Robot 4 {serial} is not connected")

        topic = LR4_CMD_TOPIC_FMT.format(serial=serial)
        pid = dev.alloc_packet_id()
        pkt = build_mqtt_publish(topic, payload, qos=1, packet_id=pid)
        await self._write_packet(dev, pkt)

    async def async_publish_ota_job(
        self, serial: str, job_id: str, firmware_url: str
    ) -> None:
        """Publish an AWS IoT Jobs OTA document to trigger stock `ESP 1.4.4` HTTPS OTA.

        Publishes to both `$aws/things/<serial>/jobs/notify-next` and
        `$aws/things/<serial>/jobs/$next/get/accepted`, and caches the job so any
        follow-up `$next/get` or `start-next` poll from the robot receives it immediately.
        """
        clean_serial = serial.strip()
        clean_job_id = job_id.strip()
        clean_url = firmware_url.strip()
        if not clean_serial or not clean_job_id:
            raise ValueError("serial and job_id are required for OTA job publication")
        if not clean_url.startswith("https://"):
            raise ValueError("Stock ESP 1.4.4 OTA requires an https:// firmware URL")

        dev = self.devices.get(clean_serial)
        if dev is None or not dev.connected or dev.writer is None:
            raise ConnectionError(f"Litter-Robot 4 {clean_serial} is not connected")

        job_document: dict[str, Any] = {
            "execution": {
                "jobId": clean_job_id,
                "status": "QUEUED",
                "jobDocument": {
                    "firmware": clean_url,
                },
            }
        }
        dev.pending_ota_job = job_document

        await self._publish_json(
            dev,
            AWS_JOBS_NOTIFY_NEXT_FMT.format(serial=clean_serial),
            job_document,
            qos=1,
        )
        await self._publish_json(
            dev,
            AWS_JOBS_GET_ACCEPTED_FMT.format(serial=clean_serial),
            job_document,
            qos=1,
        )
        _LOGGER.info(
            "Published AWS IoT OTA job %s for LR4 %s (%s)",
            clean_job_id,
            clean_serial,
            clean_url,
        )
