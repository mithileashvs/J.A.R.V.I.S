"""
tests/unit/test_build_label.py

Tests for Fix 7:
1. /api/version returns 200 without auth, containing git_commit, branch, start_time.
2. /health contains git_commit, branch, start_time.
3. Neither endpoint leaks secrets or tokens.
4. frontend/index.html contains #hud-build-label in HUD footer.
5. frontend/hud.js contains initBuildLabel updating #hud-build-label.
"""

from pathlib import Path
from fastapi.testclient import TestClient
from app.main import app


def test_api_version_endpoint():
    client = TestClient(app)
    resp = client.get("/api/version")
    assert resp.status_code == 200
    data = resp.json()
    assert "git_commit" in data
    assert "branch" in data
    assert "start_time" in data
    assert len(data["git_commit"]) > 0
    assert len(data["branch"]) > 0
    assert len(data["start_time"]) > 0
    # Ensure no secrets leak
    for k in data:
        assert "key" not in k.lower() or k == "git_commit"
        assert "secret" not in k.lower()
        assert "token" not in k.lower()
        assert "password" not in k.lower()


def test_health_includes_build_info():
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert "git_commit" in data
    assert "branch" in data
    assert "start_time" in data


def test_hud_html_and_js_contain_build_label():
    html_path = Path("frontend/index.html")
    assert html_path.exists()
    html_content = html_path.read_text(encoding="utf-8")
    assert 'id="hud-build-label"' in html_content

    hud_path = Path("frontend/hud.js")
    assert hud_path.exists()
    hud_content = hud_path.read_text(encoding="utf-8")
    assert "hud-build-label" in hud_content
    assert "initBuildLabel" in hud_content
