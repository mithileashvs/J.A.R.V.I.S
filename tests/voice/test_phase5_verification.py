"""
Phase 5 Verification Test Suite
Validates voice readiness, voice state, and transcript endpoints.
"""

import os
import sys
import unittest

def _find_workspace():
    cur = os.path.dirname(os.path.abspath(__file__))
    while cur and cur != os.path.dirname(cur):
        if os.path.isfile(os.path.join(cur, "startup.bat")):
            return cur
        cur = os.path.dirname(cur)
    return os.path.dirname(os.path.abspath(__file__))

# Add workspace root to sys.path
WORKSPACE_DIR = _find_workspace()
if WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, WORKSPACE_DIR)


class TestVoiceEndpoints(unittest.TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        import main
        self.client = TestClient(main.app)

    def test_voice_ready_get(self):
        resp = self.client.get("/voice/ready")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("stage", data)
        self.assertIn("ready", data)

    def test_voice_ready_post(self):
        resp = self.client.post("/voice/ready", json={"stage": "models_ready", "detail": "test runner ready"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get("status"), "ok")
        self.assertEqual(data.get("stage"), "models_ready")

    def test_voice_state_post(self):
        resp = self.client.post("/voice/state", json={"state": "listening"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json().get("status"), "ok")

    def test_voice_transcript_post(self):
        resp = self.client.post("/voice/transcript", json={"role": "assistant", "content": "Good evening, Sir."})
        self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
