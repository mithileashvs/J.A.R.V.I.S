"""
tests/unit/test_speak_policy.py - Unit tests for JARVIS Brevity & Speech Policy Matrix.
Covers >= 30 test cases verifying idle/background events, command execution,
intermediate suppression, detail/brevity overrides, and voice vs text routing.
"""

import pytest
from app.ai.persona import speak_policy
from intent_router import Intent


# ── 1. Idle & Background Events ──

def test_idle_event_silent():
    assert speak_policy("IDLE", reply="System idle.", source="idle") == "silent"

def test_idle_voice_source_silent():
    assert speak_policy("IDLE", reply="", source="voice") == "silent"

def test_background_event_silent():
    assert speak_policy("BACKGROUND", reply="Sync in progress.", source="background") == "silent"

def test_background_task_silent():
    assert speak_policy("BACKGROUND_TASK", reply="Indexed 40 files.", source="background") == "silent"

def test_background_info_severity_silent():
    assert speak_policy("BACKGROUND", reply="[INFO] memory backup complete", source="background") == "silent"

def test_background_warning_severity_silent():
    assert speak_policy("BACKGROUND", reply="[WARNING] high memory utilization: 86%", source="background") == "silent"

def test_background_critical_speaks_one_liner():
    assert speak_policy("BACKGROUND", reply="[CRITICAL] Battery at 3%", source="background") == "one_liner"

def test_idle_with_critical_query_speaks_one_liner():
    assert speak_policy("IDLE", reply="Disk full", user_query="critical storage failure", source="idle") == "one_liner"


# ── 2. In-Progress & Intermediate Step Suppression ──

def test_progress_intent_silent():
    assert speak_policy("PROGRESS", reply="Step 2 of 5 running") == "silent"

def test_step_intent_silent():
    assert speak_policy("STEP", reply="Executing command in terminal") == "silent"

def test_intermediate_intent_silent():
    assert speak_policy("INTERMEDIATE", reply="Compiling dependencies") == "silent"

def test_checking_now_narration_silent():
    assert speak_policy("GENERAL_CHAT", reply="Checking now for updates...") == "silent"

def test_progress_bracket_prefix_silent():
    assert speak_policy("COMMAND", reply="[progress] running git pull") == "silent"


# ── 3. Tool / Command Execution Confirmations ──

def test_app_launch_success_one_liner():
    assert speak_policy("APP_LAUNCH", success=True, reply="Done. VS Code opened.") == "one_liner"

def test_app_launch_failure_one_liner():
    assert speak_policy("APP_LAUNCH", success=False, reply="Could not open Photoshop.") == "one_liner"

def test_app_close_success_one_liner():
    assert speak_policy("APP_CLOSE", success=True, reply="Closed Notepad.") == "one_liner"

def test_file_operation_success_one_liner():
    assert speak_policy("FILE_OPERATION", success=True, reply="File saved successfully.") == "one_liner"

def test_file_operation_failure_one_liner():
    assert speak_policy("FILE_OPERATION", success=False, reply="File not found on disk.") == "one_liner"

def test_reminder_command_one_liner():
    assert speak_policy("REMINDER", success=True, reply="Reminder set for 3pm.") == "one_liner"

def test_system_monitor_one_liner():
    assert speak_policy("SYSTEM_MONITOR", success=True, reply="Monitoring enabled.") == "one_liner"

def test_system_security_one_liner():
    assert speak_policy("SYSTEM_SECURITY", success=True, reply="Scan completed cleanly.") == "one_liner"

def test_system_storage_one_liner():
    assert speak_policy("SYSTEM_STORAGE", success=True, reply="Cleared 400MB temporary files.") == "one_liner"

def test_project_memory_one_liner():
    assert speak_policy("PROJECT_MEMORY", success=True, reply="Updated project notes.") == "one_liner"

def test_intent_enum_command_one_liner():
    assert speak_policy(Intent.APP_LAUNCH, success=True, reply="Running Spotify.") == "one_liner"


# ── 4. Depth Overrides (User Explicitly Asks for Detail) ──

def test_depth_override_in_detail():
    assert speak_policy("APP_LAUNCH", success=True, reply="Opened.", user_query="open vs code and explain in detail") == "full"

def test_depth_override_detailed():
    assert speak_policy("GENERAL_CHAT", reply="Overview.", user_query="Give me a detailed overview") == "full"

def test_depth_override_explain_fully():
    assert speak_policy("GENERAL_CHAT", reply="Summary.", user_query="Explain fully how virtual memory works") == "full"

def test_depth_override_walk_me_through():
    assert speak_policy("GENERAL_CHAT", reply="Steps.", user_query="Walk me through the pipeline") == "full"

def test_depth_override_tell_me_everything():
    assert speak_policy("GENERAL_CHAT", reply="Status.", user_query="Tell me everything about the crash") == "full"

def test_depth_override_elaborate():
    assert speak_policy("GENERAL_CHAT", reply="Point 1.", user_query="Please elaborate") == "full"

def test_depth_override_deep_dive():
    assert speak_policy("GENERAL_CHAT", reply="Analysis.", user_query="Deep dive into Paxos consensus") == "full"


# ── 5. Brevity Overrides (User Explicitly Asks for Short Answer) ──

def test_brevity_override_quick_answer():
    assert speak_policy("DEBUG", reply="Extensive diagnosis report...", user_query="quick answer on the bug") == "one_liner"

def test_brevity_override_just_the_name():
    assert speak_policy("GENERAL_CHAT", reply="Guido van Rossum invented Python in 1991...", user_query="who made python, just the name") == "one_liner"

def test_brevity_override_one_line():
    assert speak_policy("CODE_EXPLANATION", reply="The algorithm splits elements...", user_query="explain quicksort in one line") == "one_liner"

def test_brevity_override_briefly():
    assert speak_policy("RESEARCH", reply="Multi-page research summary...", user_query="tell me briefly about Redis") == "one_liner"

def test_brevity_override_tldr():
    assert speak_policy("GENERAL_CHAT", reply="Lengthy explanation...", user_query="tldr on that concept") == "one_liner"


# ── 6. Technical / Deep Questions ──

def test_technical_code_analysis_full():
    assert speak_policy(Intent.CODE_ANALYSIS, reply="Found 3 syntax issues:\n1. Missing paren") == "full"

def test_technical_code_explanation_full():
    assert speak_policy(Intent.CODE_EXPLANATION, reply="This function handles tree rotation...") == "full"

def test_technical_debug_full():
    assert speak_policy(Intent.DEBUG, reply="Null pointer exception on line 58.") == "full"

def test_technical_developer_mode_full():
    assert speak_policy(Intent.DEVELOPER_MODE, reply="Developer investigation:") == "full"

def test_technical_research_full():
    assert speak_policy(Intent.RESEARCH, reply="Synthesized findings from 4 articles...") == "full"

def test_technical_planning_full():
    assert speak_policy(Intent.PLANNING, reply="Step 1: configure environment\nStep 2: build") == "full"

def test_technical_code_generation_full():
    assert speak_policy(Intent.CODE_GENERATION, reply="def solve(x):\n    return x * 2") == "full"


# ── 7. Prefix Questions (Explain / Why / How Does) ──

def test_query_starts_with_explain():
    assert speak_policy("GENERAL_CHAT", reply="Recursion is when a function calls itself.", user_query="Explain recursion") == "full"

def test_query_starts_with_why():
    assert speak_policy("GENERAL_CHAT", reply="The sky is blue because of Rayleigh scattering.", user_query="Why is the sky blue?") == "full"

def test_query_starts_with_how_does():
    assert speak_policy("GENERAL_CHAT", reply="Paxos reaches agreement across distributed nodes.", user_query="How does Paxos work?") == "full"

def test_query_starts_with_tell_me_about():
    assert speak_policy("GENERAL_CHAT", reply="Rust is a systems programming language.", user_query="Tell me about Rust") == "full"


# ── 8. Factual & Conversational Questions (Sentence Count & Source) ──

def test_factual_single_sentence_full():
    assert speak_policy("GENERAL_CHAT", reply="Paris is the capital of France.", user_query="capital of france") == "full"

def test_factual_two_sentences_full():
    assert speak_policy("GENERAL_CHAT", reply="Python was created in 1991. It emphasizes code readability.", user_query="who made python") == "full"

def test_factual_rambling_voice_turn_defaults_one_liner():
    rambling = "Python is great. It was created in 1991. Many developers use it today. It has a huge ecosystem."
    assert speak_policy("GENERAL_CHAT", reply=rambling, user_query="what is python", source="voice") == "one_liner"

def test_factual_rambling_text_turn_shows_full():
    rambling = "Python is great. It was created in 1991. Many developers use it today. It has a huge ecosystem."
    assert speak_policy("GENERAL_CHAT", reply=rambling, user_query="what is python", source="text") == "full"


# ── 9. Edge Cases & Fallbacks ──

def test_empty_inputs_default():
    assert speak_policy(None, reply="", user_query="", source="text") == "full"

def test_none_intent_with_voice_short():
    assert speak_policy(None, reply="Online.", user_query="", source="voice") == "full"
