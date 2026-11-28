"""
app/core/concurrency.py - Resource bounds and concurrency controls for J.A.R.V.I.S.
Guarantees the system operates safely within RTX 4050 (6GB VRAM) and Windows host limits.
"""

import os
import time
import uuid
import logging
import threading
import asyncio
from typing import Optional, Callable, Any, Set

logger = logging.getLogger(__name__)

# Bounded concurrency limits
# Target: RTX 4050 (6GB VRAM)
# Conservative default is 1 concurrent local LLM inference unless explicitly configured otherwise (JAR-037).
MAX_CONCURRENT_LOCAL_INFERENCE = int(os.getenv("JARVIS_MAX_CONCURRENT_LOCAL_INFERENCE", "1"))
MAX_PENDING_INFERENCE_REQUESTS = int(os.getenv("JARVIS_MAX_PENDING_INFERENCE", "5"))

# At most 4 concurrent cloud API requests (rate limit protection)
MAX_CONCURRENT_CLOUD_INFERENCE = int(os.getenv("JARVIS_MAX_CONCURRENT_CLOUD_INFERENCE", "4"))

# At most 2 concurrent document extractions (CPU & memory protection)
MAX_CONCURRENT_DOC_PROCESSING = int(os.getenv("JARVIS_MAX_CONCURRENT_DOC_PROCESSING", "2"))
MAX_PENDING_DOC_REQUESTS = int(os.getenv("JARVIS_MAX_PENDING_DOCS", "5"))

# At most 2 concurrent voice synthesis / transcriptions (Whisper / Piper VRAM protection)
MAX_CONCURRENT_VOICE_PROCESSING = int(os.getenv("JARVIS_MAX_CONCURRENT_VOICE_PROCESSING", "2"))


# Threading semaphores for thread-pool / sync executor protection
_LOCAL_INFERENCE_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_LOCAL_INFERENCE)
_CLOUD_INFERENCE_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_CLOUD_INFERENCE)
_DOC_PROCESSING_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_DOC_PROCESSING)
_VOICE_PROCESSING_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_VOICE_PROCESSING)

# Pending request queues and worker tracking (JAR-036 & JAR-037)
_pending_inference_waiters = 0
_inference_lock = threading.Lock()

_pending_doc_waiters = 0
_doc_lock = threading.Lock()

_worker_tracker_lock = threading.Lock()
_active_tracked_workers: Set[str] = set()


def get_active_worker_count() -> int:
    """Return count of currently executing tracked worker threads."""
    with _worker_tracker_lock:
        return len(_active_tracked_workers)


def acquire_local_inference_slot(timeout: Optional[float] = 30.0) -> bool:
    """Acquire a slot for local model execution with bounded pending queue."""
    global _pending_inference_waiters
    with _inference_lock:
        if _pending_inference_waiters >= MAX_PENDING_INFERENCE_REQUESTS:
            logger.warning(f"[concurrency] Inference queue full ({_pending_inference_waiters} pending).")
            raise RuntimeError(
                f"Inference queue full ({_pending_inference_waiters} requests pending). "
                "System is busy processing prior local inference."
            )
        _pending_inference_waiters += 1

    try:
        return _LOCAL_INFERENCE_SEMAPHORE.acquire(timeout=timeout if timeout is not None else -1)
    finally:
        with _inference_lock:
            _pending_inference_waiters = max(0, _pending_inference_waiters - 1)


def release_local_inference_slot() -> None:
    """Release a slot for local model execution."""
    try:
        _LOCAL_INFERENCE_SEMAPHORE.release()
    except ValueError:
        pass


class LocalInferenceGuard:
    """Context manager for local model inference throttling with bounded pending queue."""
    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout
        self.acquired = False

    def __enter__(self):
        self.acquired = acquire_local_inference_slot(self.timeout)
        if not self.acquired:
            raise TimeoutError(f"Local inference queue busy (exceeded {self.timeout}s waiting for VRAM slot).")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.acquired:
            self.acquired = False
            release_local_inference_slot()


class CloudInferenceGuard:
    """Context manager for cloud model inference throttling."""
    def __init__(self, timeout: float = 20.0):
        self.timeout = timeout
        self.acquired = False

    def __enter__(self):
        self.acquired = _CLOUD_INFERENCE_SEMAPHORE.acquire(timeout=self.timeout)
        if not self.acquired:
            raise TimeoutError(f"Cloud inference queue busy (exceeded {self.timeout}s).")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.acquired:
            self.acquired = False
            try:
                _CLOUD_INFERENCE_SEMAPHORE.release()
            except ValueError:
                pass


class DocProcessingGuard:
    """Context manager for document parsing throttling with bounded pending queue."""
    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout
        self.acquired = False

    def __enter__(self):
        global _pending_doc_waiters
        with _doc_lock:
            if _pending_doc_waiters >= MAX_PENDING_DOC_REQUESTS:
                raise RuntimeError(
                    f"Document processing queue full ({_pending_doc_waiters} pending). "
                    "System is busy processing prior documents."
                )
            _pending_doc_waiters += 1

        try:
            self.acquired = _DOC_PROCESSING_SEMAPHORE.acquire(timeout=self.timeout)
            if not self.acquired:
                raise TimeoutError(f"Document processing queue busy (exceeded {self.timeout}s).")
            return self
        finally:
            with _doc_lock:
                _pending_doc_waiters = max(0, _pending_doc_waiters - 1)

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.acquired:
            self.acquired = False
            try:
                _DOC_PROCESSING_SEMAPHORE.release()
            except ValueError:
                pass


class VoiceProcessingGuard:
    """Context manager for voice processing throttling."""
    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout
        self.acquired = False

    def __enter__(self):
        self.acquired = _VOICE_PROCESSING_SEMAPHORE.acquire(timeout=self.timeout)
        if not self.acquired:
            raise TimeoutError(f"Voice processing queue busy (exceeded {self.timeout}s).")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.acquired:
            self.acquired = False
            try:
                _VOICE_PROCESSING_SEMAPHORE.release()
            except ValueError:
                pass


async def run_tracked_worker(
    semaphore: threading.BoundedSemaphore,
    fn: Callable[..., Any],
    *args: Any,
    timeout: float = 15.0,
    **kwargs: Any,
) -> Any:
    """
    JAR-036: Executes a blocking synchronous function in a worker thread while guaranteeing:
    1. The resource semaphore is held until the thread ACTUALLY finishes (even if asyncio times out).
    2. Cancellation sets a stop event so late results are discarded.
    3. Repeated timeouts cannot cause uncontrolled worker thread accumulation.
    """
    acquired = semaphore.acquire(timeout=timeout)
    if not acquired:
        raise TimeoutError(f"Resource queue busy (exceeded {timeout}s waiting for execution slot).")

    worker_id = uuid.uuid4().hex[:8]
    cancel_event = threading.Event()
    result_container = {"result": None, "error": None, "completed": False}

    with _worker_tracker_lock:
        _active_tracked_workers.add(worker_id)

    def _thread_wrapper():
        try:
            if cancel_event.is_set():
                return
            res = fn(*args, **kwargs)
            if not cancel_event.is_set():
                result_container["result"] = res
                result_container["completed"] = True
        except Exception as err:
            result_container["error"] = err
        finally:
            with _worker_tracker_lock:
                _active_tracked_workers.discard(worker_id)
            try:
                semaphore.release()
            except ValueError:
                pass

    loop = asyncio.get_running_loop()
    worker_future = loop.run_in_executor(None, _thread_wrapper)

    try:
        await asyncio.wait_for(asyncio.wrap_future(worker_future), timeout=timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
        cancel_event.set()
        logger.warning(
            f"[concurrency] Tracked worker {worker_id} timed out or was cancelled. "
            "Resource slot remains held until thread actually finishes."
        )
        raise TimeoutError(f"Operation timed out after {timeout}s.") from exc

    if result_container.get("error"):
        raise result_container["error"]

    if not result_container.get("completed"):
        raise TimeoutError("Worker did not complete successfully.")

    return result_container["result"]

