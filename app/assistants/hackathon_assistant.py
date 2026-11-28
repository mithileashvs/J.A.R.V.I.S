"""
JARVIS Hackathon Assistant (Phase 5, Section 8).

Pure prompt-construction module, same pattern as study_assistant.py's
prompt builders — kept modular per Section 8 ("Keep this modular so it
can later integrate with external services if needed") and Section 21
(no undocumented coupling to Phase 4's frontend). One function per
capability listed in Section 8, plus a light keyword dispatcher
(`dispatch`) so main.py doesn't need its own copy of this mapping.
"""

import json
import logging
import re
from datetime import datetime, timezone
from typing import Optional, Dict, Any

from memory import get_connection

logger = logging.getLogger("jarvis-hackathon")

HACKATHON_PHASES = ["planning", "coding", "testing", "presentation"]


def init_hackathon_db() -> None:
    """Idempotent SQLite initialization for persistent hackathon project context."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS hackathon_sessions (
            session_id          TEXT PRIMARY KEY,
            problem_statement   TEXT NOT NULL DEFAULT '',
            architecture        TEXT NOT NULL DEFAULT '',
            mvp_scope           TEXT NOT NULL DEFAULT '',
            tech_stack          TEXT NOT NULL DEFAULT '',
            decisions_json      TEXT NOT NULL DEFAULT '[]',
            current_phase       TEXT NOT NULL DEFAULT 'planning',
            created_at          TEXT NOT NULL,
            updated_at          TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()


def save_hackathon_context(
    session_id: str,
    problem_statement: Optional[str] = None,
    architecture: Optional[str] = None,
    mvp_scope: Optional[str] = None,
    tech_stack: Optional[str] = None,
    decision: Optional[str] = None,
    phase: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Saves or updates hackathon project context in SQLite, preserving state across restarts.
    """
    init_hackathon_db()
    conn = get_connection()
    cur = conn.cursor()
    now = datetime.now(timezone.utc).isoformat()

    cur.execute("SELECT * FROM hackathon_sessions WHERE session_id = ?", (session_id,))
    row = cur.fetchone()

    if row:
        curr_ps = problem_statement if problem_statement is not None else row["problem_statement"]
        curr_arch = architecture if architecture is not None else row["architecture"]
        curr_mvp = mvp_scope if mvp_scope is not None else row["mvp_scope"]
        curr_stack = tech_stack if tech_stack is not None else row["tech_stack"]
        try:
            decisions = json.loads(row["decisions_json"])
        except Exception:
            decisions = []
        if decision:
            decisions.append({"decision": decision, "timestamp": now})
        curr_phase = phase.lower() if phase and phase.lower() in HACKATHON_PHASES else row["current_phase"]

        cur.execute(
            """
            UPDATE hackathon_sessions
            SET problem_statement = ?, architecture = ?, mvp_scope = ?, tech_stack = ?, decisions_json = ?, current_phase = ?, updated_at = ?
            WHERE session_id = ?
            """,
            (curr_ps, curr_arch, curr_mvp, curr_stack, json.dumps(decisions), curr_phase, now, session_id),
        )
    else:
        decisions = [{"decision": decision, "timestamp": now}] if decision else []
        curr_ps = problem_statement or ""
        curr_arch = architecture or ""
        curr_mvp = mvp_scope or ""
        curr_stack = tech_stack or ""
        curr_phase = phase.lower() if phase and phase.lower() in HACKATHON_PHASES else "planning"

        cur.execute(
            """
            INSERT INTO hackathon_sessions (session_id, problem_statement, architecture, mvp_scope, tech_stack, decisions_json, current_phase, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, curr_ps, curr_arch, curr_mvp, curr_stack, json.dumps(decisions), curr_phase, now, now),
        )

    conn.commit()
    conn.close()
    return get_hackathon_context(session_id) or {}


def get_hackathon_context(session_id: str) -> Optional[Dict[str, Any]]:
    """Retrieves full hackathon context for a session."""
    init_hackathon_db()
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM hackathon_sessions WHERE session_id = ?", (session_id,))
    row = cur.fetchone()
    conn.close()
    if not row:
        return None
    try:
        decisions = json.loads(row["decisions_json"])
    except Exception:
        decisions = []
    return {
        "session_id": row["session_id"],
        "problem_statement": row["problem_statement"],
        "architecture": row["architecture"],
        "mvp_scope": row["mvp_scope"],
        "tech_stack": row["tech_stack"],
        "decisions": decisions,
        "current_phase": row["current_phase"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def advance_hackathon_phase(session_id: str, new_phase: str) -> Optional[Dict[str, Any]]:
    """Advances workflow phase: planning -> coding -> testing -> presentation."""
    clean_phase = new_phase.lower().strip()
    if clean_phase not in HACKATHON_PHASES:
        return None
    return save_hackathon_context(session_id, phase=clean_phase)


def build_hackathon_context_prompt(session_id: str) -> str:
    """Builds a contextual prompt prefix maintaining state across turns."""
    ctx = get_hackathon_context(session_id)
    if not ctx:
        return ""
    lines = [
        "=== HACKATHON PROJECT CONTEXT ===",
        f"Phase: {ctx['current_phase'].upper()}",
    ]
    if ctx["problem_statement"]:
        lines.append(f"Problem Statement: {ctx['problem_statement']}")
    if ctx["architecture"]:
        lines.append(f"Architecture: {ctx['architecture']}")
    if ctx["mvp_scope"]:
        lines.append(f"MVP Scope: {ctx['mvp_scope']}")
    if ctx["tech_stack"]:
        lines.append(f"Tech Stack: {ctx['tech_stack']}")
    if ctx["decisions"]:
        lines.append("Key Architectural Decisions:")
        for d in ctx["decisions"]:
            lines.append(f"  - {d.get('decision')}")
    lines.append("=== END HACKATHON CONTEXT ===\n")
    return "\n".join(lines)


def idea_generation_prompt(theme: Optional[str] = None, count: int = 5) -> str:
    theme_note = f" themed around '{theme}'" if theme else ""
    return (
        f"Generate {count} hackathon project ideas{theme_note}. For each idea, provide a structured breakdown:\n"
        "- Title & One-Line Pitch: memorable name and compelling value proposition\n"
        "- Problem & Users: real pain point and target audience\n"
        "- Tech Stack & Architecture: key models, frameworks, edge vs cloud components\n"
        "- Hackathon Feasibility (24-48h): clear MVP scope separating must-haves from nice-to-haves\n"
        "- Live Demo Strategy: exact actions to demonstrate live without fragile typing\n"
        "- Judging Appeal: what makes it stand out against standard submissions."
    )


def proposal_prompt(project_description: str) -> str:
    return (
        "Create a comprehensive hackathon project proposal for this project. Include:\n"
        "1. Executive Summary & Value Proposition\n"
        "2. Core Problem, Target Audience, and Industry Pain Point\n"
        "3. Proposed System Architecture, Data Flow, and Key Modules\n"
        "4. Recommended Tech Stack with justifications (edge vs cloud trade-offs)\n"
        "5. 24-48 Hour MVP Milestones & Task Breakdown\n"
        "6. High-Impact Live Demo Script and User Journey\n"
        "7. Technical Risks, Hardware/Latency Bottlenecks, and Fallback Plans\n\n"
        f"Project:\n{project_description}"
    )


def comparison_prompt(comparison_description: str) -> str:
    return (
        "Compare these hackathon project directions thoroughly. Provide a side-by-side analysis of:\n"
        "1. Technical Feasibility in a 24-48 hour sprint\n"
        "2. Architecture Complexity & Hardware Requirements (VRAM, latency, dependencies)\n"
        "3. Demo Impact & 'Wow Factor' for Hackathon Judges\n"
        "4. High-Risk Failure Points & Fallback Viability\n"
        "5. Definitive Recommendation on which direction to pursue and why.\n\n"
        f"Directions to compare:\n{comparison_description}"
    )


def timeline_prompt(project_description: str, hours: int = 24) -> str:
    return (
        f"Generate a realistic, hour-by-hour {hours}-hour hackathon timeline and task breakdown for building this project:\n"
        "1. Phase 1 (Hours 0-4): Scaffolding, Core Repo Setup, API Contracts, & Hardware/Model Sanity Checks\n"
        "2. Phase 2 (Hours 4-12): Core Feature Implementation, Pipeline Wiring, & Minimum Viable Flow\n"
        "3. Phase 3 (Hours 12-18): UI / Frontend Integration, Companion App Connection, & Edge Optimization\n"
        "4. Phase 4 (Hours 18-22): Edge Case Hardening, Error Handling, Fallbacks, & Failure Recovery\n"
        "5. Phase 5 (Hours 22-24): Demo Script Rehearsal, Smoke Testing, & Pitch Deck Polish.\n\n"
        f"Project:\n{project_description}"
    )


def problem_statement_analysis_prompt(statement: str) -> str:
    return (
        "Analyze this hackathon problem statement. Identify: the core problem being solved, the target "
        "user, implicit constraints/judging criteria, and 2-3 possible solution angles.\n\n"
        f"Problem statement:\n{statement}"
    )


def architecture_prompt(project_description: str) -> str:
    return (
        "Design a system architecture for this hackathon project. Cover: main components, data flow "
        "between them, and the minimum viable tech needed for each — keep it buildable in a hackathon "
        f"timeframe, not a production system.\n\nProject:\n{project_description}"
    )


def tech_stack_prompt(project_description: str, constraints: Optional[str] = None) -> str:
    constraint_note = f" Constraints: {constraints}." if constraints else ""
    return (
        f"Recommend a tech stack for this hackathon project.{constraint_note} Prioritize tools the team "
        "can move fastest with, not the 'best' tool in the abstract. Justify each pick in one line.\n\n"
        f"Project:\n{project_description}"
    )


def mvp_breakdown_prompt(idea_description: str) -> str:
    return (
        "Break this idea into an MVP: the smallest set of features that demonstrates the core value, "
        "clearly separated from 'nice to have if time permits'.\n\n"
        f"Idea:\n{idea_description}"
    )


def task_breakdown_prompt(project_description: str, team_size: int) -> str:
    return (
        f"Break this project into parallel workstreams for {team_size} team members, minimizing "
        "blocking dependencies between people. For each member: their tasks and what they need from "
        f"the others before they can start.\n\nProject:\n{project_description}"
    )


def pitch_prompt(project_description: str, duration_minutes: int = 2) -> str:
    return (
        f"Create a {duration_minutes}-minute pitch script for this project: hook, problem, solution/demo "
        "beat, impact, and a memorable closing line.\n\n"
        f"Project:\n{project_description}"
    )


def demo_flow_prompt(project_description: str) -> str:
    return (
        "Create a live-demo flow for this project: the exact sequence of actions to show on screen, "
        "in the order that tells the best story and avoids fragile live-typing.\n\n"
        f"Project:\n{project_description}"
    )


def judging_prep_prompt(project_description: str) -> str:
    return (
        "Suggest how to improve this project's chances with judges: likely weak points a judge would "
        "probe, and one concrete improvement for each.\n\n"
        f"Project:\n{project_description}"
    )


def risk_assessment_prompt(project_description: str) -> str:
    return (
        "Identify the highest-risk part of this project — the piece most likely to fail, run out of "
        "time, or be hard to demo — and suggest a fallback for it.\n\n"
        f"Project:\n{project_description}"
    )


_DISPATCH_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"hackathon ideas?|ai hackathon ideas|project ideas?|projects? combining|hardware-aware.*ideas?|hackathon project ideas?|ideas? tailored for", re.IGNORECASE), "idea"),
    (re.compile(r"proposal|complete.*proposal|hackathon proposal", re.IGNORECASE), "proposal"),
    (re.compile(r"compare.*project|compare these|trade-offs? between|which.*direction", re.IGNORECASE), "comparison"),
    (re.compile(r"analyz.*problem statement", re.IGNORECASE), "problem_statement"),
    (re.compile(r"architecture|system design", re.IGNORECASE), "architecture"),
    (re.compile(r"tech stack|recommended stack", re.IGNORECASE), "tech_stack"),
    (re.compile(r"\bmvp\b|break.*into an mvp", re.IGNORECASE), "mvp"),
    (re.compile(r"timeline|24-hour timeline|schedule for", re.IGNORECASE), "timeline"),
    (re.compile(r"tasks for \d+|team members?|task breakdown", re.IGNORECASE), "task_breakdown"),
    (re.compile(r"pitch", re.IGNORECASE), "pitch"),
    (re.compile(r"demo flow|demo prep", re.IGNORECASE), "demo_flow"),
    (re.compile(r"improve our chances|judging|stand out to judges|winning strategy", re.IGNORECASE), "judging"),
    (re.compile(r"highest.?risk|technical risks?|risk assessment|mitigation strateg", re.IGNORECASE), "risk"),
]


_WORD_TO_NUM = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


def classify_request(message: str) -> Optional[str]:
    """Which hackathon capability this message is asking for, or None if it doesn't match any."""
    for pattern, kind in _DISPATCH_PATTERNS:
        if pattern.search(message):
            return kind
    return None


def dispatch(message: str, project_description: Optional[str] = None, team_size: Optional[int] = None) -> Optional[str]:
    """
    Build the right prompt for `message`, or return None if this
    doesn't look like a hackathon-assistant request at all (caller
    should fall back to a generic prompt in that case).
    """
    kind = classify_request(message)
    if kind is None:
        return None
    desc = project_description or message

    # Count extraction for ideas
    count = 5
    m_num = re.search(r"\b(\d+)\b", message)
    if m_num:
        count = int(m_num.group(1))
    else:
        for w, n in _WORD_TO_NUM.items():
            if re.search(rf"\b{w}\b", message, re.IGNORECASE):
                count = n
                break

    # Theme extraction
    theme = None
    theme_match = re.search(r"(?:combining|around|themed|focusing on|tailored for|on)\s+([^.,;]+)", message, re.IGNORECASE)
    if theme_match:
        theme = theme_match.group(1).strip()
    elif "physical ai" in message.lower() or "edge ai" in message.lower():
        theme = "Physical AI and Edge AI"
    elif "rtx 4050" in message.lower():
        theme = "Local RTX 4050 Edge Deployment"

    if kind == "idea":
        return idea_generation_prompt(theme=theme, count=count)
    if kind == "proposal":
        return proposal_prompt(desc)
    if kind == "comparison":
        return comparison_prompt(desc)
    if kind == "timeline":
        return timeline_prompt(desc)
    if kind == "problem_statement":
        return problem_statement_analysis_prompt(desc)
    if kind == "architecture":
        return architecture_prompt(desc)
    if kind == "tech_stack":
        return tech_stack_prompt(desc)
    if kind == "mvp":
        return mvp_breakdown_prompt(desc)
    if kind == "task_breakdown":
        match = re.search(r"(\d+)", message)
        n = team_size or (int(match.group(1)) if match else 3)
        return task_breakdown_prompt(desc, n)
    if kind == "pitch":
        match = re.search(r"(\d+)\s*-?\s*minute", message)
        mins = int(match.group(1)) if match else 2
        return pitch_prompt(desc, duration_minutes=mins)
    if kind == "demo_flow":
        return demo_flow_prompt(desc)
    if kind == "judging":
        return judging_prep_prompt(desc)
    if kind == "risk":
        return risk_assessment_prompt(desc)
    return None
