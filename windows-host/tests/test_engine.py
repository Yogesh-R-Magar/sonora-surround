"""
Automated unit & integration test suite for Sonora Local (DSP, binary protocol,
NTP clock sync, WebSocket audio streaming, local presets, and UDP LAN discovery).
"""

from __future__ import annotations

import asyncio
import json
import math
import socket
import struct
import sys
import unittest
from pathlib import Path

import numpy as np
from aiohttp.test_utils import AioHTTPTestCase

HOST_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOST_DIR))

from engine.discovery import LanDiscoveryBeacon
from engine.protocol import (
    DEFAULT_FRAME_SAMPLES,
    DEFAULT_SAMPLE_RATE,
    FRAME_HEADER_SIZE,
    RoomState,
    SpeakerNode,
    pack_audio_frame,
    unpack_audio_frame,
)
from engine.spatial_dsp import SpatialSurroundDSP
from server import SonoraHostServer


class TestProtocolAndDSP(unittest.TestCase):
    def test_binary_frame_codec_matches_android_parser(self) -> None:
        pcm = np.array([0, 1000, -1000, 32767, -32768], dtype="<i2").tobytes()
        raw = pack_audio_frame(seq=42, pts_ms=1734876543210, pcm16_bytes=pcm, sample_rate=48000, channels=1, flags=0)
        self.assertEqual(len(raw), FRAME_HEADER_SIZE + len(pcm))
        self.assertEqual(raw[:2], b"SN")

        # Verify exact big-endian header byte layout expected by Kotlin BinaryFrameParser.kt
        magic, seq, pts_ms, sr, ch, fl = struct.unpack(">2sIQIBB", raw[:20])
        self.assertEqual(magic, b"SN")
        self.assertEqual(seq, 42)
        self.assertEqual(pts_ms, 1734876543210)
        self.assertEqual(sr, 48000)
        self.assertEqual(ch, 1)
        self.assertEqual(fl, 0)

        decoded = unpack_audio_frame(raw)
        self.assertEqual(decoded["seq"], 42)
        self.assertEqual(decoded["pts_ms"], 1734876543210)
        self.assertEqual(decoded["pcm16"], pcm)

    def test_subwoofer_lpf_passes_bass_and_attenuates_treble(self) -> None:
        dsp = SpatialSurroundDSP(DEFAULT_SAMPLE_RATE)
        room = RoomState(playing=True, spatial_blend=0.0, master_volume=1.0)
        sub = SpeakerNode(id="sub", name="Sub", kind="android", role="subwoofer", x=0.0, y=0.5)

        t = np.arange(DEFAULT_FRAME_SAMPLES * 4, dtype=np.float32) / DEFAULT_SAMPLE_RATE
        low_wave = np.sin(2.0 * math.pi * 55.0 * t).astype(np.float32)
        high_wave = np.sin(2.0 * math.pi * 3000.0 * t).astype(np.float32)

        low_stereo = np.stack((low_wave, low_wave), axis=-1)
        high_stereo = np.stack((high_wave, high_wave), axis=-1)

        low_out, low_db = dsp.render_speaker_mono(low_stereo, room, sub, any_solo=False)
        dsp_high = SpatialSurroundDSP(DEFAULT_SAMPLE_RATE)
        high_out, high_db = dsp_high.render_speaker_mono(high_stereo, room, sub, any_solo=False)

        # 55 Hz bass should be at least 30 dB stronger than 3 kHz treble after 4th-order 110 Hz LPF
        self.assertGreater(low_db - high_db, 30.0)
        self.assertEqual(low_out.shape[0], low_stereo.shape[0])
        self.assertEqual(high_out.shape[0], high_stereo.shape[0])

    def test_front_left_right_separation_and_2d_room_map(self) -> None:
        dsp = SpatialSurroundDSP(DEFAULT_SAMPLE_RATE)
        room = RoomState(playing=True, spatial_blend=1.0, spatial_sharpness=2.0, master_volume=1.0)
        room.source_x = -0.8
        room.source_y = 0.8

        fl = SpeakerNode(id="fl", name="FL", kind="android", role="front_left", x=-0.8, y=0.8)
        rr = SpeakerNode(id="rr", name="RR", kind="android", role="rear_right", x=0.8, y=-0.8)

        gain_fl = dsp.compute_spatial_gain(room, fl)
        gain_rr = dsp.compute_spatial_gain(room, rr)
        self.assertGreater(gain_fl, 0.95)
        self.assertLess(gain_rr, 0.3)

        # Verify 8D orbit updates coordinates cleanly
        room.orbit_mode = "orbit_8d"
        sx, sy = dsp.advance_orbit(room, 0.5)
        self.assertAlmostEqual(math.hypot(sx, sy), 0.82, places=3)


class TestHostServerIntegration(AioHTTPTestCase):
    async def get_application(self):
        self.host_server = SonoraHostServer(port=0, discovery_port=0)
        return self.host_server.create_app()

    async def test_http_endpoints_and_ui_served(self) -> None:
        resp = await self.client.get("/")
        self.assertEqual(resp.status, 200)
        html = await resp.text()
        self.assertIn("SONORA LOCAL", html)

        sp_resp = await self.client.get("/speaker")
        self.assertEqual(sp_resp.status, 200)
        sp_html = await sp_resp.text()
        self.assertIn("SONORA SPEAKER", sp_html)

        info_resp = await self.client.get("/api/info")
        self.assertEqual(info_resp.status, 200)
        info = await info_resp.json()
        self.assertIn("primary_ip", info)
        self.assertIn("android_deep_link", info)
        self.assertTrue(info["android_deep_link"].startswith("sonora://join?"))

    async def test_websocket_android_join_clock_sync_and_pcm_stream(self) -> None:
        # 1. Connect controller & start demo spatial playback
        async with self.client.ws_connect("/ws?type=controller") as ctrl_ws:
            init_msg = await ctrl_ws.receive_json(timeout=3)
            self.assertEqual(init_msg["type"], "state")

            await ctrl_ws.send_json({"type": "set_source", "mode": "demo_spatial"})
            await ctrl_ws.send_json({"type": "update_room", "playing": True})

            # 2. Connect simulated Android speaker paired to a Bluetooth speaker
            async with self.client.ws_connect(
                "/ws?type=android&name=Pixel+8&output=JBL+Flip+6&bt=1"
            ) as spk_ws:
                welcome = await spk_ws.receive_json(timeout=3)
                self.assertEqual(welcome["type"], "welcome")
                spk_id = welcome["speaker_id"]

                # Verify Bluetooth speaker auto-detected +180 ms default delay
                spk_entry = next(s for s in welcome["room"]["speakers"] if s["id"] == spk_id)
                self.assertTrue(spk_entry["is_bluetooth"])
                self.assertEqual(spk_entry["delay_ms"], 180.0)

                # 3. Verify NTP clock ping/pong
                await spk_ws.send_json({"type": "clock_ping", "t0": 123456789})
                got_pong = False
                got_binary_audio = False

                for _ in range(25):
                    msg = await spk_ws.receive(timeout=3)
                    if msg.type.name == "TEXT":
                        payload = json.loads(msg.data)
                        if payload.get("type") == "clock_pong" and payload.get("t0") == 123456789:
                            got_pong = True
                    elif msg.type.name == "BINARY":
                        frame = unpack_audio_frame(msg.data)
                        self.assertEqual(frame["sample_rate"], DEFAULT_SAMPLE_RATE)
                        self.assertEqual(len(frame["pcm16"]), DEFAULT_FRAME_SAMPLES * 2)
                        got_binary_audio = True
                    if got_pong and got_binary_audio:
                        break

                self.assertTrue(got_pong, "Did not receive NTP clock_pong")
                self.assertTrue(got_binary_audio, "Did not receive binary PCM16 surround frame")

    async def test_browser_tab_pcm16_uplink_reaches_android_speaker(self) -> None:
        async with self.client.ws_connect("/ws?type=controller") as ctrl_ws:
            await ctrl_ws.receive_json(timeout=3)
            await ctrl_ws.send_json({"type": "set_source", "mode": "browser_tab", "label": "Tab: YouTube Music"})

            async with self.client.ws_connect("/ws?type=android&name=Phone+1") as spk_ws:
                welcome = await spk_ws.receive_json(timeout=3)
                self.assertEqual(welcome["type"], "welcome")

                # Stream 1024-sample stereo 440 Hz tone with "UP" uplink header (exact studio.js format)
                n = 1024
                t = np.arange(n, dtype=np.float32) / 48000.0
                tone = (np.sin(2.0 * math.pi * 440.0 * t) * 16000.0).astype("<i2")
                interleaved = np.column_stack((tone, tone)).reshape(-1).tobytes()
                header = struct.pack(">2sIBB", b"UP", 48000, 2, 0)
                for _ in range(4):
                    await ctrl_ws.send_bytes(header + interleaved)

                got_non_silent = False
                for _ in range(25):
                    msg = await spk_ws.receive(timeout=3)
                    if msg.type.name == "BINARY":
                        frame = unpack_audio_frame(msg.data)
                        samples = np.frombuffer(frame["pcm16"], dtype="<i2")
                        if int(np.max(np.abs(samples))) > 500:
                            got_non_silent = True
                            break

                self.assertTrue(got_non_silent, "Browser tab audio uplink did not reach Android speaker")

    async def test_discovery_beacon_payload(self) -> None:
        beacon = LanDiscoveryBeacon(http_port=8765, discovery_port=0)
        data = json.loads(beacon.build_beacon_payload().decode("utf-8"))
        self.assertEqual(data["service"], "sonora-local")
        self.assertEqual(data["port"], 8765)
        self.assertEqual(data["ws_path"], "/ws")


class TestStereoSampleFifo(unittest.TestCase):
    def test_resamples_44100_10ms_wasapi_chunks_without_stretching(self) -> None:
        from engine.audio_engine import StereoSampleFifo

        fifo = StereoSampleFifo(target_rate=48000)
        # Push five 10 ms chunks at 44.1 kHz (441 samples each -> ~480 samples @ 48 kHz each)
        chunk = np.full((441, 2), 0.5, dtype=np.float32)
        for _ in range(5):
            fifo.push(chunk, src_rate=44100)

        out1 = fifo.pop_exact(960)
        out2 = fifo.pop_exact(960)
        self.assertEqual(out1.shape, (960, 2))
        self.assertEqual(out2.shape, (960, 2))
        self.assertAlmostEqual(float(np.mean(out1)), 0.5, places=2)
        self.assertAlmostEqual(float(np.mean(out2)), 0.5, places=2)


if __name__ == "__main__":
    unittest.main()
