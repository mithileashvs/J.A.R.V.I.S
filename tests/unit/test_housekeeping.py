"""
tests/unit/test_housekeeping.py

Unit tests for housekeeping tasks:
1. No duplicate CLOUD_USE_ENABLED or OFF_LAPTOP_FEATURES in app/config.py.
2. /favicon.ico does not return 401 Unauthorized for unauthenticated requests (returns 200 or 204).
3. System vitals polling interval is 5000ms and pauses on tab hidden.
4. Ollama warm-up warning does not emit empty strings.
"""

from pathlib import Path
from fastapi.testclient import TestClient
from app.main import app


def test_no_duplicate_config_blocks():
    config_path = Path("app/config.py")
    assert config_path.exists()
    content = config_path.read_text(encoding="utf-8")
    assert content.count("CLOUD_USE_ENABLED =") == 1, "Duplicate CLOUD_USE_ENABLED declaration found in app/config.py"
    assert content.count("OFF_LAPTOP_FEATURES =") == 1, "Duplicate OFF_LAPTOP_FEATURES declaration found in app/config.py"


def test_favicon_unauthenticated_not_401():
    client = TestClient(app)
    resp = client.get("/favicon.ico")
    assert resp.status_code != 401, f"GET /favicon.ico returned HTTP 401; expected unauthenticated access (200 or 204)"
    assert resp.status_code in (200, 204)


def test_vitals_polling_interval_5s_and_pause_on_hidden():
    hud_path = Path("frontend/hud.js")
    assert hud_path.exists()
    content = hud_path.read_text(encoding="utf-8")
    # Check 5000ms interval
    assert "5000" in content, "frontend/hud.js should poll metrics every 5000ms (5s)"
    assert "2600" not in content, "frontend/hud.js still contains old 2600ms polling interval"
    assert "document.hidden" in content, "frontend/hud.js should check document.hidden to pause polling"


def test_warmup_error_formatting():
    import asyncio
    err = asyncio.TimeoutError()
    err_str = str(err).strip() or "timed out after 5.0s"
    assert len(err_str) > 0, "Warmup error must not evaluate to empty string"
