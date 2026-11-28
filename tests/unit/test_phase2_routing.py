"""
Phase 2 Permanent Regression Tests: Routing & Natural Language Handling.
Verifies deterministic routing, action vs explanation distinction,
polite phrasing, workstation prep, and restriction preservation.
"""

import pytest
from app.conversation.intent_router import classify, Intent, _extract_action_and_restrictions
from app.pipeline import _extract_app_name


def test_routing_app_launch_variations():
    res1 = classify("Open VS Code.")
    assert res1.intent == Intent.APP_LAUNCH
    assert res1.confidence == 1.0

    res2 = classify("Can you open VS Code please?")
    assert res2.intent == Intent.APP_LAUNCH

    res3 = classify("Launch Chrome for me.")
    assert res3.intent == Intent.APP_LAUNCH


def test_routing_workstation_prep():
    res = classify("I want to work on my Python project.")
    assert res.intent == Intent.APP_LAUNCH
    assert (res.raw or {}).get("app_name") == "vs code"


def test_routing_action_vs_explanation_distinction():
    # Discussing or explaining an action must route to GENERAL_CHAT and NEVER execute tools
    res1 = classify("How do I open VS Code?")
    assert res1.intent == Intent.GENERAL_CHAT
    assert res1.requires_tools is False

    res2 = classify("Don't open VS Code; explain how to launch it.")
    assert res2.intent == Intent.GENERAL_CHAT
    assert res2.requires_tools is False

    res3 = classify("Could you explain how to start the server without starting it?")
    assert res3.intent == Intent.GENERAL_CHAT
    assert res3.requires_tools is False


def test_routing_code_troubleshooting():
    res1 = classify("My code isn't working.")
    assert res1.intent in (Intent.DEVELOPER_MODE, Intent.DEBUG)

    res2 = classify("Explain this error.")
    assert res2.intent == Intent.GENERAL_CHAT

    res3 = classify("Why is my Python code failing?")
    assert res3.intent in (Intent.DEBUG, Intent.DEVELOPER_MODE)


def test_routing_web_search_and_research():
    res1 = classify("Search for machine learning internships.")
    assert res1.intent == Intent.WEB_SEARCH

    res2 = classify("Find official documentation for this API.")
    assert res2.intent == Intent.WEB_SEARCH

    res3 = classify("Research the latest developments in Edge AI.")
    assert res3.intent == Intent.RESEARCH


def test_routing_system_vitals():
    res1 = classify("Check my system status.")
    assert res1.intent == Intent.SYSTEM_MONITOR

    res2 = classify("Show my CPU usage.")
    assert res2.intent == Intent.SYSTEM_MONITOR

    res3 = classify("Check whether Ollama is running.")
    assert res3.intent == Intent.SYSTEM_MONITOR


def test_routing_restrictions_extraction():
    action, restrictions = _extract_action_and_restrictions("Open VS Code but don't run any commands")
    assert "vs code" in action.lower()
    assert len(restrictions) > 0
    assert any("don't run any commands" in r.lower() for r in restrictions)

    extracted_app = _extract_app_name("Open VS Code but don't run any commands")
    assert extracted_app == "VS Code"


def test_routing_terminal_and_project_folder():
    res1 = classify("Could you bring up the terminal?")
    assert res1.intent == Intent.TERMINAL

    res2 = classify("I need to open my project folder.")
    assert res2.intent == Intent.FILE_OPERATION
