"""
Shared protocol definitions, speaker models, and binary PCM frame codec for Sonora Local.

Binary PCM Frame Layout (20 bytes header + PCM16 little-endian audio payload):
  - Bytes 0..1  : Magic bytes b"SN" (0x53, 0x4E)
  - Bytes 2..5  : uint32 sequence number (big-endian)
  - Bytes 6..13 : uint64 server presentation timestamp in milliseconds (big-endian)
  - Bytes 14..17: uint32 sample rate in Hz (e.g., 48000, big-endian)
  - Byte  18    : uint8  channel count (1 = mono, 2 = stereo)
  - Byte  19    : uint8  flags (bit 0 = test chime active, bit 1 = muted)
  - Bytes 20..N : signed int16 little-endian PCM samples
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List

FRAME_MAGIC = b"SN"
FRAME_HEADER_STRUCT = struct.Struct(">2sIQIBB")
FRAME_HEADER_SIZE = FRAME_HEADER_STRUCT.size  # 20 bytes

DEFAULT_SAMPLE_RATE = 48000
DEFAULT_FRAME_SAMPLES = 960  # 20 ms at 48 kHz
DEFAULT_HTTP_PORT = 8765
DEFAULT_DISCOVERY_PORT = 8766

SPEAKER_ROLES = {
    "front_left": {
        "label": "Front Left",
        "short": "FL",
        "default_pos": (-0.75, 0.75),
        "description": "Primary left stereo channel with crisp front presence",
    },
    "front_right": {
        "label": "Front Right",
        "short": "FR",
        "default_pos": (0.75, 0.75),
        "description": "Primary right stereo channel with crisp front presence",
    },
    "center": {
        "label": "Center (Vocals)",
        "short": "C",
        "default_pos": (0.0, 0.85),
        "description": "Vocal-focused mid-channel dialogue & lead extraction",
    },
    "rear_left": {
        "label": "Rear Left",
        "short": "RL",
        "default_pos": (-0.8, -0.75),
        "description": "Ambient left surround channel with Haas spatial depth",
    },
    "rear_right": {
        "label": "Rear Right",
        "short": "RR",
        "default_pos": (0.8, -0.75),
        "description": "Ambient right surround channel with Haas spatial depth",
    },
    "side_left": {
        "label": "Side Left",
        "short": "SL",
        "default_pos": (-0.95, 0.0),
        "description": "7.1 left lateral wrap-around channel",
    },
    "side_right": {
        "label": "Side Right",
        "short": "SR",
        "default_pos": (0.95, 0.0),
        "description": "7.1 right lateral wrap-around channel",
    },
    "subwoofer": {
        "label": "Subwoofer (LFE)",
        "short": "SUB",
        "default_pos": (0.0, 0.55),
        "description": "Deep bass only (4th-order 110 Hz low-pass crossover)",
    },
    "full": {
        "label": "Full Range",
        "short": "FULL",
        "default_pos": (0.0, 0.0),
        "description": "Balanced full-range mono/stereo mix driven by room position",
    },
}

ORBIT_MODES = ("manual", "orbit_8d", "figure_8", "front_back", "wide_pulse")


def pack_audio_frame(
    seq: int,
    pts_ms: int,
    pcm16_bytes: bytes,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    channels: int = 1,
    flags: int = 0,
) -> bytes:
    """Pack a header + little-endian int16 PCM payload into a binary Sonora frame."""
    header = FRAME_HEADER_STRUCT.pack(
        FRAME_MAGIC,
        seq & 0xFFFFFFFF,
        pts_ms & 0xFFFFFFFFFFFFFFFF,
        sample_rate & 0xFFFFFFFF,
        channels & 0xFF,
        flags & 0xFF,
    )
    return header + pcm16_bytes


def unpack_audio_frame(data: bytes) -> Dict[str, Any]:
    """Unpack a binary Sonora frame into header fields and raw PCM bytes."""
    if len(data) < FRAME_HEADER_SIZE:
        raise ValueError(f"Frame too short: {len(data)} bytes")
    magic, seq, pts_ms, sample_rate, channels, flags = FRAME_HEADER_STRUCT.unpack_from(data, 0)
    if magic != FRAME_MAGIC:
        raise ValueError(f"Invalid frame magic: {magic!r}")
    return {
        "seq": seq,
        "pts_ms": pts_ms,
        "sample_rate": sample_rate,
        "channels": channels,
        "flags": flags,
        "pcm16": data[FRAME_HEADER_SIZE:],
    }


@dataclass
class SpeakerNode:
    """Represents any speaker in the room (Windows local output, Bluetooth, Android, or Web)."""

    id: str
    name: str
    kind: str  # "windows_local", "windows_bluetooth", "android", "web"
    role: str = "full"
    x: float = 0.0  # -1.0 (left) .. 1.0 (right)
    y: float = 0.0  # -1.0 (rear) .. 1.0 (front)
    volume: float = 1.0  # 0.0 .. 1.5
    delay_ms: float = 0.0  # latency compensation (-250 .. +500 ms)
    muted: bool = False
    solo: bool = False
    enabled: bool = True
    output_device: str = ""  # e.g. "JBL Flip 6 (Bluetooth)" or "Phone Speaker"
    is_bluetooth: bool = False
    rtt_ms: float = 0.0
    level_db: float = -60.0
    device_index: int | None = None  # PyAudio output index for local Windows outputs

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RoomState:
    """Global spatial room & playback configuration broadcast to all clients."""

    room_name: str = "Sonora Local Studio"
    playing: bool = False
    source_mode: str = "demo_spatial"  # "wasapi_loopback", "demo_spatial", "calibration"
    source_device_name: str = "Built-in Spatial Demo Synth"
    orbit_mode: str = "orbit_8d"
    orbit_speed: float = 0.22  # revolutions per second
    spatial_blend: float = 0.65  # 0.0 = pure 5.1/7.1 role, 1.0 = pure 2D room position
    spatial_sharpness: float = 1.8  # directional focus exponent (0.5 .. 3.5)
    master_volume: float = 0.85
    source_x: float = 0.0
    source_y: float = 0.6
    buffer_ms: int = 120  # network jitter buffer target for Wi-Fi speakers
    sample_rate: int = DEFAULT_SAMPLE_RATE
    speakers: Dict[str, SpeakerNode] = field(default_factory=dict)

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "room_name": self.room_name,
            "playing": self.playing,
            "source_mode": self.source_mode,
            "source_device_name": self.source_device_name,
            "orbit_mode": self.orbit_mode,
            "orbit_speed": round(self.orbit_speed, 3),
            "spatial_blend": round(self.spatial_blend, 3),
            "spatial_sharpness": round(self.spatial_sharpness, 2),
            "master_volume": round(self.master_volume, 3),
            "source_x": round(self.source_x, 4),
            "source_y": round(self.source_y, 4),
            "buffer_ms": self.buffer_ms,
            "sample_rate": self.sample_rate,
            "roles": SPEAKER_ROLES,
            "speakers": [s.to_dict() for s in self.speakers.values()],
        }
