"""
Sonora Local — Windows Host Server (100% Offline Local Wi-Fi / Hotspot + Bluetooth Multi-Output).

Serves:
  - GET  /                : Studio Control Console UI
  - GET  /speaker         : Zero-install Wi-Fi Speaker Web Client (for Smart TVs, tablets, extra laptops)
  - GET  /api/info        : Local LAN IPs, join URLs, sonora:// deep link, Windows audio devices
  - GET  /api/presets     : Saved local speaker room presets (stored in ./presets.json)
  - POST /api/presets     : Save/overwrite a local speaker room preset
  - WS   /ws              : Real-time control, NTP clock sync, and binary PCM16 spatial audio stream
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
import struct
import time
import uuid
from typing import Any, Dict, Set

from aiohttp import WSMsgType, web

from engine.audio_engine import SurroundAudioEngine, is_likely_bluetooth
from engine.discovery import LanDiscoveryBeacon, get_local_lan_ips
from engine.protocol import (
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_HTTP_PORT,
    ORBIT_MODES,
    SPEAKER_ROLES,
    RoomState,
    SpeakerNode,
)

BASE_DIR = pathlib.Path(__file__).resolve().parent
UI_DIR = BASE_DIR / "ui"
PRESETS_FILE = BASE_DIR / "presets.json"


class SonoraHostServer:
    def __init__(self, port: int = DEFAULT_HTTP_PORT, discovery_port: int = DEFAULT_DISCOVERY_PORT) -> None:
        self.port = port
        self.discovery_port = discovery_port
        self.room = RoomState()
        self.controllers: Set[web.WebSocketResponse] = set()
        self.speaker_sockets: Dict[str, web.WebSocketResponse] = {}
        self.audio_engine = SurroundAudioEngine(
            room=self.room,
            on_network_frame=self._dispatch_network_frame,
            on_levels_update=self._dispatch_levels_update,
        )
        self.beacon = LanDiscoveryBeacon(
            http_port=self.port,
            discovery_port=self.discovery_port,
            get_room_summary=lambda: {
                "room_name": self.room.room_name,
                "speaker_count": len(self.room.speakers),
                "playing": self.room.playing,
            },
        )
        self._loop: asyncio.AbstractEventLoop | None = None

    def _next_default_role(self) -> str:
        """Automatically assign balanced surround roles as new speakers join."""
        order = ["front_left", "front_right", "rear_left", "rear_right", "center", "subwoofer", "side_left", "side_right"]
        used = {s.role for s in self.room.speakers.values()}
        for role in order:
            if role not in used:
                return role
        return "full"

    def _dispatch_network_frame(self, speaker_id: str, frame: bytes) -> None:
        ws = self.speaker_sockets.get(speaker_id)
        if ws is None or ws.closed or self._loop is None:
            return
        # Fire-and-forget binary send; drop if socket transport is backed up
        self._loop.create_task(self._safe_send_bytes(ws, frame))

    async def _safe_send_bytes(self, ws: web.WebSocketResponse, data: bytes) -> None:
        if not ws.closed:
            try:
                await ws.send_bytes(data)
            except Exception:
                pass

    def _dispatch_levels_update(self, levels: Dict[str, float], sx: float, sy: float, input_db: float = -60.0) -> None:
        if self._loop is None or not self.controllers:
            return
        payload = json.dumps({
            "type": "telemetry",
            "levels": levels,
            "input_db": round(input_db, 1),
            "source_x": round(sx, 4),
            "source_y": round(sy, 4),
            "server_time_ms": int(time.time() * 1000),
        })
        for ws in list(self.controllers):
            if not ws.closed:
                self._loop.create_task(self._safe_send_text(ws, payload))

    async def _safe_send_text(self, ws: web.WebSocketResponse, text: str) -> None:
        if not ws.closed:
            try:
                await ws.send_str(text)
            except Exception:
                pass

    async def broadcast_state(self) -> None:
        payload = json.dumps({"type": "state", "room": self.room.to_public_dict()})
        targets = list(self.controllers) + list(self.speaker_sockets.values())
        await asyncio.gather(*(self._safe_send_text(ws, payload) for ws in targets), return_exceptions=True)

    # ---------------- Local Presets (JSON file on PC, zero cloud) ----------------

    def _load_presets(self) -> list[Dict[str, Any]]:
        if not PRESETS_FILE.exists():
            return []
        try:
            data = json.loads(PRESETS_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save_presets(self, presets: list[Dict[str, Any]]) -> None:
        PRESETS_FILE.write_text(json.dumps(presets, indent=2), encoding="utf-8")

    # ---------------- HTTP Endpoints ----------------

    async def handle_info(self, request: web.Request) -> web.Response:
        ips = get_local_lan_ips()
        primary_ip = ips[0]
        speaker_url = f"http://{primary_ip}:{self.port}/speaker"
        android_deep_link = f"sonora://join?host={primary_ip}&port={self.port}"
        devices = self.audio_engine.list_local_audio_devices()
        return web.json_response({
            "room_name": self.room.room_name,
            "primary_ip": primary_ip,
            "ips": ips,
            "port": self.port,
            "discovery_port": self.discovery_port,
            "studio_url": f"http://{primary_ip}:{self.port}/",
            "speaker_url": speaker_url,
            "android_deep_link": android_deep_link,
            "audio_devices": devices,
        })

    async def handle_get_presets(self, request: web.Request) -> web.Response:
        return web.json_response({"presets": self._load_presets()})

    async def handle_save_preset(self, request: web.Request) -> web.Response:
        body = await request.json()
        name = str(body.get("name", "")).strip()[:60]
        if not name:
            return web.json_response({"error": "Preset name is required"}, status=400)
        preset = {
            "id": str(body.get("id") or uuid.uuid4().hex[:10]),
            "name": name,
            "saved_at": int(time.time() * 1000),
            "orbit_mode": self.room.orbit_mode,
            "orbit_speed": self.room.orbit_speed,
            "spatial_blend": self.room.spatial_blend,
            "spatial_sharpness": self.room.spatial_sharpness,
            "buffer_ms": self.room.buffer_ms,
            "speakers": [
                {
                    "name": s.name,
                    "role": s.role,
                    "x": s.x,
                    "y": s.y,
                    "volume": s.volume,
                    "delay_ms": s.delay_ms,
                    "is_bluetooth": s.is_bluetooth,
                }
                for s in self.room.speakers.values()
            ],
        }
        presets = [p for p in self._load_presets() if p.get("name") != name]
        presets.insert(0, preset)
        self._save_presets(presets[:25])
        return web.json_response({"preset": preset, "presets": presets[:25]})

    async def handle_delete_preset(self, request: web.Request) -> web.Response:
        preset_id = request.match_info["preset_id"]
        presets = [p for p in self._load_presets() if p.get("id") != preset_id]
        self._save_presets(presets)
        return web.json_response({"presets": presets})

    # ---------------- WebSocket Handler ----------------

    async def handle_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=15.0, max_msg_size=2 * 1024 * 1024)
        await ws.prepare(request)

        client_type = request.query.get("type", "controller")
        speaker_id: str | None = None

        if client_type == "controller":
            self.controllers.add(ws)
            await self._safe_send_text(ws, json.dumps({"type": "state", "room": self.room.to_public_dict()}))
        else:
            # Register as a live Wi-Fi speaker (Android native app or browser receiver)
            requested_id = request.query.get("id") or f"spk_{uuid.uuid4().hex[:8]}"
            speaker_id = requested_id
            name = request.query.get("name") or ("Android Speaker" if client_type == "android" else "Web Speaker")
            output_dev = request.query.get("output") or ("Phone Speaker" if client_type == "android" else "Browser Audio")
            is_bt = request.query.get("bt", "0") in ("1", "true", "True") or is_likely_bluetooth(output_dev)

            existing = self.room.speakers.get(speaker_id)
            if existing:
                existing.name = name
                existing.output_device = output_dev
                existing.is_bluetooth = is_bt
                existing.enabled = True
            else:
                role = self._next_default_role()
                dx, dy = SPEAKER_ROLES[role]["default_pos"]
                self.room.speakers[speaker_id] = SpeakerNode(
                    id=speaker_id,
                    name=name,
                    kind="android" if client_type == "android" else "web",
                    role=role,
                    x=dx,
                    y=dy,
                    volume=1.0,
                    delay_ms=180.0 if is_bt else 0.0,
                    output_device=output_dev,
                    is_bluetooth=is_bt,
                )

            self.speaker_sockets[speaker_id] = ws
            await self._safe_send_text(
                ws,
                json.dumps({
                    "type": "welcome",
                    "speaker_id": speaker_id,
                    "sample_rate": self.room.sample_rate,
                    "buffer_ms": self.room.buffer_ms,
                    "room": self.room.to_public_dict(),
                }),
            )
            await self.broadcast_state()

        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except json.JSONDecodeError:
                        continue
                    await self._handle_ws_message(ws, data, speaker_id)
                elif msg.type == WSMsgType.BINARY and client_type == "controller":
                    raw = msg.data
                    if len(raw) > 8 and raw[:2] == b"UP":
                        _, sr, ch, _ = struct.unpack_from(">2sIBB", raw, 0)
                        self.audio_engine.push_browser_pcm16(raw[8:], sample_rate=sr, channels=ch)
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            self.controllers.discard(ws)
            if speaker_id and self.speaker_sockets.get(speaker_id) is ws:
                self.speaker_sockets.pop(speaker_id, None)
                self.room.speakers.pop(speaker_id, None)
                await self.broadcast_state()

        return ws

    async def _handle_ws_message(
        self,
        ws: web.WebSocketResponse,
        data: Dict[str, Any],
        sender_speaker_id: str | None,
    ) -> None:
        mtype = data.get("type")

        # 1. NTP-style high-precision clock sync ping
        if mtype == "clock_ping":
            t1 = int(time.time() * 1000)
            t0 = data.get("t0", 0)
            if sender_speaker_id and sender_speaker_id in self.room.speakers:
                if "rtt_ms" in data:
                    self.room.speakers[sender_speaker_id].rtt_ms = round(float(data["rtt_ms"]), 1)
            await self._safe_send_text(
                ws,
                json.dumps({
                    "type": "clock_pong",
                    "t0": t0,
                    "t1": t1,
                    "t2": int(time.time() * 1000),
                }),
            )
            return

        # 2. Android/Web speaker reports live hardware change (e.g. Bluetooth speaker connected!)
        if mtype == "speaker_hello" and sender_speaker_id and sender_speaker_id in self.room.speakers:
            sp = self.room.speakers[sender_speaker_id]
            if "name" in data and str(data["name"]).strip():
                sp.name = str(data["name"]).strip()[:48]
            if "output_device" in data:
                sp.output_device = str(data["output_device"]).strip()[:64]
            if "is_bluetooth" in data:
                sp.is_bluetooth = bool(data["is_bluetooth"])
            if "delay_ms" in data:
                sp.delay_ms = max(-250.0, min(500.0, float(data["delay_ms"])))
            if "role" in data and data["role"] in SPEAKER_ROLES:
                sp.role = data["role"]
                sp.x, sp.y = SPEAKER_ROLES[sp.role]["default_pos"]
            await self.broadcast_state()
            return

        # 3. Room playback & spatial control updates
        if mtype == "update_room":
            if "playing" in data:
                self.room.playing = bool(data["playing"])
            if "room_name" in data:
                self.room.room_name = str(data["room_name"]).strip()[:50] or "Sonora Local Studio"
            if "orbit_mode" in data and data["orbit_mode"] in ORBIT_MODES:
                self.room.orbit_mode = data["orbit_mode"]
            if "orbit_speed" in data:
                self.room.orbit_speed = max(0.03, min(1.5, float(data["orbit_speed"])))
            if "spatial_blend" in data:
                self.room.spatial_blend = max(0.0, min(1.0, float(data["spatial_blend"])))
            if "spatial_sharpness" in data:
                self.room.spatial_sharpness = max(0.5, min(3.5, float(data["spatial_sharpness"])))
            if "master_volume" in data:
                self.room.master_volume = max(0.0, min(1.5, float(data["master_volume"])))
            if "buffer_ms" in data:
                self.room.buffer_ms = max(40, min(400, int(data["buffer_ms"])))
            if "source_x" in data and "source_y" in data:
                self.room.source_x = max(-1.0, min(1.0, float(data["source_x"])))
                self.room.source_y = max(-1.0, min(1.0, float(data["source_y"])))
            await self.broadcast_state()
            return

        # 4. Audio input source switch (Browser Tab / Local File / Windows WASAPI Loopback / Demo / Calibration)
        if mtype == "set_source":
            mode = data.get("mode", "demo_spatial")
            if mode == "wasapi_loopback":
                dev_idx = data.get("device_index")
                ok, message = self.audio_engine.open_wasapi_loopback(
                    int(dev_idx) if dev_idx is not None else None
                )
                if ok:
                    self.room.playing = True
                await self._safe_send_text(ws, json.dumps({"type": "notice", "ok": ok, "message": message}))
            elif mode == "browser_tab":
                self.audio_engine.close_wasapi_loopback()
                self.audio_engine.clear_external_audio()
                self.room.source_mode = "browser_tab"
                self.room.source_device_name = str(data.get("label") or "Browser Tab Audio (YouTube / Spotify Web)")[:64]
                self.room.playing = True
            elif mode == "local_file":
                self.audio_engine.close_wasapi_loopback()
                self.audio_engine.clear_external_audio()
                self.room.source_mode = "local_file"
                self.room.source_device_name = str(data.get("label") or "Local Audio File")[:64]
                self.room.playing = True
            elif mode == "calibration":
                self.audio_engine.close_wasapi_loopback()
                self.room.source_mode = "calibration"
                self.room.source_device_name = "Sync Calibration Pulse (1 Hz Click + Sub)"
                self.room.playing = True
            else:
                self.audio_engine.close_wasapi_loopback()
                self.room.source_mode = "demo_spatial"
                self.room.source_device_name = "Built-in Spatial Demo Synth"
                self.room.playing = True
            await self.broadcast_state()
            return

        # 5. Add or remove a local Windows audio output (Laptop speaker / Bluetooth speaker / HDMI TV)
        if mtype == "toggle_local_output":
            dev_idx = int(data["device_index"])
            sp_id = f"win_out_{dev_idx}"
            if sp_id in self.room.speakers:
                self.room.speakers.pop(sp_id)
                self.audio_engine.sync_local_output_writers()
            else:
                name = str(data.get("name", f"Windows Speaker #{dev_idx}"))[:48]
                is_bt = bool(data.get("is_bluetooth", is_likely_bluetooth(name)))
                role = self._next_default_role()
                dx, dy = SPEAKER_ROLES[role]["default_pos"]
                self.room.speakers[sp_id] = SpeakerNode(
                    id=sp_id,
                    name=name,
                    kind="windows_bluetooth" if is_bt else "windows_local",
                    role=role,
                    x=dx,
                    y=dy,
                    volume=1.0,
                    delay_ms=180.0 if is_bt else 0.0,
                    output_device=name,
                    is_bluetooth=is_bt,
                    device_index=dev_idx,
                )
                self.audio_engine.sync_local_output_writers()
                if (
                    self.room.source_mode == "wasapi_loopback"
                    and name.lower() in self.room.source_device_name.lower()
                ):
                    await self._safe_send_text(
                        ws,
                        json.dumps({
                            "type": "notice",
                            "ok": False,
                            "message": f"Tip: '{name}' is also your WASAPI loopback source—if you hear echo, mute it here or use 'Capture YouTube / Spotify Tab'.",
                        }),
                    )
            await self.broadcast_state()
            return

        # 6. Update individual speaker role, 2D position, volume, mute, solo, or Bluetooth delay offset
        if mtype == "update_speaker":
            sid = str(data.get("id", sender_speaker_id or ""))
            sp = self.room.speakers.get(sid)
            if sp is None:
                return
            if "role" in data and data["role"] in SPEAKER_ROLES:
                sp.role = data["role"]
                if data.get("snap_position", True):
                    sp.x, sp.y = SPEAKER_ROLES[sp.role]["default_pos"]
            if "x" in data:
                sp.x = max(-1.0, min(1.0, float(data["x"])))
            if "y" in data:
                sp.y = max(-1.0, min(1.0, float(data["y"])))
            if "volume" in data:
                sp.volume = max(0.0, min(1.5, float(data["volume"])))
            if "delay_ms" in data:
                sp.delay_ms = max(-250.0, min(500.0, float(data["delay_ms"])))
            if "muted" in data:
                sp.muted = bool(data["muted"])
            if "solo" in data:
                sp.solo = bool(data["solo"])
            if "name" in data and str(data["name"]).strip():
                sp.name = str(data["name"]).strip()[:48]
            await self.broadcast_state()
            return

        # 7. Trigger a musical identification ping on one speaker (or all speakers in sequence)
        if mtype == "ping_speaker":
            sid = str(data.get("id", ""))
            sp = self.room.speakers.get(sid)
            if sp is not None:
                self.audio_engine.dsp.trigger_ping(sp.id, sp.role)
            return

        if mtype == "sweep_ping_all":
            asyncio.create_task(self._sweep_ping_all())
            return

        # 8. Apply a saved preset to currently connected speakers by matching names/order
        if mtype == "apply_preset":
            preset = data.get("preset") or {}
            if "orbit_mode" in preset and preset["orbit_mode"] in ORBIT_MODES:
                self.room.orbit_mode = preset["orbit_mode"]
            if "orbit_speed" in preset:
                self.room.orbit_speed = float(preset["orbit_speed"])
            if "spatial_blend" in preset:
                self.room.spatial_blend = float(preset["spatial_blend"])
            if "spatial_sharpness" in preset:
                self.room.spatial_sharpness = float(preset["spatial_sharpness"])
            if "buffer_ms" in preset:
                self.room.buffer_ms = int(preset["buffer_ms"])

            saved_list = preset.get("speakers") or []
            by_name = {s.get("name"): s for s in saved_list if s.get("name")}
            active_list = list(self.room.speakers.values())
            for i, sp in enumerate(active_list):
                match = by_name.get(sp.name) or (saved_list[i] if i < len(saved_list) else None)
                if match:
                    if match.get("role") in SPEAKER_ROLES:
                        sp.role = match["role"]
                    sp.x = float(match.get("x", sp.x))
                    sp.y = float(match.get("y", sp.y))
                    sp.volume = float(match.get("volume", sp.volume))
                    sp.delay_ms = float(match.get("delay_ms", sp.delay_ms))
            await self.broadcast_state()
            return

    async def _sweep_ping_all(self) -> None:
        for sp in list(self.room.speakers.values()):
            self.audio_engine.dsp.trigger_ping(sp.id, sp.role)
            await asyncio.sleep(0.55)

    # ---------------- App Lifecycle ----------------

    def create_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/ws", self.handle_ws)
        app.router.add_get("/api/info", self.handle_info)
        app.router.add_get("/api/presets", self.handle_get_presets)
        app.router.add_post("/api/presets", self.handle_save_preset)
        app.router.add_delete("/api/presets/{preset_id}", self.handle_delete_preset)
        async def serve_index(_: web.Request) -> web.StreamResponse:
            return web.FileResponse(UI_DIR / "index.html")

        async def serve_speaker(_: web.Request) -> web.StreamResponse:
            return web.FileResponse(UI_DIR / "speaker.html")

        async def serve_manifest(_: web.Request) -> web.StreamResponse:
            return web.FileResponse(UI_DIR / "manifest.json")

        app.router.add_get("/speaker", serve_speaker)
        app.router.add_get("/manifest.json", serve_manifest)
        app.router.add_get("/", serve_index)
        app.router.add_static("/css", UI_DIR / "css")
        app.router.add_static("/js", UI_DIR / "js")
        app.on_startup.append(self._on_startup)
        app.on_cleanup.append(self._on_cleanup)
        return app

    async def _on_startup(self, app: web.Application) -> None:
        self._loop = asyncio.get_running_loop()
        await self.audio_engine.start()
        await self.beacon.start()
        ips = get_local_lan_ips()
        print("\n" + "=" * 62)
        print("  SONORA LOCAL — Multi-Speaker Surround Host (Zero Cloud)")
        print("=" * 62)
        print(f"  Studio Console : http://localhost:{self.port}")
        print(f"  LAN Join URL   : http://{ips[0]}:{self.port}/speaker")
        print(f"  Android App    : Auto-discovery active on UDP port {self.discovery_port}")
        print(f"  Deep Link      : sonora://join?host={ips[0]}&port={self.port}")
        print("=" * 62 + "\n", flush=True)

    async def _on_cleanup(self, app: web.Application) -> None:
        await self.beacon.stop()
        await self.audio_engine.stop()
        for ws in list(self.controllers) + list(self.speaker_sockets.values()):
            if not ws.closed:
                await ws.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Sonora Local — Windows Surround Host")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0 for LAN Wi-Fi)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", DEFAULT_HTTP_PORT)))
    parser.add_argument("--discovery-port", type=int, default=DEFAULT_DISCOVERY_PORT)
    args = parser.parse_args()

    host_server = SonoraHostServer(port=args.port, discovery_port=args.discovery_port)
    web.run_app(host_server.create_app(), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
