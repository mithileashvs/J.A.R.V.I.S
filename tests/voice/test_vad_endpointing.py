"""Tests for client-aligned VAD endpointing state machine and band filtering."""

import pytest
from app.voice.vad_endpointing import JarvisVadEngine, VadConfig, VadFrameResult


def test_band_energy_filters_low_freq_fan_whine():
    """Ensure frequencies below 300 Hz (fan hum, AC rumble) are filtered out."""
    # 48000 Hz sample rate, 256 fftSize -> binWidth = 187.5 Hz
    # Bin 0: 0 - 187.5 Hz (fan hum)
    # Bin 1: 187.5 - 375 Hz (starts around 300 Hz)
    bins = [0.0] * 128
    bins[0] = 80.0  # Intense low-frequency fan whine at 100 Hz

    energy = JarvisVadEngine.compute_band_energy(bins, sample_rate=48000, fft_size=256)
    # Bin 0 should be completely excluded from 300-3400 Hz range
    assert energy == 0.0


def test_band_energy_filters_high_freq_click():
    """Ensure frequencies above 3400 Hz (key clicks, high treble) are filtered out."""
    bins = [0.0] * 128
    # 3400 / 187.5 = 18.1 -> max_bin = 19
    # Bin 30 corresponds to ~5600 Hz (keyboard click)
    bins[30] = 95.0

    energy = JarvisVadEngine.compute_band_energy(bins, sample_rate=48000, fft_size=256)
    assert energy == 0.0


def test_band_energy_captures_voice_frequency():
    """Ensure frequencies in speech range (300-3400 Hz) are captured."""
    bins = [0.0] * 128
    # Bin 5 corresponds to ~937 Hz (vowel formant)
    bins[5] = 60.0

    energy = JarvisVadEngine.compute_band_energy(bins, sample_rate=48000, fft_size=256)
    assert energy > 0.0
    # Mean across 19 speech bins (bins 1 to 19): 60 / 19 = 3.15
    assert 3.0 <= energy <= 4.0


def test_rolling_idle_floor_median_and_spike_rejection():
    """Rolling idle noise floor computes median and rejects transient spikes > floor + 10."""
    engine = JarvisVadEngine(VadConfig(initial_floor=10.0, history_frames=10))

    # Feed 10 steady idle frames around 12.0
    for _ in range(10):
        engine.update_idle_floor(12.0)
    assert engine.ambient_floor == 12.0

    # Inject a sudden transient click/spike of 35.0 (greater than 12 + 10 = 22)
    engine.update_idle_floor(35.0)
    # Floor should NOT be corrupted by the spike
    assert engine.ambient_floor == 12.0


def test_hysteresis_and_2frame_onset():
    """Speech onset requires >= 2 consecutive frames > start_delta to prevent single-frame triggers."""
    cfg = VadConfig(start_delta=8.0, initial_floor=10.0, sample_interval_ms=50)
    engine = JarvisVadEngine(cfg)
    engine.ambient_floor = 10.0  # start threshold is 18.0

    # Frame 1: energy 20.0 (above threshold 18.0)
    res1 = engine.process_frame(20.0, now_ms=100.0)
    assert res1.state == "idle"
    assert engine.speech_active is False
    assert engine.speech_candidate_frames == 1

    # Frame 2: energy 20.0 -> sustains speech
    res2 = engine.process_frame(20.0, now_ms=150.0)
    assert res2.state == "hearing"
    assert engine.speech_active is True

    # If an isolated single frame spike occurs:
    engine.reset_turn()
    engine.ambient_floor = 10.0
    res_isolated = engine.process_frame(25.0, now_ms=200.0)
    assert res_isolated.state == "idle"
    # Followed by idle energy:
    res_next = engine.process_frame(10.0, now_ms=250.0)
    assert res_next.state == "idle"
    assert engine.speech_active is False
    assert engine.speech_candidate_frames == 0


def test_short_transient_cough_discarded():
    """Speech under min_speech_ms (250ms) is discarded rather than triggering endpoint."""
    cfg = VadConfig(min_speech_ms=250, hangover_short_ms=700, sample_interval_ms=50)
    engine = JarvisVadEngine(cfg)
    engine.ambient_floor = 10.0

    # 2 frames to trigger speech onset
    engine.process_frame(25.0, now_ms=100.0)
    engine.process_frame(25.0, now_ms=150.0)
    assert engine.speech_active is True

    # User coughs briefly: 1 more frame at 200ms (total speech duration ~150ms)
    engine.process_frame(25.0, now_ms=200.0)

    # Energy drops to silence (< floor + 4 = 14)
    engine.process_frame(10.0, now_ms=250.0)

    # Advance time through short hangover (700ms)
    res_final = engine.process_frame(10.0, now_ms=250.0 + 750.0)

    # Because total speech duration was ~150ms (< 250ms), action must be "discard"
    assert res_final.action == "discard"
    assert res_final.state == "idle"
    assert engine.speech_active is False


def test_short_utterance_hangover_700ms():
    """Short utterance (< 4s) endpoints after 700ms of silence."""
    cfg = VadConfig(
        hangover_short_ms=700,
        hangover_long_ms=1100,
        long_speech_threshold_ms=4000,
        min_speech_ms=250,
    )
    engine = JarvisVadEngine(cfg)
    engine.ambient_floor = 10.0

    # 1. Start speech
    engine.process_frame(22.0, now_ms=100.0)
    engine.process_frame(22.0, now_ms=150.0)

    # 2. Speak for 1500ms (1.5s total speech)
    now = 150.0
    for _ in range(30):
        now += 50.0
        engine.process_frame(22.0, now_ms=now)

    # 3. Speech ends, silence begins
    silence_start = now
    res_endpoint = None
    for step in range(50, 850, 50):
        t = silence_start + step
        res = engine.process_frame(10.0, now_ms=t)
        if step == 500:
            # At 500ms, should be "paused" and NOT endpoint yet
            assert res.state == "paused"
            assert res.action == "none"
        if res.action == "endpoint":
            res_endpoint = res
            break

    assert res_endpoint is not None
    assert res_endpoint.action == "endpoint"
    assert res_endpoint.state == "sending"
    assert res_endpoint.truncated is False


def test_long_utterance_adaptive_hangover_survives_mid_pause():
    """Long utterance (>= 4s) adapts hangover to 1100ms and survives 600ms mid-utterance pause."""
    cfg = VadConfig(
        hangover_short_ms=700,
        hangover_long_ms=1100,
        long_speech_threshold_ms=4000,
        min_speech_ms=250,
    )
    engine = JarvisVadEngine(cfg)
    engine.ambient_floor = 10.0

    # 1. Start speech
    engine.process_frame(22.0, now_ms=100.0)
    engine.process_frame(22.0, now_ms=150.0)

    # 2. Speak continuously for 4500ms (4.5s)
    now = 150.0
    for _ in range(90):
        now += 50.0
        engine.process_frame(22.0, now_ms=now)

    # 3. User pauses mid-sentence for 600ms
    pause_start = now
    for step in range(50, 650, 50):
        res_pause = engine.process_frame(10.0, now_ms=pause_start + step)
        # Since speech was > 4s, hangover is 1100ms. 600ms pause must NOT trigger endpoint!
        assert res_pause.state == "paused"
        assert res_pause.action == "none"

    # 4. User resumes speaking at 650ms
    res_resume = engine.process_frame(22.0, now_ms=pause_start + 650.0)
    assert res_resume.state == "hearing"
    assert res_resume.action == "none"

    # 5. User speaks 500ms more, then stops
    now = pause_start + 650.0
    for _ in range(10):
        now += 50.0
        engine.process_frame(22.0, now_ms=now)

    # 6. Final silence exceeds 1100ms
    final_silence_start = now
    res_endpoint = None
    for step in range(50, 1250, 50):
        res = engine.process_frame(10.0, now_ms=final_silence_start + step)
        if step < 1100:
            assert res.state == "paused"
            assert res.action == "none"
        if res.action == "endpoint":
            res_endpoint = res
            break

    assert res_endpoint is not None
    assert res_endpoint.action == "endpoint"
    assert res_endpoint.state == "sending"


def test_35s_hard_cap_sets_truncated():
    """Reaching the 35s hard cap forces turn finish with truncated=True."""
    cfg = VadConfig(max_record_ms=35000)
    engine = JarvisVadEngine(cfg)
    engine.reset_turn(now_ms=1000.0)

    # Speech active at 1100ms
    engine.process_frame(22.0, now_ms=1100.0)
    engine.process_frame(22.0, now_ms=1150.0)

    # Advance time to 36001ms (35001ms elapsed since turn_start_ms=1000.0)
    res_cap = engine.process_frame(22.0, now_ms=36001.0)
    assert res_cap.action == "cap"
    assert res_cap.state == "sending"
    assert res_cap.truncated is True
