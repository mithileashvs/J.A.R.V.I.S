"""
app/core/device_tracker.py - Multi-Device Activity & Audible Notification Arbitration.

Tracks recent interaction times for 'laptop' and 'phone' to prevent dual audible alerts
when reminders and timers trigger.
"""

import time
import threading
from typing import Dict, Any, Optional

_lock = threading.Lock()
_device_activity: Dict[str, float] = {
    "laptop": time.time(),
}


def record_device_activity(device: str = "laptop") -> None:
    """Record that a device was interacted with by the user."""
    dev = (device or "laptop").lower().strip()
    with _lock:
        _device_activity[dev] = time.time()


def get_device_last_seen() -> Dict[str, float]:
    """Return a copy of recent interaction timestamps."""
    with _lock:
        return dict(_device_activity)


def resolve_delivery_target(window_seconds: float = 60.0, now_ts: Optional[float] = None) -> Dict[str, Any]:
    """
    Arbitrate which device delivers the audible alert when a reminder/timer is due.

    Rules (Phase 4 Task 3 & docs/SYNC_PROTOCOL.md):
    - If both phone and laptop are connected/active within window_seconds (default 60s),
      the primary (audible) is whichever device the user interacted with most recently.
      The secondary device receives a silent/visual notification only, NOT spoken TTS.
    - If only one device is active within window_seconds, that device is audible.
    - If neither device was active in the window, default audible alert to 'laptop'.
    """
    now = now_ts or time.time()
    with _lock:
        laptop_ts = _device_activity.get("laptop", 0.0)
        phone_ts = _device_activity.get("phone", 0.0)

    laptop_active = (now - laptop_ts) <= window_seconds
    phone_active = (now - phone_ts) <= window_seconds

    if laptop_active and phone_active:
        if phone_ts > laptop_ts:
            return {
                "audible_device": "phone",
                "silent_devices": ["laptop"],
                "reason": "Both active; phone was interacted with more recently.",
            }
        else:
            return {
                "audible_device": "laptop",
                "silent_devices": ["phone"],
                "reason": "Both active; laptop was interacted with more recently.",
            }
    elif phone_active:
        return {
            "audible_device": "phone",
            "silent_devices": ["laptop"] if laptop_ts > 0 else [],
            "reason": "Only phone was active in the last 60s.",
        }
    else:
        # Laptop active or fallback default
        return {
            "audible_device": "laptop",
            "silent_devices": ["phone"] if phone_active else [],
            "reason": "Laptop is active or default primary.",
        }
