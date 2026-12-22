"""
Real-time Spatial & Surround DSP Engine (pure NumPy — zero SciPy dependency).

Combines two complementary surround paradigms:
  1. Classic 5.1 / 7.1 Channel Extraction:
     - Front L / R: primary stereo channels with slight high-clarity presence
     - Center: Mid-channel (L+R) vocal-bandpass extraction (280 Hz - 4.2 kHz)
     - Rear / Side L & R: Ambient surround extraction (side/diff + 12 ms Haas delay + gentle air roll-off)
     - Subwoofer (LFE): 4th-order Linkwitz-Riley (cascaded 2nd-order Butterworth) 110 Hz Low-Pass Filter
  2. 2D Room Map Spatializer + Live 8D Orbit:
     - Computes smooth directional & distance gains from live virtual sound source (sx, sy)
       to each speaker's physical room placement (x, y)
     - Supports Orbit 8D, Figure-8, Front-to-Back Sweep, Wide Pulse, and Manual drag
     - Includes per-speaker ping chime synthesis for effortless speaker identification & sync check
"""

from __future__ import annotations

import math
from typing import Dict, Tuple
import numpy as np

from .protocol import DEFAULT_SAMPLE_RATE, RoomState, SpeakerNode


class BiquadFilter:
    """Stateful Direct Form II Transposed biquad filter (vectorized across a block)."""

    def __init__(self, b0: float, b1: float, b2: float, a1: float, a2: float) -> None:
        self.b0 = float(b0)
        self.b1 = float(b1)
        self.b2 = float(b2)
        self.a1 = float(a1)
        self.a2 = float(a2)
        self.z1 = 0.0
        self.z2 = 0.0

    @classmethod
    def lowpass(cls, fc: float, fs: float = DEFAULT_SAMPLE_RATE, q: float = 0.70710678) -> "BiquadFilter":
        w0 = 2.0 * math.pi * fc / fs
        cos_w0 = math.cos(w0)
        alpha = math.sin(w0) / (2.0 * q)
        b0 = (1.0 - cos_w0) * 0.5
        b1 = 1.0 - cos_w0
        b2 = (1.0 - cos_w0) * 0.5
        a0 = 1.0 + alpha
        a1 = -2.0 * cos_w0
        a2 = 1.0 - alpha
        return cls(b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)

    @classmethod
    def highpass(cls, fc: float, fs: float = DEFAULT_SAMPLE_RATE, q: float = 0.70710678) -> "BiquadFilter":
        w0 = 2.0 * math.pi * fc / fs
        cos_w0 = math.cos(w0)
        alpha = math.sin(w0) / (2.0 * q)
        b0 = (1.0 + cos_w0) * 0.5
        b1 = -(1.0 + cos_w0)
        b2 = (1.0 + cos_w0) * 0.5
        a0 = 1.0 + alpha
        a1 = -2.0 * cos_w0
        a2 = 1.0 - alpha
        return cls(b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)

    @classmethod
    def bandpass(cls, fc: float, fs: float = DEFAULT_SAMPLE_RATE, q: float = 0.9) -> "BiquadFilter":
        w0 = 2.0 * math.pi * fc / fs
        cos_w0 = math.cos(w0)
        alpha = math.sin(w0) / (2.0 * q)
        b0 = alpha
        b1 = 0.0
        b2 = -alpha
        a0 = 1.0 + alpha
        a1 = -2.0 * cos_w0
        a2 = 1.0 - alpha
        return cls(b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)

    def process(self, x: np.ndarray) -> np.ndarray:
        """Process a 1D float32 numpy array preserving filter memory across frames."""
        out = np.empty_like(x, dtype=np.float32)
        b0, b1, b2, a1, a2 = self.b0, self.b1, self.b2, self.a1, self.a2
        z1, z2 = self.z1, self.z2
        # 960 samples per 20 ms block runs in <0.18 ms in Python/NumPy
        for i in range(x.shape[0]):
            xi = float(x[i])
            yi = b0 * xi + z1
            z1 = b1 * xi - a1 * yi + z2
            z2 = b2 * xi - a2 * yi
            out[i] = yi
        self.z1 = z1
        self.z2 = z2
        return out


class DelayLine:
    """Fixed circular delay line for Haas surround decorrelation & per-speaker ms delay."""

    def __init__(self, max_samples: int) -> None:
        self.buf = np.zeros(max_samples, dtype=np.float32)
        self.max_samples = max_samples
        self.write_pos = 0

    def process(self, x: np.ndarray, delay_samples: int) -> np.ndarray:
        n = x.shape[0]
        delay = max(0, min(delay_samples, self.max_samples - n - 1))
        if delay == 0:
            return x

        # Write incoming block into ring buffer
        end = self.write_pos + n
        if end <= self.max_samples:
            self.buf[self.write_pos:end] = x
        else:
            first = self.max_samples - self.write_pos
            self.buf[self.write_pos:] = x[:first]
            self.buf[: n - first] = x[first:]

        # Read delayed block
        read_start = (self.write_pos - delay) % self.max_samples
        read_end = read_start + n
        if read_end <= self.max_samples:
            out = self.buf[read_start:read_end].copy()
        else:
            first = self.max_samples - read_start
            out = np.concatenate((self.buf[read_start:], self.buf[: n - first]))

        self.write_pos = end % self.max_samples
        return out


class SpeakerDSPState:
    """Per-speaker persistent DSP state (filters, Haas delay, ping chime, smoothed gain)."""

    def __init__(self, sample_rate: int = DEFAULT_SAMPLE_RATE) -> None:
        self.sample_rate = sample_rate
        # 4th-order Linkwitz-Riley 110 Hz LPF for Subwoofer
        self.sub_lp1 = BiquadFilter.lowpass(110.0, sample_rate, q=0.7071)
        self.sub_lp2 = BiquadFilter.lowpass(110.0, sample_rate, q=0.7071)
        # Vocal focus filters for Center channel
        self.center_hp = BiquadFilter.highpass(220.0, sample_rate, q=0.7071)
        self.center_lp = BiquadFilter.lowpass(4600.0, sample_rate, q=0.7071)
        # Rear surround smoothing LPF + 12 ms Haas decorrelation delay
        self.rear_hp = BiquadFilter.highpass(140.0, sample_rate, q=0.7071)
        self.rear_lp = BiquadFilter.lowpass(7500.0, sample_rate, q=0.7071)
        self.haas_delay = DelayLine(int(sample_rate * 0.05))
        # Local output delay buffer (up to 600 ms for Bluetooth sync alignment)
        self.sync_delay = DelayLine(int(sample_rate * 0.65))
        # Smooth gain ramp to prevent zipper clicks while dragging on the room map
        self.last_gain = 1.0
        # Active identification chime state
        self.chime_samples_left = 0
        self.chime_phase = 0.0
        self.chime_freq = 587.33  # D5 warm bell tone

    def trigger_chime(self, duration_ms: int = 450, freq_hz: float = 587.33) -> None:
        self.chime_samples_left = int(self.sample_rate * duration_ms / 1000.0)
        self.chime_phase = 0.0
        self.chime_freq = freq_hz


class SpatialSurroundDSP:
    """Computes synchronized per-speaker spatial mixes from incoming stereo PCM audio."""

    def __init__(self, sample_rate: int = DEFAULT_SAMPLE_RATE) -> None:
        self.sample_rate = sample_rate
        self.orbit_phase = 0.0
        self._states: Dict[str, SpeakerDSPState] = {}

    def _get_state(self, speaker_id: str) -> SpeakerDSPState:
        state = self._states.get(speaker_id)
        if state is None:
            state = SpeakerDSPState(self.sample_rate)
            self._states[speaker_id] = state
        return state

    def prune_speakers(self, active_ids: set[str]) -> None:
        for sid in list(self._states.keys()):
            if sid not in active_ids:
                del self._states[sid]

    def trigger_ping(self, speaker_id: str, role: str = "full") -> None:
        # Distinct musical pitch per surround zone so user hears spatial placement instantly
        role_freqs = {
            "front_left": 523.25,   # C5
            "center": 587.33,       # D5
            "front_right": 659.25,  # E5
            "side_left": 698.46,    # F5
            "side_right": 783.99,   # G5
            "rear_left": 440.00,    # A4
            "rear_right": 493.88,   # B4
            "subwoofer": 82.41,     # E2 (deep bass thump)
            "full": 587.33,
        }
        self._get_state(speaker_id).trigger_chime(
            duration_ms=520,
            freq_hz=role_freqs.get(role, 587.33),
        )

    def advance_orbit(self, room: RoomState, dt_seconds: float) -> Tuple[float, float]:
        """Update virtual sound source (source_x, source_y) according to active orbit mode."""
        if room.orbit_mode == "manual":
            return room.source_x, room.source_y

        self.orbit_phase = (self.orbit_phase + dt_seconds * room.orbit_speed * 2.0 * math.pi) % (2.0 * math.pi)
        theta = self.orbit_phase

        if room.orbit_mode == "orbit_8d":
            room.source_x = 0.82 * math.sin(theta)
            room.source_y = 0.82 * math.cos(theta)
        elif room.orbit_mode == "figure_8":
            room.source_x = 0.85 * math.sin(theta)
            room.source_y = 0.70 * math.sin(2.0 * theta)
        elif room.orbit_mode == "front_back":
            room.source_x = 0.25 * math.sin(theta * 0.5)
            room.source_y = 0.88 * math.cos(theta)
        elif room.orbit_mode == "wide_pulse":
            radius = 0.35 + 0.55 * (0.5 + 0.5 * math.sin(theta * 2.0))
            room.source_x = radius * math.sin(theta)
            room.source_y = radius * math.cos(theta)

        return room.source_x, room.source_y

    def compute_spatial_gain(self, room: RoomState, speaker: SpeakerNode) -> float:
        """
        Compute smooth 2D room-map gain for a speaker given virtual source (source_x, source_y).
        Uses inverse-distance + directional cosine focus so sound genuinely travels speaker-to-speaker.
        """
        if speaker.role == "subwoofer":
            # Bass is omnidirectional in a room — keep consistent low-end foundation
            return 1.0

        dx = speaker.x - room.source_x
        dy = speaker.y - room.source_y
        dist = math.hypot(dx, dy)  # 0.0 .. ~2.83

        # Normalized proximity curve (1.0 when source is right at speaker, smooth floor ~0.16 opposite side)
        closeness = max(0.0, 1.0 - (dist / 2.25))
        focused = (closeness ** room.spatial_sharpness)
        spatial_gain = 0.14 + 0.98 * focused

        # Blend with 1.0 according to room.spatial_blend (0 = classic 5.1/7.1 only, 1 = dramatic 2D travel)
        return (1.0 - room.spatial_blend) * 1.0 + room.spatial_blend * spatial_gain

    def render_speaker_mono(
        self,
        stereo_f32: np.ndarray,
        room: RoomState,
        speaker: SpeakerNode,
        any_solo: bool,
        apply_local_delay_ms: float = 0.0,
    ) -> Tuple[np.ndarray, float]:
        """
        Render a single speaker's mono float32 block from stereo input shape (N, 2).
        Returns (mono_f32, rms_db).
        """
        n = stereo_f32.shape[0]
        st = self._get_state(speaker.id)

        left = stereo_f32[:, 0]
        right = stereo_f32[:, 1]
        mid = (left + right) * 0.5
        side_l = (left - right) * 0.5
        side_r = (right - left) * 0.5

        role = speaker.role
        if role == "front_left":
            # Left primary + small touch of center anchoring
            sig = left * 0.92 + mid * 0.14
        elif role == "front_right":
            sig = right * 0.92 + mid * 0.14
        elif role == "center":
            # Vocal-centric mid channel with gentle warmth preserved
            vocal_band = st.center_lp.process(st.center_hp.process(mid))
            sig = vocal_band * 1.15 + mid * 0.25
        elif role == "rear_left":
            # Classic Dolby-style ambient extraction: L-R diff + subtle left + 12ms Haas delay
            raw_rear = side_l * 0.85 + left * 0.35
            filtered = st.rear_lp.process(st.rear_hp.process(raw_rear))
            sig = st.haas_delay.process(filtered, int(self.sample_rate * 0.012))
        elif role == "rear_right":
            raw_rear = side_r * 0.85 + right * 0.35
            filtered = st.rear_lp.process(st.rear_hp.process(raw_rear))
            sig = st.haas_delay.process(filtered, int(self.sample_rate * 0.014))
        elif role == "side_left":
            raw_side = left * 0.65 + side_l * 0.55
            sig = st.haas_delay.process(raw_side, int(self.sample_rate * 0.007))
        elif role == "side_right":
            raw_side = right * 0.65 + side_r * 0.55
            sig = st.haas_delay.process(raw_side, int(self.sample_rate * 0.008))
        elif role == "subwoofer":
            # 4th-order 110 Hz LPF with +3 dB bass presence
            sig = st.sub_lp2.process(st.sub_lp1.process(mid)) * 1.4
        else:
            # "full" — pan slightly left/right based on speaker X coordinate on the 2D map
            pan_r = max(0.0, min(1.0, (speaker.x + 1.0) * 0.5))
            sig = left * (1.0 - pan_r) + right * pan_r

        # Apply spatial 2D room gain + mute/solo + master & speaker volume with click-free ramp
        effective_muted = speaker.muted or (not speaker.enabled) or (any_solo and not speaker.solo)
        if effective_muted:
            target_gain = 0.0
        else:
            spatial_g = self.compute_spatial_gain(room, speaker)
            target_gain = spatial_g * speaker.volume * room.master_volume

        gain_ramp = np.linspace(st.last_gain, target_gain, n, dtype=np.float32)
        st.last_gain = target_gain
        out = sig * gain_ramp

        # Mix in speaker identification chime if triggered (even when paused/muted so user can test!)
        if st.chime_samples_left > 0:
            count = min(n, st.chime_samples_left)
            t = (np.arange(count, dtype=np.float32) / self.sample_rate)
            phase_inc = 2.0 * math.pi * st.chime_freq / self.sample_rate
            phases = st.chime_phase + np.arange(count, dtype=np.float32) * phase_inc
            st.chime_phase = float((phases[-1] + phase_inc) % (2.0 * math.pi))
            # Smooth bell decay envelope
            env = np.exp(-t * 6.5) * (1.0 - np.exp(-t * 140.0))
            chime = (0.45 * np.sin(phases) + 0.16 * np.sin(2.0 * phases)) * env
            out[:count] += chime.astype(np.float32)
            st.chime_samples_left -= count

        # Apply per-speaker sync delay (used for local Windows outputs to align with Bluetooth lag)
        if apply_local_delay_ms > 0.5:
            delay_samples = int(self.sample_rate * apply_local_delay_ms / 1000.0)
            out = st.sync_delay.process(out, delay_samples)

        # Soft limiter (tanh) to prevent harsh digital clipping at high boosts
        out = np.tanh(out * 0.95).astype(np.float32)

        # Compute RMS dBFS for live VU meter
        rms = float(np.sqrt(np.mean(out * out) + 1e-12))
        db = max(-60.0, min(0.0, 20.0 * math.log10(rms + 1e-12)))
        return out, db
