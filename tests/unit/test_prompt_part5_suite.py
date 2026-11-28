"""
Comprehensive Part 5 validation suite for tool routing, search, personality, and singing.
"""
import sys
import os
import requests
import json
import re

from config import API_KEY

HEADERS = {"Authorization": f"Bearer {API_KEY}"} if API_KEY else {}
BASE_URL = "http://127.0.0.1:8000"


def main():
    print("=" * 60)
    print("1. VALIDATING _is_direct_conversational & TOOL ROUTING")
    print("=" * 60)

    from backend_bridge_llm import _is_direct_conversational

    test_cases_conv = [
        ("JARVIS, can you help me?", True),
        ("JARVIS, can you hear me?", True),
        ("JARVIS, what is 5 plus 7?", True),
        ("what's 5+7?", True),
        ("JARVIS, what can you do for me?", True),
        ("Tell me a joke", True),
        ("Can you cheer me up?", True),
        ("Can you sing for me?", True),
        ("Sing a song", True),
        ("Search the web for the latest AI news.", False),
        ("search latest python release", False),
        ("open notepad", False),
        ("what is the weather in Delhi", False),
    ]

    for prompt, expected in test_cases_conv:
        actual = _is_direct_conversational(prompt)
        assert actual == expected, f"Failed on {prompt!r}: expected {expected}, got {actual}"
        print(f"  [PASS] {prompt!r:45} -> conversational={actual} (expected {expected})")


    print("\n" + "=" * 60)
    print("2. VALIDATING tools.search_web ENGINE & GUARDS")
    print("=" * 60)

    from tools import search_web

    # Test legitimate web search
    print("Testing legitimate search for: 'the latest AI news'...")
    import asyncio
    res_search = asyncio.run(search_web(None, "the latest AI news"))
    print(f"Search result length: {len(res_search)} chars")
    assert len(res_search) > 50, "Search result was too short"
    assert "The search tool returned a failure" not in res_search, "Search tool reported failure!"
    assert "An error occurred" not in res_search, "Search tool reported error!"
    print(f"  [PASS] Search returned real results. Sample:\n  {res_search[:200]}...\n")

    # Test conversational guard inside search_web
    res_guard1 = asyncio.run(search_web(None, "5 plus 7"))
    print(f"Guard result for '5 plus 7': {res_guard1}")
    assert "direct conversational" in res_guard1

    res_guard2 = asyncio.run(search_web(None, "can you hear me"))
    print(f"Guard result for 'can you hear me': {res_guard2}")
    assert "direct conversational" in res_guard2


    print("\n" + "=" * 60)
    print("3. VALIDATING BACKEND /chat FOR PERSONALITY, MATH, JOKES & SINGING")
    print("=" * 60)

    queries = [
        ("JARVIS, can you help me?", ["yes", "sir", "assist", "help", "online", "listening"]),
        ("JARVIS, can you hear me?", ["hear", "sir", "loud and clear", "online", "listening"]),
        ("JARVIS, what is 5 plus 7?", ["12", "twelve"]),
        ("JARVIS, what can you do for me?", ["assist", "manage", "sir", "system", "code", "file"]),
        ("Tell me a joke", ["?", "why", "what", "sir", "walk", "programmer", "bug", "cache"]),
        ("Can you cheer me up?", ["sir", "chin up", "bright", "worry", "here", "help", "solve"]),
        ("Can you sing for me?", ["verse", "song", "rhyme", "tune", "sing", "circuits", "voice", "hall", "call"]),
    ]

    disclaimers = [
        "i am an assistant running on your computer",
        "i am an ai language model",
        "i cannot interact with the physical world",
        "i do not have feelings",
        "the search tool returned a failure"
    ]

    results = {}

    for q, expected_keywords in queries:
        r = requests.post(
            f"{BASE_URL}/chat",
            json={"message": q, "session_id": "test-session-part5"},
            headers=HEADERS,
            timeout=60,
        )
        assert r.status_code == 200, f"/chat failed with {r.status_code}: {r.text}"
        ans = r.json().get("response", "")
        print(f"\nUser: {q}")
        print(f"JARVIS: {ans}")
        results[q] = ans

        # Verify no robotic disclaimers
        ans_lower = ans.lower()
        for d in disclaimers:
            assert d not in ans_lower, f"Found robotic disclaimer {d!r} in response: {ans}"

        # For math specifically, verify answer 12
        if "5 plus 7" in q:
            assert "12" in ans or "twelve" in ans_lower, f"Did not find '12' in math response: {ans}"

        print("  [PASS] Quality and persona checks passed.")


    print("\n" + "=" * 60)
    print("4. VALIDATING PIPER TTS SYNTHESIS WITH GENERATED LYRICS")
    print("=" * 60)

    import asyncio
    from piper_tts import LocalPiperTTS
    from agent import PIPER_MODEL_PATH

    async def _run_test_tts(lyrics_text):
        tts = LocalPiperTTS(model_path=PIPER_MODEL_PATH, speed=0.95)
        print(f"Synthesizing lyrics with LocalPiperTTS ({PIPER_MODEL_PATH})...")
        stream = tts.synthesize(lyrics_text)
        chunks = []
        async for event in stream:
            # event is SynthesizedAudio with .frame
            if hasattr(event, "frame") and event.frame:
                chunks.append(event.frame.data)
        total_bytes = sum(len(c) for c in chunks)
        print(f"  Synthesized audio frames: {len(chunks)}, total PCM bytes: {total_bytes}")
        assert total_bytes > 0, "No audio bytes synthesized!"
        print("  [PASS] TTS successfully synthesized spoken audio for lyrics.")

    sing_reply = results.get("Can you sing for me?", "Here is a bespoke rhyme, Sir, from my digital spine.")
    asyncio.run(_run_test_tts(sing_reply))

    print("\n" + "=" * 60)
    print("ALL PART 5 VALIDATION SUITE TESTS PASSED!")
    print("=" * 60)


if __name__ == "__main__":
    main()
