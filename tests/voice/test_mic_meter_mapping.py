"""
tests/voice/test_mic_meter_mapping.py

Unit tests for Microphone Level Meter dBFS time-domain RMS mapping:
1. Time-domain RMS computed in dBFS.
2. Mapping from -60 dBFS .. 0 dBFS to 0% .. 100%.
3. Red indicator activated ONLY when peak > -3 dBFS.
"""

import math
import subprocess
from pathlib import Path
import numpy as np
import pytest


def test_meter_function_present_in_app_js():
    content = Path("frontend/app.js").read_text(encoding="utf-8")
    assert "computeDbfsMetrics" in content, "frontend/app.js must define computeDbfsMetrics"


def test_dbfs_meter_mapping_logic_in_python():
    """Verify reference python implementation of dBFS mapping."""
    def compute_metrics(samples: np.ndarray):
        peak = float(np.max(np.abs(samples)))
        rms = float(np.sqrt(np.mean(samples ** 2)))
        rms_dbfs = 20 * math.log10(rms) if rms > 0 else -100.0
        peak_dbfs = 20 * math.log10(peak) if peak > 0 else -100.0
        pct = max(0, min(100, round(((rms_dbfs - (-60.0)) / 60.0) * 100)))
        is_red = peak_dbfs > -3.0
        return rms_dbfs, peak_dbfs, pct, is_red

    # 1. Pure silence
    _, _, pct_silence, red_silence = compute_metrics(np.zeros(1000))
    assert pct_silence == 0
    assert not red_silence

    # 2. -60 dBFS sine wave (amplitude 10^(-60/20) = 0.001)
    tone_neg60 = 0.001 * np.sin(2 * np.pi * 1000 * np.arange(16000) / 16000)
    rms_60, _, pct_60, red_60 = compute_metrics(tone_neg60)
    assert pct_60 <= 1
    assert not red_60

    # 3. Normal speech level (~ -23 dBFS RMS, peak -20 dBFS)
    # RMS = 10^(-23/20) = 0.0708, Peak = 0.1
    tone_speech = 0.1 * np.sin(2 * np.pi * 500 * np.arange(16000) / 16000)
    _, peak_speech, pct_speech, red_speech = compute_metrics(tone_speech)
    assert 55 <= pct_speech <= 65, f"Normal speech should map to ~62%, got {pct_speech}%"
    assert not red_speech, "Normal speech must NOT be red"

    # 4. Loud signal below clipping threshold (Peak = -4 dBFS = 0.631)
    tone_loud_safe = 0.631 * np.sin(2 * np.pi * 1000 * np.arange(16000) / 16000)
    _, peak_safe, _, red_safe = compute_metrics(tone_loud_safe)
    assert peak_safe < -3.0
    assert not red_safe, "Peak <= -3 dBFS must NOT trigger red"

    # 5. Overdrive / Clipping signal (Peak = -1 dBFS = 0.891)
    tone_clip = 0.891 * np.sin(2 * np.pi * 1000 * np.arange(16000) / 16000)
    _, peak_clip, _, red_clip = compute_metrics(tone_clip)
    assert peak_clip > -3.0
    assert red_clip, "Peak > -3 dBFS MUST trigger red"


def test_frontend_js_compute_dbfs_metrics_node():
    """Verify the exact JavaScript computeDbfsMetrics function in Node."""
    js_code = """
    const fs = require('fs');
    const path = require('path');
    const vm = require('vm');

    const appJs = fs.readFileSync(path.join(__dirname, 'frontend', 'app.js'), 'utf8');
    const ctx = vm.createContext({
        window: {},
        document: { getElementById: () => null, createElement: () => ({ appendChild: () => {}, classList: { add: ()=>{}, remove: ()=>{} }, dataset: {}, style: {} }), addEventListener: () => {} },
        location: { protocol: 'http:', host: 'localhost:8000', hostname: 'localhost', port: '8000', href: 'http://localhost:8000/' },
        navigator: { userAgent: 'test' },
        console: console,
        performance: { now: () => Date.now() },
        localStorage: { getItem: () => null, setItem: () => null },
    });
    ctx.window = ctx;
    new vm.Script(appJs).runInContext(ctx);

    if (typeof ctx.computeDbfsMetrics !== 'function') {
        console.error('FAIL: computeDbfsMetrics not defined on context');
        process.exit(1);
    }

    // Test silence
    const silence = new Float32Array(1000);
    const mSilence = ctx.computeDbfsMetrics(silence);
    if (mSilence.pct !== 0 || mSilence.isPeakRed !== false) {
        console.error('FAIL silence:', mSilence);
        process.exit(2);
    }

    // Test speaking level (amplitude 0.1, RMS ~0.0707 = -23 dBFS)
    const speech = new Float32Array(16000);
    for (let i = 0; i < 16000; i++) speech[i] = 0.1 * Math.sin(2 * Math.PI * 500 * i / 16000);
    const mSpeech = ctx.computeDbfsMetrics(speech);
    if (mSpeech.pct < 55 || mSpeech.pct > 65 || mSpeech.isPeakRed !== false) {
        console.error('FAIL speech:', mSpeech);
        process.exit(3);
    }

    // Test peak > -3 dBFS (amplitude 0.9 = -0.91 dBFS)
    const clip = new Float32Array(16000);
    for (let i = 0; i < 16000; i++) clip[i] = 0.9 * Math.sin(2 * Math.PI * 1000 * i / 16000);
    const mClip = ctx.computeDbfsMetrics(clip);
    if (mClip.isPeakRed !== true || mClip.pct < 90) {
        console.error('FAIL clip:', mClip);
        process.exit(4);
    }

    console.log('SUCCESS: JS computeDbfsMetrics verified');
    """
    res = subprocess.run(["node", "-e", js_code], capture_output=True, text=True)
    assert res.returncode == 0, f"Node test failed (exit {res.returncode}):\n{res.stdout}\n{res.stderr}"
    assert "SUCCESS" in res.stdout
