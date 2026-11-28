"""
tests/unit/test_phase45_stt_device.py - Unit tests for STT device configuration, VRAM headroom guard, and CPU fallback.

Verifies Item G requirements:
1. Config STT_DEVICE supports auto, cuda, cpu.
2. VRAM guard prevents loading on GPU if free VRAM < 1.5 GB (1500 MiB).
3. 8B fallback model active prevents loading on GPU.
4. Automatic fallback to CPU occurs when CUDA libraries or devices are missing.
"""

import pytest
from unittest.mock import MagicMock
from app.voice.local_voice_service import LocalVoiceService, resolve_stt_device, get_free_vram_mib


def test_stt_device_explicit_cpu(monkeypatch):
    """When STT_DEVICE is set to 'cpu', resolver returns ('cpu', 'int8')."""
    monkeypatch.setenv("STT_DEVICE", "cpu")
    dev, compute = resolve_stt_device("cpu")
    assert dev == "cpu"
    assert compute == "int8"


def test_stt_device_vram_guard_below_1500_mib(monkeypatch):
    """When free VRAM is below 1500 MiB (1.5 GB), resolver falls back to CPU."""
    monkeypatch.setenv("STT_DEVICE", "auto")
    monkeypatch.setattr("app.voice.local_voice_service.get_free_vram_mib", lambda: 1200.0)

    dev, compute = resolve_stt_device("auto")
    assert dev == "cpu"
    assert compute == "int8"


def test_stt_device_8b_fallback_forces_cpu(monkeypatch):
    """When the 8B fallback model is active, Whisper must use CPU to protect VRAM."""
    monkeypatch.setenv("STT_DEVICE", "auto")
    monkeypatch.setenv("ACTIVE_MODEL", "llama3.1:8b")
    monkeypatch.setattr("app.voice.local_voice_service.get_free_vram_mib", lambda: 3000.0)

    dev, compute = resolve_stt_device("auto")
    assert dev == "cpu"
    assert compute == "int8"


def test_stt_device_cuda_missing_fallback(monkeypatch):
    """When ctranslate2 reports no CUDA devices, resolver falls back to CPU."""
    monkeypatch.setenv("STT_DEVICE", "cuda")
    monkeypatch.setattr("app.voice.local_voice_service.get_free_vram_mib", lambda: 3500.0)
    monkeypatch.setattr("ctranslate2.get_cuda_device_count", lambda: 0)

    dev, compute = resolve_stt_device("cuda")
    assert dev == "cpu"
    assert compute == "int8"


@pytest.mark.asyncio
async def test_initialize_cuda_runtime_failure_falls_back_to_cpu(monkeypatch):
    """When WhisperModel initialization on CUDA throws an exception (e.g. missing DLLs), it must automatically fallback to CPU."""
    import faster_whisper

    call_count = {"cuda": 0, "cpu": 0}

    def mock_whisper_init(model_size, device="cpu", compute_type="default", **kwargs):
        if device == "cuda":
            call_count["cuda"] += 1
            raise RuntimeError("Library cublas64_12.dll is not found")
        call_count["cpu"] += 1
        mock_m = MagicMock()
        mock_m.transcribe.return_value = ([], MagicMock())
        return mock_m

    monkeypatch.setattr(faster_whisper, "WhisperModel", mock_whisper_init)
    monkeypatch.setattr("app.voice.local_voice_service.get_free_vram_mib", lambda: 3000.0)
    monkeypatch.setattr("ctranslate2.get_cuda_device_count", lambda: 1)

    svc = LocalVoiceService(device="cuda", compute_type="float16")
    ready = await svc.initialize()
    assert ready is True
    assert svc.device == "cpu"
    assert call_count["cuda"] == 1
    assert call_count["cpu"] == 1


def test_stt_device_cublas_missing_guard_falls_back_to_cpu(monkeypatch):
    """When CUDA device is present but cuBLAS DLLs are missing, resolver cleanly falls back to CPU."""
    monkeypatch.setenv("STT_DEVICE", "auto")
    monkeypatch.setattr("app.voice.local_voice_service.get_free_vram_mib", lambda: 4000.0)
    monkeypatch.setattr("ctranslate2.get_cuda_device_count", lambda: 1)
    monkeypatch.setattr("app.voice.local_voice_service.check_cuda_runtime_loadable", lambda: False)

    dev, compute = resolve_stt_device("auto")
    assert dev == "cpu"
    assert compute == "int8"


def test_stt_device_cublas_available_selects_cuda(monkeypatch):
    """When CUDA device is present, VRAM is sufficient, and cuBLAS DLLs load, resolver selects CUDA."""
    monkeypatch.setenv("STT_DEVICE", "auto")
    monkeypatch.setattr("app.voice.local_voice_service.get_free_vram_mib", lambda: 4000.0)
    monkeypatch.setattr("ctranslate2.get_cuda_device_count", lambda: 1)
    monkeypatch.setattr("app.voice.local_voice_service.check_cuda_runtime_loadable", lambda: True)

    dev, compute = resolve_stt_device("auto")
    assert dev == "cuda"
    assert compute == "float16"


@pytest.mark.asyncio
async def test_transcribe_cuda_runtime_failure_hot_reloads_to_cpu(monkeypatch):
    """When in-flight transcription throws a CUDA/cuBLAS RuntimeError, it hot-reloads to CPU and retries."""
    import faster_whisper

    call_history = []

    class MockSegment:
        text = "Hello world"
        avg_logprob = -0.2
        no_speech_prob = 0.05

    class MockInfo:
        duration = 1.5

    class FailingCudaModel:
        def transcribe(self, *args, **kwargs):
            call_history.append("cuda_transcribe")
            raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")

    class WorkingCpuModel:
        def transcribe(self, *args, **kwargs):
            call_history.append("cpu_transcribe")
            return ([MockSegment()], MockInfo())

    def mock_whisper_factory(size, device="cpu", compute_type="int8", **kwargs):
        if device == "cuda":
            return FailingCudaModel()
        return WorkingCpuModel()

    monkeypatch.setattr(faster_whisper, "WhisperModel", mock_whisper_factory)

    svc = LocalVoiceService(device="cuda", compute_type="float16")
    svc._whisper_model = FailingCudaModel()

    res = await svc._transcribe_local_whisper(b"\x00" * 3200, format_hint="raw")
    assert "Hello world" in str(res)
    assert svc.device == "cpu"
    assert "cuda_transcribe" in call_history
    assert "cpu_transcribe" in call_history
