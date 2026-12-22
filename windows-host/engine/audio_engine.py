"""
Windows Multi-Output Audio Capture & Local Speaker Engine.

Supports four audio sources cleanly:
  1. Browser Tab / Screen Capture ("browser_tab"):
     Receives live 48 kHz stereo PCM16 uplink frames from Chrome/Edge getDisplayMedia()
     (ideal for YouTube Music, Spotify Web, Netflix — zero driver issues, zero feedback loops).
  2. Windows System Audio via PyAudioWPatch WASAPI Loopback ("wasapi_loopback"):
     Captures Spotify Desktop, VLC, games, or any Windows audio with exact native channel
     downmixing and continuous FIFO sample-rate conversion (fixing 10 ms WASAPI chunking).
  3. Built-in Spatial Demo Synth ("demo_spatial"):
     Musical harmonic demo track for instant surround verification.
  4. Sync Calibration Pulse ("calibration"):
     Crisp 1 Hz click + 65 Hz sub thump for tuning Bluetooth latency offsets to zero echo.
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


class StereoSampleFifo:
    """
    Thread-safe continuous stereo float32 ring buffer (48 kHz).
    Solves variable-size WASAPI callbacks (e.g. 441 / 480 / 960 samples) and browser
    AudioWorklet/ScriptProcessor chunks without ever stretching pitch or dropping clicks.
    """

    def __init__(self, target_rate: int = DEFAULT_SAMPLE_RATE, max_frames: int = DEFAULT_SAMPLE_RATE // 2) -> None:
        self.target_rate = target_rate
        self.max_frames = max_frames
        self._lock = threading.Lock()
        self._chunks: List[np.ndarray] = []
        self._buffered = 0

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._buffered = 0

    def push(self, stereo_f32: np.ndarray, src_rate: int) -> None:
        if stereo_f32.size == 0:
            return
        if stereo_f32.ndim == 1:
            stereo_f32 = np.stack((stereo_f32, stereo_f32), axis=-1)
        elif stereo_f32.shape[1] == 1:
            stereo_f32 = np.repeat(stereo_f32, 2, axis=1)
        elif stereo_f32.shape[1] > 2:
            # Downmix multi-channel WASAPI (5.1/7.1) cleanly into stereo L/R
            stereo_f32 = stereo_f32[:, :2]

        # Accurate sample-rate conversion when source != 48 kHz (e.g. 44.1 kHz or 96 kHz)
        if src_rate > 0 and src_rate != self.target_rate:
            src_n = stereo_f32.shape[0]
            dst_n = max(1, int(round(src_n * self.target_rate / float(src_rate))))
            x_old = np.linspace(0.0, 1.0, src_n, endpoint=False, dtype=np.float32)
            x_new = np.linspace(0.0, 1.0, dst_n, endpoint=False, dtype=np.float32)
            l = np.interp(x_new, x_old, stereo_f32[:, 0])
            r = np.interp(x_new, x_old, stereo_f32[:, 1])
            stereo_f32 = np.stack((l, r), axis=-1).astype(np.float32)
        else:
            stereo_f32 = np.ascontiguousarray(stereo_f32, dtype=np.float32)

        with self._lock:
            self._chunks.append(stereo_f32)
            self._buffered += stereo_f32.shape[0]
            # Keep latency tightly bounded (~180 ms max backlog)
            cap = int(self.target_rate * 0.18)
            while self._buffered > cap and len(self._chunks) > 1:
                dropped = self._chunks.pop(0)
                self._buffered -= dropped.shape[0]

    def pop_exact(self, n: int) -> np.ndarray:
        with self._lock:
            if self._buffered < n:
                if self._buffered == 0:
                    return np.zeros((n, 2), dtype=np.float32)
                # Partial flush padded with zeros only on underrun
                combined = np.concatenate(self._chunks, axis=0)
                self._chunks.clear()
                self._buffered = 0
                out = np.zeros((n, 2), dtype=np.float32)
                out[: combined.shape[0]] = combined
                return out

            needed = n
            parts: List[np.ndarray] = []
            while needed > 0 and self._chunks:
                head = self._chunks[0]
                if head.shape[0] <= needed:
                    parts.append(self._chunks.pop(0))
                    needed -= head.shape[0]
                else:
                    parts.append(head[:needed])
                    self._chunks[0] = head[needed:]
                    needed = 0
            self._buffered -= n
            return parts[0] if len(parts) == 1 else np.concatenate(parts, axis=0)


class SpatialDemoGenerator:
    """Generates a rich, musical stereo spatial demo track + calibration pulses."""

    def __init__(self, sample_rate: int = DEFAULT_SAMPLE_RATE) -> None:
        self.sample_rate = sample_rate
        self.sample_cursor = 0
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
            beat = t % 1.0
            click_env = np.exp(-beat * 55.0) * (beat < 0.08)
            click = np.sin(2.0 * math.pi * 1000.0 * t) * click_env * 0.7
            sub_beat = (t + 0.5) % 1.0
            sub_env = np.exp(-sub_beat * 18.0) * (sub_beat < 0.25)
            sub = np.sin(2.0 * math.pi * 65.0 * t) * sub_env * 0.55
            left = click + sub
            right = click + sub
            return np.stack((left, right), axis=-1).astype(np.float32)

        chord_idx = int((t[0] // 4.0) % len(self.chords))
        bass_f, f1, f2, f3, f4, f5 = self.chords[chord_idx]

        beat_pos = (t * 2.0) % 1.0
        kick_env = np.exp(-beat_pos * 9.0)
        kick_freq = 48.0 + 75.0 * np.exp(-beat_pos * 28.0)
        sub_bass = 0.34 * np.sin(2.0 * math.pi * bass_f * t) + 0.24 * np.sin(2.0 * math.pi * kick_freq * beat_pos) * kick_env

        pad_env = 0.65 + 0.35 * np.sin(2.0 * math.pi * 0.25 * t)
        center_pad = (
            0.16 * np.sin(2.0 * math.pi * f2 * t)
            + 0.14 * np.sin(2.0 * math.pi * f3 * t)
            + 0.08 * np.sin(2.0 * math.pi * (f3 * 2.0) * t)
        ) * pad_env

        arp_step = ((t * 4.0).astype(np.int64)) % 4
        arp_notes = np.array([f3, f4, f5, f4 * 1.5], dtype=np.float64)[arp_step]
        arp_env = np.exp(-((t * 4.0) % 1.0) * 6.0)
        arp_wave = 0.20 * np.sin(2.0 * math.pi * arp_notes * t) * arp_env
        pan_l = 0.5 + 0.45 * np.sin(2.0 * math.pi * 0.35 * t)
        pan_r = 1.0 - pan_l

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
        if self.native_rate != self.sample_rate:
            target_len = max(1, int(round(mono_f32.shape[0] * self.native_rate / self.sample_rate)))
            x_old = np.linspace(0.0, 1.0, mono_f32.shape[0], endpoint=False, dtype=np.float32)
            x_new = np.linspace(0.0, 1.0, target_len, endpoint=False, dtype=np.float32)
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
    """

    def __init__(
        self,
        room: RoomState,
        on_network_frame: Callable[[str, bytes], None],
        on_levels_update: Callable[[Dict[str, float], float, float, float], None],
    ) -> None:
        self.room = room
        self.on_network_frame = on_network_frame
        self.on_levels_update = on_levels_update
        self.dsp = SpatialSurroundDSP(room.sample_rate)
        self.demo = SpatialDemoGenerator(room.sample_rate)

        self._pa: Any = None
        self._init_pyaudio()

        self._loopback_stream: Any = None
        self._loopback_rate: int = DEFAULT_SAMPLE_RATE
        self._loopback_channels: int = 2
        self._selected_loopback_index: Optional[int] = None
        self._external_fifo = StereoSampleFifo(room.sample_rate)
        self._local_writers: Dict[str, LocalOutputWriter] = {}

        self._seq = 0
        self._running = False
        self._task: Optional[asyncio.Task[None]] = None
        self.input_level_db: float = -60.0

    def _init_pyaudio(self) -> None:
        if pyaudio is not None:
            try:
                self._pa = pyaudio.PyAudio()
            except Exception:
                self._pa = None

    def push_browser_pcm16(self, pcm16_interleaved: bytes, sample_rate: int = DEFAULT_SAMPLE_RATE, channels: int = 2) -> None:
        """Ingest live stereo PCM16 audio streamed from the Studio browser tab / file player."""
        if not pcm16_interleaved:
            return
        raw = np.frombuffer(pcm16_interleaved, dtype="<i2").astype(np.float32) / 32768.0
        if channels <= 1:
            stereo = np.stack((raw, raw), axis=-1)
        else:
            usable = (raw.shape[0] // channels) * channels
            stereo = raw[:usable].reshape(-1, channels)[:, :2]
        self._external_fifo.push(stereo, src_rate=sample_rate)

    def clear_external_audio(self) -> None:
        self._external_fifo.clear()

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
                "selected_loopback_index": self._selected_loopback_index,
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
            "selected_loopback_index": self._selected_loopback_index,
        }

    def open_wasapi_loopback(self, device_index: Optional[int] = None) -> tuple[bool, str]:
        """Start capturing live Windows system audio via WASAPI loopback (Spotify, YouTube, VLC, etc.)."""
        self.close_wasapi_loopback()
        self._external_fifo.clear()

        if self._pa is None or not HAS_WASAPI:
            return (
                False,
                "Windows WASAPI loopback driver (PyAudioWPatch) is not active. "
                "Use 'Capture YouTube / Spotify Tab' right in Chrome/Edge — it works with zero drivers!",
            )

        try:
            target = None
            if device_index is not None:
                target = self._pa.get_device_info_by_index(device_index)
            elif hasattr(self._pa, "get_default_wasapi_loopback"):
                try:
                    target = self._pa.get_default_wasapi_loopback()
                except Exception:
                    target = None

            if target is None:
                wasapi_info = self._pa.get_host_api_info_by_type(pyaudio.paWASAPI)
                default_speakers = self._pa.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
                if default_speakers.get("isLoopbackDevice", False):
                    target = default_speakers
                else:
                    for lb in self._pa.get_loopback_device_info_generator():
                        if default_speakers["name"] in lb["name"]:
                            target = lb
                            break
                    if target is None:
                        # Last resort: pick the first available loopback device
                        for lb in self._pa.get_loopback_device_info_generator():
                            target = lb
                            break

            if target is None:
                return False, "No Windows WASAPI loopback device found. Try 'Capture YouTube / Spotify Tab'."

            self._loopback_rate = int(target["defaultSampleRate"]) or DEFAULT_SAMPLE_RATE
            # IMPORTANT: Open WASAPI shared loopback with its EXACT native channel count (2, 4, 6, 8)
            # and downmix inside the callback; forcing channels=2 throws Errno -9998 on 5.1/Spatial devices!
            self._loopback_channels = max(1, int(target["maxInputChannels"]))
            self._selected_loopback_index = int(target["index"])

            def _cb(in_data: bytes, frame_count: int, time_info: Any, status: int) -> tuple[None, int]:
                samples = np.frombuffer(in_data, dtype="<i2").astype(np.float32) / 32768.0
                ch = self._loopback_channels
                if ch == 1:
                    stereo = np.stack((samples, samples), axis=-1)
                else:
                    usable = (samples.shape[0] // ch) * ch
                    multi = samples[:usable].reshape(-1, ch)
                    # If 5.1/7.1 (ch >= 6), blend Center (idx 2) gently into L/R
                    if ch >= 6:
                        c = multi[:, 2] * 0.707
                        stereo = np.stack((multi[:, 0] + c, multi[:, 1] + c), axis=-1)
                    else:
                        stereo = multi[:, :2]
                self._external_fifo.push(stereo, src_rate=self._loopback_rate)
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
            return True, f"Capturing Windows audio from: {target['name']}"
        except Exception as exc:
            self.close_wasapi_loopback()
            return False, f"WASAPI capture error ({exc}). Try 'Capture YouTube / Spotify Tab' instead."

    def close_wasapi_loopback(self) -> None:
        if self._loopback_stream is not None:
            try:
                self._loopback_stream.stop_stream()
                self._loopback_stream.close()
            except Exception:
                pass
            self._loopback_stream = None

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
        """Fetch next exact 20 ms stereo float32 block (960 samples @ 48 kHz)."""
        if not self.room.playing:
            return np.zeros((DEFAULT_FRAME_SAMPLES, 2), dtype=np.float32)

        if self.room.source_mode in ("wasapi_loopback", "browser_tab", "local_file"):
            return self._external_fifo.pop_exact(DEFAULT_FRAME_SAMPLES)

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
            if time.perf_counter() - next_tick > 0.1:
                next_tick = time.perf_counter() + frame_duration

            if self.room.playing:
                self.dsp.advance_orbit(self.room, frame_duration)

            stereo = self._next_input_stereo()
            in_rms = float(np.sqrt(np.mean(stereo * stereo) + 1e-12))
            self.input_level_db = round(max(-60.0, min(0.0, 20.0 * math.log10(in_rms + 1e-12))), 1)

            speakers = list(self.room.speakers.values())
            levels: Dict[str, float] = {}

            if speakers:
                self.dsp.prune_speakers({s.id for s in speakers})
                any_solo = any(s.solo for s in speakers)

                local_delays = [
                    max(0.0, s.delay_ms)
                    for s in speakers
                    if s.kind in ("windows_local", "windows_bluetooth") and s.enabled
                ]
                max_local_bt_ms = max(local_delays) if local_delays else 0.0

                pts_ms = int(time.time() * 1000)
                self._seq = (self._seq + 1) & 0xFFFFFFFF

                for sp in speakers:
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

            # Always broadcast telemetry (including input_level_db!) even when 0 speakers are connected
            level_counter += 1
            if level_counter >= 3:
                level_counter = 0
                self.on_levels_update(levels, self.room.source_x, self.room.source_y, self.input_level_db)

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
