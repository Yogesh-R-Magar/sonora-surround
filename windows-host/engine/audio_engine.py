"""
Windows Multi-Output Audio Capture & Local Speaker Engine.

Supports:
  1. Real Windows System Audio Capture via PyAudioWPatch (WASAPI Loopback):
     Captures Spotify, YouTube, Netflix, VLC, or any playing Windows audio at 48 kHz.
  2. Multi-Output Local Windows Speaker Routing:
     Simultaneously opens independent audio output streams to your laptop speakers,
     paired Bluetooth speaker(s), HDMI TV, or USB DAC — each playing its own
     spatialized surround channel with independent ms delay compensation!
  3. Built-in Spatial Demo Synth & Calibration Generator:
     Rich, pleasant harmonic ambient chord progression + rhythmic pulse + stereo sweep
     so you can test and calibrate surround separation immediately on Windows, Linux, or macOS.
"""

from __future__ import annotations

import asyncio
import math
import queue
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from .protocol import (
    DEFAULT_FRAME_SAMPLES,
    DEFAULT_SAMPLE_RATE,
    RoomState,
    SpeakerNode,
    pack_audio_frame,
)
from .spatial_dsp import SpatialSurroundDSP

# Try PyAudioWPatch (Windows WASAPI Loopback + multi-output) first, then PyAudio
try:
    import pyaudiowpatch as pyaudio  # type: ignore[import-not-found]
    HAS_WASAPI = True
except ImportError:
    try:
        import pyaudio  # type: ignore[import-not-found]
        HAS_WASAPI = False
    except ImportError:
        pyaudio = None
        HAS_WASAPI = False


BLUETOOTH_KEYWORDS = (
    "bluetooth",
    "bth",
    "hands-free",
    "a2dp",
    "jbl",
    "bose",
    "sony",
    "marshall",
    "anker",
    "soundcore",
    "airpods",
    "buds",
    "boat",
    "tribit",
    "ue boom",
    "megaboom",
    "harman",
    "beats",
    "sennheiser",
    "skullcandy",
    "earbuds",
    "headset",
)


def is_likely_bluetooth(name: str) -> bool:
    lower = name.lower()
    return any(kw in lower for kw in BLUETOOTH_KEYWORDS)


class SpatialDemoGenerator:
    """Generates a rich, musical stereo spatial demo track + calibration pulses."""

    def __init__(self, sample_rate: int = DEFAULT_SAMPLE_RATE) -> None:
        self.sample_rate = sample_rate
        self.sample_cursor = 0
        # Warm cinema chord progression (Cmaj9 -> Am9 -> Fmaj9 -> G13)
        self.chords = [
            (65.41, 130.81, 164.81, 196.00, 246.94, 293.66),
            (55.00, 110.00, 130.81, 164.81, 196.00, 246.94),
            (43.65, 87.31, 110.00, 130.81, 164.81, 196.00),
            (49.00, 98.00, 123.47, 146.83, 174.61, 220.00),
        ]

    def next_stereo_block(self, n: int, mode: str = "demo_spatial") -> np.ndarray:
        t = (self.sample_cursor + np.arange(n, dtype=np.float64)) / self.sample_rate
        self.sample_cursor += n

        if mode == "calibration":
            # Crisp 1-second sync pulse click + alternating L/R sweep for delay tuning
            beat = t % 1.0
            click_env = np.exp(-beat * 55.0) * (beat < 0.08)
            click = np.sin(2.0 * math.pi * 1000.0 * t) * click_env * 0.7
            # Deep 65 Hz sub thump on beat 0.5
            sub_beat = (t + 0.5) % 1.0
            sub_env = np.exp(-sub_beat * 18.0) * (sub_beat < 0.25)
            sub = np.sin(2.0 * math.pi * 65.0 * t) * sub_env * 0.55
            left = click + sub
            right = click + sub
            return np.stack((left, right), axis=-1).astype(np.float32)

        # Musical spatial demo: warm bassline + shimmering stereo arpeggio + centered vocal pad
        chord_idx = int((t[0] // 4.0) % len(self.chords))
        bass_f, f1, f2, f3, f4, f5 = self.chords[chord_idx]

        # Deep sub/bass pulse (great for testing Subwoofer LFE crossover!)
        beat_pos = (t * 2.0) % 1.0  # 120 BPM
        kick_env = np.exp(-beat_pos * 9.0)
        kick_freq = 48.0 + 75.0 * np.exp(-beat_pos * 28.0)
        sub_bass = 0.34 * np.sin(2.0 * math.pi * bass_f * t) + 0.24 * np.sin(2.0 * math.pi * kick_freq * beat_pos) * kick_env

        # Center warm vocal-band pad (great for Center channel isolation)
        pad_env = 0.65 + 0.35 * np.sin(2.0 * math.pi * 0.25 * t)
        center_pad = (
            0.16 * np.sin(2.0 * math.pi * f2 * t)
            + 0.14 * np.sin(2.0 * math.pi * f3 * t)
            + 0.08 * np.sin(2.0 * math.pi * (f3 * 2.0) * t)
        ) * pad_env

        # Wide stereo arpeggio (great for Front L/R & Rear ambient extraction!)
        arp_step = ((t * 4.0).astype(np.int64)) % 4
        arp_notes = np.array([f3, f4, f5, f4 * 1.5], dtype=np.float64)[arp_step]
        arp_env = np.exp(-((t * 4.0) % 1.0) * 6.0)
        arp_wave = 0.20 * np.sin(2.0 * math.pi * arp_notes * t) * arp_env
        pan_l = 0.5 + 0.45 * np.sin(2.0 * math.pi * 0.35 * t)
        pan_r = 1.0 - pan_l

        # Subtle wide stereo shimmer for rear speakers
        shimmer_l = 0.09 * np.sin(2.0 * math.pi * (f5 * 2.0) * t + 0.4) * (0.5 + 0.5 * np.sin(2.0 * math.pi * 0.6 * t))
        shimmer_r = 0.09 * np.sin(2.0 * math.pi * (f5 * 2.004) * t + 1.9) * (0.5 + 0.5 * np.cos(2.0 * math.pi * 0.6 * t))

        left = sub_bass + center_pad + arp_wave * pan_l + shimmer_l
        right = sub_bass + center_pad + arp_wave * pan_r + shimmer_r
        return np.stack((left, right), axis=-1).astype(np.float32)


class LocalOutputWriter:
    """Non-blocking background writer for a local Windows output device (Laptop / Bluetooth / HDMI)."""

    def __init__(self, pa_instance: Any, device_index: int, sample_rate: int = DEFAULT_SAMPLE_RATE) -> None:
        self.device_index = device_index
        self.sample_rate = sample_rate
        self._queue: queue.Queue[Optional[bytes]] = queue.Queue(maxsize=12)
        self._stop_event = threading.Event()
        self._stream = None
        self._thread: Optional[threading.Thread] = None
        self.error: Optional[str] = None

        try:
            dev_info = pa_instance.get_device_info_by_index(device_index)
            self.channels = 2 if int(dev_info.get("maxOutputChannels", 1)) >= 2 else 1
            self.native_rate = int(dev_info.get("defaultSampleRate", sample_rate)) or sample_rate
            self._stream = pa_instance.open(
                format=pyaudio.paInt16,
                channels=self.channels,
                rate=self.native_rate,
                output=True,
                output_device_index=device_index,
                frames_per_buffer=DEFAULT_FRAME_SAMPLES,
            )
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        except Exception as exc:
            self.error = str(exc)
            self.close()

    def write_mono_float32(self, mono_f32: np.ndarray) -> None:
        if self._stream is None or self._stop_event.is_set():
            return
        # Simple linear resample if Windows Bluetooth Hands-Free / HDMI runs at 44.1 kHz
        if self.native_rate != self.sample_rate:
            target_len = max(1, int(round(mono_f32.shape[0] * self.native_rate / self.sample_rate)))
            x_old = np.linspace(0.0, 1.0, mono_f32.shape[0], dtype=np.float32)
            x_new = np.linspace(0.0, 1.0, target_len, dtype=np.float32)
            mono_f32 = np.interp(x_new, x_old, mono_f32).astype(np.float32)

        pcm = np.clip(mono_f32 * 32767.0, -32768, 32767).astype("<i2")
        if self.channels == 2:
            pcm = np.repeat(pcm, 2)
        payload = pcm.tobytes()

        try:
            self._queue.put_nowait(payload)
        except queue.Full:
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(payload)
            except queue.Empty:
                pass

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                data = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if data is None:
                break
            try:
                if self._stream is not None:
                    self._stream.write(data)
            except Exception as exc:
                self.error = str(exc)
                break

    def close(self) -> None:
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.4)
        if self._stream is not None:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception:
                pass
            self._stream = None


class SurroundAudioEngine:
    """
    Central 50 Hz audio frame pump (20 ms frames @ 48 kHz).

    Captures Windows WASAPI system audio (or runs the built-in spatial demo/calibration synth),
    runs SpatialSurroundDSP for every active speaker, drives local Windows outputs directly
    (with Bluetooth delay alignment), and invokes an async callback to push binary PCM16 frames
    to every connected Android/Wi-Fi speaker.
    """

    def __init__(
        self,
        room: RoomState,
        on_network_frame: Callable[[str, bytes], None],
        on_levels_update: Callable[[Dict[str, float], float, float], None],
    ) -> None:
        self.room = room
        self.on_network_frame = on_network_frame
        self.on_levels_update = on_levels_update
        self.dsp = SpatialSurroundDSP(room.sample_rate)
        self.demo = SpatialDemoGenerator(room.sample_rate)

        self._pa: Any = None
        if pyaudio is not None:
            try:
                self._pa = pyaudio.PyAudio()
            except Exception:
                self._pa = None

        self._loopback_stream: Any = None
        self._loopback_rate: int = DEFAULT_SAMPLE_RATE
        self._loopback_channels: int = 2
        self._loopback_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=16)
        self._local_writers: Dict[str, LocalOutputWriter] = {}

        self._seq = 0
        self._running = False
        self._task: Optional[asyncio.Task[None]] = None
        self._selected_loopback_index: Optional[int] = None

    def list_local_audio_devices(self) -> Dict[str, Any]:
        """Enumerate Windows/host output speakers (laptop, Bluetooth, HDMI) and WASAPI loopback sources."""
        outputs: List[Dict[str, Any]] = []
        loopbacks: List[Dict[str, Any]] = []

        if self._pa is None:
            return {
                "has_pyaudio": False,
                "has_wasapi": False,
                "outputs": outputs,
                "loopbacks": loopbacks,
            }

        try:
            default_out_idx = self._pa.get_default_output_device_info().get("index")
        except Exception:
            default_out_idx = None

        count = self._pa.get_device_count()
        for idx in range(count):
            try:
                info = self._pa.get_device_info_by_index(idx)
            except Exception:
                continue
            name = str(info.get("name", f"Device {idx}"))
            is_loopback = bool(info.get("isLoopbackDevice", False))
            max_out = int(info.get("maxOutputChannels", 0))
            max_in = int(info.get("maxInputChannels", 0))

            if is_loopback:
                loopbacks.append({
                    "index": idx,
                    "name": name,
                    "channels": max_in,
                    "sample_rate": int(info.get("defaultSampleRate", DEFAULT_SAMPLE_RATE)),
                })
            elif max_out > 0:
                bt = is_likely_bluetooth(name)
                outputs.append({
                    "index": idx,
                    "name": name,
                    "channels": max_out,
                    "sample_rate": int(info.get("defaultSampleRate", DEFAULT_SAMPLE_RATE)),
                    "is_default": idx == default_out_idx,
                    "is_bluetooth": bt,
                    "suggested_delay_ms": 180.0 if bt else 0.0,
                })

        return {
            "has_pyaudio": True,
            "has_wasapi": HAS_WASAPI,
            "outputs": outputs,
            "loopbacks": loopbacks,
        }

    def open_wasapi_loopback(self, device_index: Optional[int] = None) -> tuple[bool, str]:
        """Start capturing live Windows system audio via WASAPI loopback."""
        self.close_wasapi_loopback()

        if self._pa is None or not HAS_WASAPI:
            return False, "Windows WASAPI loopback requires PyAudioWPatch on Windows. Using Spatial Demo Synth."

        try:
            target = None
            if device_index is not None:
                target = self._pa.get_device_info_by_index(device_index)
            else:
                wasapi_info = self._pa.get_host_api_info_by_type(pyaudio.paWASAPI)
                default_speakers = self._pa.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
                if not default_speakers.get("isLoopbackDevice", False):
                    for lb in self._pa.get_loopback_device_info_generator():
                        if default_speakers["name"] in lb["name"]:
                            target = lb
                            break
                else:
                    target = default_speakers

            if target is None:
                return False, "No Windows WASAPI loopback device found."

            self._loopback_rate = int(target["defaultSampleRate"])
            self._loopback_channels = max(1, min(2, int(target["maxInputChannels"])))
            self._selected_loopback_index = int(target["index"])

            def _cb(in_data: bytes, frame_count: int, time_info: Any, status: int) -> tuple[None, int]:
                samples = np.frombuffer(in_data, dtype="<i2").astype(np.float32) / 32768.0
                if self._loopback_channels == 1:
                    stereo = np.stack((samples, samples), axis=-1)
                else:
                    stereo = samples.reshape(-1, self._loopback_channels)[:, :2]
                try:
                    self._loopback_queue.put_nowait(stereo)
                except queue.Full:
                    try:
                        self._loopback_queue.get_nowait()
                        self._loopback_queue.put_nowait(stereo)
                    except queue.Empty:
                        pass
                return (None, pyaudio.paContinue)

            frames_per_buf = max(256, int(round(self._loopback_rate * 0.02)))
            self._loopback_stream = self._pa.open(
                format=pyaudio.paInt16,
                channels=self._loopback_channels,
                rate=self._loopback_rate,
                input=True,
                input_device_index=self._selected_loopback_index,
                frames_per_buffer=frames_per_buf,
                stream_callback=_cb,
            )
            self._loopback_stream.start_stream()
            self.room.source_mode = "wasapi_loopback"
            self.room.source_device_name = str(target["name"])
            return True, f"Capturing Windows audio: {target['name']}"
        except Exception as exc:
            self.close_wasapi_loopback()
            return False, f"WASAPI capture error: {exc}"

    def close_wasapi_loopback(self) -> None:
        if self._loopback_stream is not None:
            try:
                self._loopback_stream.stop_stream()
                self._loopback_stream.close()
            except Exception:
                pass
            self._loopback_stream = None
        while not self._loopback_queue.empty():
            try:
                self._loopback_queue.get_nowait()
            except queue.Empty:
                break

    def sync_local_output_writers(self) -> None:
        """Ensure every enabled local Windows speaker has an active output writer."""
        if self._pa is None:
            return
        wanted: Dict[str, SpeakerNode] = {
            sid: sp
            for sid, sp in self.room.speakers.items()
            if sp.kind in ("windows_local", "windows_bluetooth") and sp.enabled and sp.device_index is not None
        }
        for sid in list(self._local_writers.keys()):
            if sid not in wanted:
                self._local_writers.pop(sid).close()
        for sid, sp in wanted.items():
            if sid not in self._local_writers and sp.device_index is not None:
                self._local_writers[sid] = LocalOutputWriter(self._pa, sp.device_index, self.room.sample_rate)

    def _next_input_stereo(self) -> np.ndarray:
        """Fetch next 20 ms stereo float32 block (960 samples @ 48 kHz)."""
        if self.room.source_mode == "wasapi_loopback" and self._loopback_stream is not None:
            try:
                block = self._loopback_queue.get_nowait()
                if block.shape[0] != DEFAULT_FRAME_SAMPLES:
                    x_old = np.linspace(0.0, 1.0, block.shape[0], dtype=np.float32)
                    x_new = np.linspace(0.0, 1.0, DEFAULT_FRAME_SAMPLES, dtype=np.float32)
                    l = np.interp(x_new, x_old, block[:, 0])
                    r = np.interp(x_new, x_old, block[:, 1])
                    return np.stack((l, r), axis=-1).astype(np.float32)
                return block
            except queue.Empty:
                return np.zeros((DEFAULT_FRAME_SAMPLES, 2), dtype=np.float32)

        if not self.room.playing:
            return np.zeros((DEFAULT_FRAME_SAMPLES, 2), dtype=np.float32)

        return self.demo.next_stereo_block(DEFAULT_FRAME_SAMPLES, mode=self.room.source_mode)

    async def start(self) -> None:
        self._running = True
        self._task = asyncio.create_task(self._pump_loop())

    async def _pump_loop(self) -> None:
        frame_duration = DEFAULT_FRAME_SAMPLES / float(self.room.sample_rate)  # 0.020 s
        next_tick = time.perf_counter()
        level_counter = 0

        while self._running:
            now_perf = time.perf_counter()
            if now_perf < next_tick:
                await asyncio.sleep(next_tick - now_perf)
            next_tick += frame_duration
            # Guard against drift if OS slept
            if time.perf_counter() - next_tick > 0.1:
                next_tick = time.perf_counter() + frame_duration

            # Advance 2D room orbit animation whenever playing
            if self.room.playing:
                self.dsp.advance_orbit(self.room, frame_duration)

            stereo = self._next_input_stereo()
            speakers = list(self.room.speakers.values())
            if not speakers:
                continue

            self.dsp.prune_speakers({s.id for s in speakers})
            any_solo = any(s.solo for s in speakers)

            # Calculate max local Bluetooth/output latency so faster local speakers delay to match it
            local_delays = [
                max(0.0, s.delay_ms)
                for s in speakers
                if s.kind in ("windows_local", "windows_bluetooth") and s.enabled
            ]
            max_local_bt_ms = max(local_delays) if local_delays else 0.0

            pts_ms = int(time.time() * 1000)
            self._seq = (self._seq + 1) & 0xFFFFFFFF
            levels: Dict[str, float] = {}

            for sp in speakers:
                # For local Windows speakers: delay faster speakers so they align with slower Bluetooth speakers!
                # Example: Laptop speaker (delay_ms=0) + Bluetooth speaker (delay_ms=180)
                #   -> Laptop output gets 180 ms software delay; Bluetooth gets 0 ms extra delay!
                extra_local_delay = 0.0
                if sp.kind in ("windows_local", "windows_bluetooth"):
                    extra_local_delay = max(0.0, max_local_bt_ms - max(0.0, sp.delay_ms))

                mono_f32, level_db = self.dsp.render_speaker_mono(
                    stereo,
                    self.room,
                    sp,
                    any_solo=any_solo,
                    apply_local_delay_ms=extra_local_delay,
                )
                sp.level_db = round(level_db, 1)
                levels[sp.id] = sp.level_db

                if sp.kind in ("windows_local", "windows_bluetooth"):
                    writer = self._local_writers.get(sp.id)
                    if writer is not None:
                        writer.write_mono_float32(mono_f32)
                else:
                    # Stream compact binary PCM16 frame to Android / Wi-Fi Web speaker
                    pcm_bytes = np.clip(mono_f32 * 32767.0, -32768, 32767).astype("<i2").tobytes()
                    flags = 0x02 if sp.muted else 0x00
                    frame = pack_audio_frame(
                        seq=self._seq,
                        pts_ms=pts_ms,
                        pcm16_bytes=pcm_bytes,
                        sample_rate=self.room.sample_rate,
                        channels=1,
                        flags=flags,
                    )
                    self.on_network_frame(sp.id, frame)

            # Broadcast live VU meters + orbit cursor to Studio UI at ~16 Hz
            level_counter += 1
            if level_counter >= 3:
                level_counter = 0
                self.on_levels_update(levels, self.room.source_x, self.room.source_y)

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self.close_wasapi_loopback()
        for w in list(self._local_writers.values()):
            w.close()
        self._local_writers.clear()
        if self._pa is not None:
            try:
                self._pa.terminate()
            except Exception:
                pass
            self._pa = None
