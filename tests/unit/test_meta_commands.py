"""
tests/unit/test_meta_commands.py - Tests for the MetaCommand registry and ordering.
"""

import pytest
from app.conversation.meta_commands import (
    META_COMMANDS,
    match_workflow_control,
    match_time_date,
    match_workflow_approval,
    match_project_health_enable,
    match_project_health_disable,
    match_project_health_report,
    match_project_health_auto_start,
    match_project_health_auto_stop,
    match_project_health_set_interval,
    match_audit_log_recent,
    match_audit_log_clear_prompt,
    match_audit_log_confirm_clear,
    match_suggestions_show,
    match_suggestions_dismiss,
)


def test_meta_command_registry_order():
    """Assert strict priority ordering of META_COMMANDS."""
    priorities = [cmd.priority for cmd in META_COMMANDS]
    assert priorities == sorted(priorities), "META_COMMANDS must be strictly sorted by priority"

    expected_order = [
        "workflow_control",
        "time_date",
        "workflow_approval",
        "project_health_enable",
        "project_health_disable",
        "project_health_report",
        "project_health_auto_start",
        "project_health_auto_stop",
        "project_health_set_interval",
        "audit_log_recent",
        "audit_log_clear_prompt",
        "audit_log_confirm_clear",
        "suggestions_show",
        "suggestions_dismiss",
    ]
    actual_order = [cmd.name for cmd in META_COMMANDS]
    assert actual_order == expected_order, f"Order mismatch: expected {expected_order}, got {actual_order}"


def test_meta_command_matching():
    """Test sample phrases for each meta command matcher."""
    # 1. Workflow control
    assert match_workflow_control("pause")
    assert match_workflow_control("resume")
    assert match_workflow_control("cancel")
    assert match_workflow_control("stop")
    assert not match_workflow_control("please don't cancel this")

    # 2. Time & Date
    assert match_time_date("what time is it")
    assert match_time_date("what is today's date")
    assert match_time_date("current time")
    assert not match_time_date("tell me about the timeline")

    # 3. Approval
    assert match_workflow_approval("approve")
    assert match_workflow_approval("approve 1, 2")
    assert match_workflow_approval("approve all")
    assert match_workflow_approval("reject")
    assert not match_workflow_approval("i approve of this idea")

    # 4. Project Health
    assert match_project_health_enable("monitor this project")
    assert match_project_health_disable("stop monitoring")
    assert match_project_health_report("project health")
    assert match_project_health_auto_start("start automatic health monitoring")
    assert match_project_health_auto_stop("stop automatic health monitoring")
    assert match_project_health_set_interval("set health check interval to 5 minutes")

    # 5. Audit Log
    assert match_audit_log_recent("show recent activity")
    assert match_audit_log_recent("audit log 10")
    assert not match_audit_log_recent("recent")
    assert match_audit_log_clear_prompt("clear logs")
    assert match_audit_log_confirm_clear("confirm clear logs")

    # 6. Suggestions
    assert match_suggestions_show("suggestions")
    assert match_suggestions_show("what do you suggest?")
    assert match_suggestions_dismiss("dismiss suggestions")
