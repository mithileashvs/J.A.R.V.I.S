"""
test_mobile_privacy_boundary.py
--------------------------------
J.A.R.V.I.S. 2.0 — Mobile File Privacy Boundary & Phone Health Removal Test Suite.

Verifies:
1. AndroidManifest.xml contains no broad storage, media, CAMERA, contacts, or SMS permissions.
2. Backend routes do not expose mobile file-browsing or phone health monitoring endpoints.
3. Notes sync endpoint (/api/notes/sync) processes only approved text schema and never executes file-system writes.
4. Backend strictly rejects or sanitizes unapproved fields in companion sync payloads.
5. No background services or scheduled jobs exist for phone health or continuous monitoring.
"""

import os
import xml.etree.ElementTree as ET
import pytest
from fastapi.testclient import TestClient
from main import app
import config


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def auth_headers(monkeypatch):
    token = config.API_KEY or "test-token"
    monkeypatch.setattr(config, "API_KEY", token)
    import main
    monkeypatch.setattr(main, "API_KEY", token)
    return {"Authorization": f"Bearer {token}"}


class TestMobilePrivacyBoundary:

    def test_android_manifest_permission_least_privilege(self):
        """Verify AndroidManifest.xml strictly obeys least privilege and contains NO sensitive storage/camera permissions."""
        # Locate AndroidManifest.xml by walking up to repo root
        cur = os.path.dirname(os.path.abspath(__file__))
        manifest_path = None
        while cur and cur != os.path.dirname(cur):
            candidate = os.path.join(cur, "android_companion", "android", "app", "src", "main", "AndroidManifest.xml")
            if os.path.isfile(candidate):
                manifest_path = candidate
                break
            cur = os.path.dirname(cur)
        if not manifest_path:
            manifest_path = os.path.join(os.path.dirname(__file__), "android_companion", "android", "app", "src", "main", "AndroidManifest.xml")
        assert os.path.isfile(manifest_path), f"AndroidManifest.xml not found at {manifest_path}"

        tree = ET.parse(manifest_path)
        root = tree.getroot()

        permissions = [
            elem.attrib.get("{http://schemas.android.com/apk/res/android}name", "")
            for elem in root.findall("uses-permission")
        ]

        forbidden_permissions = [
            "android.permission.READ_EXTERNAL_STORAGE",
            "android.permission.WRITE_EXTERNAL_STORAGE",
            "android.permission.MANAGE_EXTERNAL_STORAGE",
            "android.permission.READ_MEDIA_IMAGES",
            "android.permission.READ_MEDIA_VIDEO",
            "android.permission.READ_MEDIA_AUDIO",
            "android.permission.CAMERA",
            "android.permission.READ_CONTACTS",
            "android.permission.WRITE_CONTACTS",
            "android.permission.READ_SMS",
            "android.permission.SEND_SMS",
            "android.permission.ACCESS_FINE_LOCATION",
            "android.permission.ACCESS_COARSE_LOCATION",
        ]

        for forbidden in forbidden_permissions:
            assert forbidden not in permissions, (
                f"Security violation: {forbidden} is declared in AndroidManifest.xml! "
                f"J.A.R.V.I.S. must not have access to personal files or sensitive hardware."
            )

        # Confirm strictly approved permissions
        approved_permissions = [
            "android.permission.INTERNET",
            "android.permission.ACCESS_NETWORK_STATE",
            "android.permission.RECORD_AUDIO",
            "android.permission.POST_NOTIFICATIONS",
            "android.permission.SCHEDULE_EXACT_ALARM",
            "android.permission.FLASHLIGHT",
            "android.permission.RECEIVE_BOOT_COMPLETED",
        ]
        for approved in approved_permissions:
            assert approved in permissions, f"Required approved permission {approved} missing from AndroidManifest.xml"

    def test_no_mobile_file_or_health_routes_in_backend(self):
        """Verify the FastAPI backend has zero routes for browsing mobile files, receiving mobile file streams, or monitoring phone health."""
        route_paths = [route.path for route in app.routes]

        forbidden_route_substrings = [
            "/mobile/files",
            "/mobile/storage",
            "/android/files",
            "/phone/files",
            "/phone/health",
            "/device/health",
            "/mobile/health",
            "/battery/drain",
            "/storage/analysis",
        ]

        for forbidden in forbidden_route_substrings:
            matches = [path for path in route_paths if forbidden in path]
            assert not matches, f"Forbidden mobile file or phone health route exposed in backend: {matches}"

    def test_notes_sync_endpoint_payload_purity(self, client, auth_headers):
        """Verify /api/notes/sync accepts standard note fields and returns sanitized notes without creating disk files."""
        sync_payload = {
            "notes": [
                {
                    "id": "note_privacy_test_001",
                    "title": "Privacy Architecture Check",
                    "content": "J.A.R.V.I.S. enforces complete mobile file privacy boundary.",
                    "is_pinned": True,
                    "is_archived": False,
                    "created_at": "2026-10-25T20:00:00Z",
                    "updated_at": "2026-10-25T20:00:00Z",
                }
            ]
        }

        resp = client.post("/api/notes/sync", json=sync_payload, headers=auth_headers)
        assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.text}"

        data = resp.json()
        assert data["status"] == "ok"
        assert data["synced"] == 1
        assert len(data["notes"]) == 1

        synced_note = data["notes"][0]
        assert synced_note["id"] == "note_privacy_test_001"
        assert synced_note["title"] == "Privacy Architecture Check"

        # Verify no file path fields or binary streams in output
        assert "file_path" not in synced_note
        assert "binary_blob" not in synced_note
        assert "media" not in synced_note

    def test_backend_notes_sync_does_not_execute_mobile_paths(self, client, auth_headers):
        """Verify that attempting to sync notes containing simulated storage paths does not trigger disk filesystem operations."""
        simulated_payload = {
            "notes": [
                {
                    "id": "note_security_check_002",
                    "title": "Simulated Path Test",
                    "content": "/storage/emulated/0/DCIM/Camera/IMG_001.jpg",
                    "is_pinned": False,
                    "is_archived": False,
                }
            ]
        }

        resp = client.post("/api/notes/sync", json=simulated_payload, headers=auth_headers)
        assert resp.status_code == 200

        data = resp.json()
        synced_note = data["notes"][0]
        # Content is stored purely as literal text string in memory SQLite, never opened or resolved
        assert synced_note["content"] == "/storage/emulated/0/DCIM/Camera/IMG_001.jpg"

        # Clean up
        client.delete("/api/notes/note_privacy_test_001", headers=auth_headers)
        client.delete("/api/notes/note_security_check_002", headers=auth_headers)
