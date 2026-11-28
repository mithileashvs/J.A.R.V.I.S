"""VAD endpointing algorithm and configuration for J.A.R.V.I.S.

Provides the reference state machine and math matching the client-side
Web Audio API endpointing implementation:
1. Rolling pre-turn noise floor calibration (median of idle frames, ignoring frames > floor + 10).
2. Band-limited energy filtering (300 Hz - 3400 Hz).
3. Hysteresis (speech-start: floor + 8 with >= 2 frames; speech-end: floor + 4).
4. Minimum speech duration (>= 250ms; discards shorter clicks/coughs).
5. Adaptive silence hangover (700ms for speech < 4s, 1100ms for speech >= 4s).
6. 35s hard cap with truncated flag.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import List, Optional


@dataclass
class VadConfig:
    start_delta: float = 8.0
    end_delta: float = 4.0
    hangover_short_ms: int = 700
    hangover_long_ms: int = 1100
    hangover_decisive_ms: int = 400
    long_speech_threshold_ms: int = 4000
    min_speech_ms: int = 250
    max_record_ms: int = 35000
    sample_interval_ms: int = 50
    history_frames: int = 40
    initial_floor: float = 10.0


@dataclass
class VadFrameResult:
    action: str  # "none", "endpoint", "discard", "cap"
    state: str   # "idle", "hearing", "paused", "sending"
    truncated: bool = False
    speech_duration_ms: float = 0.0
    silence_duration_ms: float = 0.0
    ambient_floor: float = 10.0


class JarvisVadEngine:
    def __init__(self, config: Optional[VadConfig] = None):
        self.config = config or VadConfig()
        self.idle_history: List[float] = []
        self.ambient_floor: float = self.config.initial_floor
        self.speech_active: bool = False
        self.speech_candidate_frames: int = 0
        self.speech_start_ms: float = 0.0
        self.speech_end_ms: float = 0.0
        self.silence_start_ms: float = 0.0
        self.turn_start_ms: float = 0.0
        self.state: str = "idle"

    def reset_turn(self, now_ms: float = 0.0) -> None:
        self.turn_start_ms = now_ms
        self.speech_active = False
        self.speech_candidate_frames = 0
        self.speech_start_ms = 0.0
        self.speech_end_ms = 0.0
        self.silence_start_ms = 0.0
        self.state = "idle"

    @staticmethod
    def compute_band_energy(
        frequency_data: List[int | float],
        sample_rate: int = 48000,
        fft_size: int = 256,
    ) -> float:
        if not frequency_data:
            return 0.0
        bin_width = sample_rate / fft_size
        min_bin = max(0, int(math.floor(300.0 / bin_width)))
        max_bin = min(len(frequency_data) - 1, int(math.ceil(3400.0 / bin_width)))
        if min_bin > max_bin:
            return 0.0
        selected = frequency_data[min_bin : max_bin + 1]
        return float(sum(selected) / len(selected)) if selected else 0.0

    def update_idle_floor(self, band_energy: float) -> float:
        # Ignore frames > current floor + 10 to avoid letting speech/clicks skew the baseline
        if len(self.idle_history) >= 5 and band_energy > (self.ambient_floor + 10.0):
            return self.ambient_floor
        self.idle_history.append(band_energy)
        if len(self.idle_history) > self.config.history_frames:
            self.idle_history.pop(0)
        sorted_vals = sorted(self.idle_history)
        n = len(sorted_vals)
        mid = n // 2
        if n % 2 == 0:
            self.ambient_floor = (sorted_vals[mid - 1] + sorted_vals[mid]) / 2.0
        else:
            self.ambient_floor = float(sorted_vals[mid])
        return self.ambient_floor

    def process_frame(self, band_energy: float, now_ms: float) -> VadFrameResult:
        cfg = self.config
        # 1. Hard cap check (35s)
        if self.turn_start_ms > 0 and (now_ms - self.turn_start_ms >= cfg.max_record_ms):
            self.state = "sending"
            return VadFrameResult(
                action="cap",
                state="sending",
                truncated=True,
                speech_duration_ms=max(0.0, now_ms - self.speech_start_ms) if self.speech_active else 0.0,
                ambient_floor=self.ambient_floor,
            )

        start_thresh = self.ambient_floor + cfg.start_delta
        end_thresh = self.ambient_floor + cfg.end_delta

        if not self.speech_active:
            if band_energy >= start_thresh:
                self.speech_candidate_frames += 1
                # Must sustain for >= 2 frames (~100ms) to avoid single-frame click triggers
                if self.speech_candidate_frames >= 2:
                    self.speech_active = True
                    self.speech_start_ms = now_ms - (self.speech_candidate_frames * cfg.sample_interval_ms)
                    self.speech_end_ms = now_ms
                    self.silence_start_ms = 0.0
                    self.state = "hearing"
                    return VadFrameResult(
                        action="none",
                        state="hearing",
                        speech_duration_ms=self.speech_candidate_frames * cfg.sample_interval_ms,
                        ambient_floor=self.ambient_floor,
                    )
            else:
                self.speech_candidate_frames = 0
                self.update_idle_floor(band_energy)
                self.state = "idle"
            return VadFrameResult(action="none", state=self.state, ambient_floor=self.ambient_floor)

        # In active speech turn: floor is frozen
        if band_energy >= end_thresh:
            self.speech_end_ms = now_ms
            self.silence_start_ms = 0.0
            self.state = "hearing"
            spoken_duration = max(0.0, self.speech_end_ms - self.speech_start_ms)
            return VadFrameResult(
                action="none",
                state="hearing",
                speech_duration_ms=spoken_duration,
                ambient_floor=self.ambient_floor,
            )
        else:
            if self.silence_start_ms == 0.0:
                self.silence_start_ms = now_ms
            self.state = "paused"
            silence_duration = now_ms - self.silence_start_ms
            spoken_duration = max(0.0, self.speech_end_ms - self.speech_start_ms)

            if spoken_duration >= cfg.long_speech_threshold_ms:
                hangover = cfg.hangover_long_ms
            elif band_energy <= (self.ambient_floor + 1.0) and spoken_duration >= 800:
                hangover = getattr(cfg, "hangover_decisive_ms", 400)
            else:
                hangover = cfg.hangover_short_ms

            if silence_duration >= hangover:
                # Minimum speech check (250ms)
                if spoken_duration < cfg.min_speech_ms:
                    self.speech_active = False
                    self.speech_candidate_frames = 0
                    self.state = "idle"
                    return VadFrameResult(
                        action="discard",
                        state="idle",
                        speech_duration_ms=spoken_duration,
                        silence_duration_ms=silence_duration,
                        ambient_floor=self.ambient_floor,
                    )
                self.speech_active = False
                self.state = "sending"
                return VadFrameResult(
                    action="endpoint",
                    state="sending",
                    speech_duration_ms=spoken_duration,
                    silence_duration_ms=silence_duration,
                    ambient_floor=self.ambient_floor,
                )

            return VadFrameResult(
                action="none",
                state="paused",
                speech_duration_ms=spoken_duration,
                silence_duration_ms=silence_duration,
                ambient_floor=self.ambient_floor,
            )
