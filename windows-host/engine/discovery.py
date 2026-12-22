"""
Local Wi-Fi / Hotspot LAN Auto-Discovery Beacon (UDP Port 8766).

Zero-cloud, zero-Bonjour-installer discovery:
  - Broadcasts compact JSON beacon packets every 1.5 seconds on UDP 8766
  - Also responds immediately to "SONORA_DISCOVER" probe packets from Android phones
  - Detects the best LAN IPv4 address (Wi-Fi / Ethernet / Mobile Hotspot) automatically
"""

from __future__ import annotations

import asyncio
import json
import socket
import platform
from typing import Callable, Dict, Any

from .protocol import DEFAULT_DISCOVERY_PORT, DEFAULT_HTTP_PORT


def get_local_lan_ips() -> list[str]:
    """Return non-loopback IPv4 addresses bound to active local interfaces (Wi-Fi/LAN/Hotspot)."""
    ips: list[str] = []

    # Primary heuristic: ask OS routing table which local IP reaches outbound networks
    for probe_target in ("192.168.1.1", "10.0.0.1", "8.8.8.8"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((probe_target, 80))
                ip = s.getsockname()[0]
                if ip and not ip.startswith("127.") and ip not in ips:
                    ips.append(ip)
        except OSError:
            pass

    # Secondary: inspect hostname addresses
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass

    if not ips:
        ips.append("127.0.0.1")
    return ips


class DiscoveryResponderProtocol(asyncio.DatagramProtocol):
    """Responds immediately when an Android client sends a UDP discovery probe."""

    def __init__(self, payload_fn: Callable[[], bytes]) -> None:
        self.payload_fn = payload_fn
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if not self.transport:
            return
        if b"SONORA_DISCOVER" in data:
            try:
                self.transport.sendto(self.payload_fn(), addr)
            except OSError:
                pass


class LanDiscoveryBeacon:
    """Broadcasts host availability over local Wi-Fi / Hotspot on UDP port 8766."""

    def __init__(
        self,
        http_port: int = DEFAULT_HTTP_PORT,
        discovery_port: int = DEFAULT_DISCOVERY_PORT,
        get_room_summary: Callable[[], Dict[str, Any]] | None = None,
    ) -> None:
        self.http_port = http_port
        self.discovery_port = discovery_port
        self.get_room_summary = get_room_summary
        self.hostname = socket.gethostname() or "Windows PC"
        self._task: asyncio.Task[None] | None = None
        self._transport: asyncio.DatagramTransport | None = None
        self._running = False

    def build_beacon_payload(self) -> bytes:
        ips = get_local_lan_ips()
        summary = self.get_room_summary() if self.get_room_summary else {}
        payload = {
            "service": "sonora-local",
            "version": 1,
            "host_name": self.hostname,
            "platform": platform.system(),
            "ip": ips[0],
            "ips": ips,
            "port": self.http_port,
            "ws_path": "/ws",
            "room_name": summary.get("room_name", "Sonora Local Studio"),
            "speaker_count": summary.get("speaker_count", 0),
            "playing": summary.get("playing", False),
        }
        return json.dumps(payload).encode("utf-8")

    async def start(self) -> None:
        self._running = True
        loop = asyncio.get_running_loop()

        # Bind UDP listener so phones probing port 8766 get an instant reply
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            try:
                sock.bind(("0.0.0.0", self.discovery_port))
            except OSError:
                # Fallback if another instance holds 8766
                sock.bind(("0.0.0.0", 0))
            self._transport, _ = await loop.create_datagram_endpoint(
                lambda: DiscoveryResponderProtocol(self.build_beacon_payload),
                sock=sock,
            )
        except OSError:
            self._transport = None

        self._task = asyncio.create_task(self._broadcast_loop())

    async def _broadcast_loop(self) -> None:
        while self._running:
            if self._transport is not None:
                payload = self.build_beacon_payload()
                # Broadcast to global LAN broadcast and per-subnet broadcast addresses
                targets = {"255.255.255.255"}
                for ip in get_local_lan_ips():
                    parts = ip.split(".")
                    if len(parts) == 4 and parts[0] != "127":
                        targets.add(f"{parts[0]}.{parts[1]}.{parts[2]}.255")
                for target in targets:
                    try:
                        self._transport.sendto(payload, (target, self.discovery_port))
                    except OSError:
                        pass
            await asyncio.sleep(1.5)

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        if self._transport:
            self._transport.close()
            self._transport = None
