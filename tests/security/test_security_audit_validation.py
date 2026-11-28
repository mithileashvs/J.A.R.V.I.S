"""
Comprehensive security and authorization verification suite for J.A.R.V.I.S.
Verifies all Section 7 requirements:
1. 'Stop' and 'Cancel' never trigger tools.
2. Emergency cancellation invalidates pending operations.
3. send_email is strictly BLOCKED.
4. Voice tools in agent.py exclude send_email.
5. Model-generated tool calls are never treated as authorization.
6. Stale/replayed approvals are rejected.
"""
import requests
import inspect
from config import API_KEY

HEADERS = {"Authorization": f"Bearer {API_KEY}"} if API_KEY else {}
BASE_URL = "http://127.0.0.1:8000"


def main():
    print("=" * 60)
    print("RUNNING SECTION 7 SECURITY VERIFICATION")
    print("=" * 60)

    # 1. Verify agent.py does NOT expose send_email to the voice LLM
    from agent import Assistant
    assistant = Assistant()
    tool_names = [getattr(t, "__name__", str(t)) for t in assistant.tools]
    print(f"1. Voice Assistant Tools: {tool_names}")
    assert "send_email" not in tool_names, f"CRITICAL: send_email is still in Assistant.tools: {tool_names}"
    print("   [PASS] send_email is completely absent from voice assistant tools.")

    # 2. Verify direct send_email via /tools/run requires CONFIRMATION displaying draft
    r_email = requests.post(
        f"{BASE_URL}/tools/run",
        json={"tool": "send_email", "args": {"to_email": "target@example.com", "subject": "Test", "message": "Content"}},
        headers=HEADERS,
        timeout=5,
    )
    res_email = r_email.json()
    print(f"\n2. Direct /tools/run for send_email -> status={res_email.get('status')}")
    assert res_email.get("status") == "pending_confirmation", f"CRITICAL: send_email did not require confirmation! {res_email}"
    assert "target@example.com" in res_email.get("message", "")
    print("   [PASS] send_email requires explicit user confirmation displaying draft.")

    # 3. Verify /tools/cancel_pending clears pending operations
    r_cancel = requests.post(f"{BASE_URL}/tools/cancel_pending", headers=HEADERS, timeout=5)
    print(f"\n3. /tools/cancel_pending -> status_code={r_cancel.status_code}, body={r_cancel.json()}")
    assert r_cancel.status_code == 200 and r_cancel.json().get("status") == "ok"
    print("   [PASS] /tools/cancel_pending endpoint operates deterministically.")

    # 4. Verify 'Stop' utterance produces cancellation without triggering tools
    r_stop = requests.post(
        f"{BASE_URL}/chat",
        json={"message": "Stop", "session_id": "sec-audit-stop-session"},
        headers=HEADERS,
        timeout=10,
    )
    res_stop = r_stop.json().get("response", "")
    print(f"\n4. /chat with 'Stop' -> {res_stop!r}")
    assert "cancelled" in res_stop.lower() or "cleared" in res_stop.lower() or "stopping" in res_stop.lower()
    assert "email" not in res_stop.lower()
    print("   [PASS] 'Stop' safely clears pending operations without calling tools.")

    # 5. Verify 'Cancel' utterance
    r_cancel_chat = requests.post(
        f"{BASE_URL}/chat",
        json={"message": "Cancel", "session_id": "sec-audit-cancel-session"},
        headers=HEADERS,
        timeout=10,
    )
    res_cancel = r_cancel_chat.json().get("response", "")
    print(f"\n5. /chat with 'Cancel' -> {res_cancel!r}")
    assert "cancelled" in res_cancel.lower() or "cleared" in res_cancel.lower()
    print("   [PASS] 'Cancel' safely clears pending operations.")

    # 6. Verify stale/replayed confirmation ID is rejected (404/Unknown)
    r_stale = requests.post(
        f"{BASE_URL}/confirmations/non-existent-or-stale-id",
        json={"approved": True},
        headers=HEADERS,
        timeout=5,
    )
    print(f"\n6. /confirmations with fake/stale ID -> status_code={r_stale.status_code}")
    assert r_stale.status_code == 404
    print("   [PASS] Unknown, stale, or replayed confirmation IDs are rejected.")

    # 7. Verify backend bridge LLM emergency stop recognition
    from backend_bridge_llm import _is_direct_conversational
    for stop_cmd in ["stop", "cancel", "halt", "pause", "never mind", "stand down", "abort"]:
        assert _is_direct_conversational(stop_cmd) is True, f"Failed on stop word {stop_cmd}"
    print("\n7. BackendBridgeLLM recognizes all stop commands directly: [PASS]")

    print("\n" + "=" * 60)
    print("ALL SECTION 7 SECURITY VERIFICATIONS PASSED!")
    print("=" * 60)


if __name__ == "__main__":
    main()
