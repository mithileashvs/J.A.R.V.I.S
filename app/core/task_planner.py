"""
JARVIS task planner (Phase 5, Section 4).

Lightweight, structured multi-step planning — deliberately NOT an
"agent that improvises shell commands." Plans are built from a small
set of named planners (one per known goal shape: exam prep, hackathon
environment prep, generic study/task breakdown). Each TaskStep names a
concrete tool (if any) rather than free text, so execution — when the
user approves a plan — goes through the existing tool_registry +
permission_manager exactly like any other tool call. This module never
executes anything itself.

Section 4's example objects are implemented literally:

    TaskPlan(goal="Prepare coding environment", steps=[...], requires_confirmation=True)
"""

from dataclasses import dataclass, field
from enum import Enum
import json
import os
import re
import uuid
from typing import Any, Callable, Optional

MAX_PLAN_STEPS = int(os.getenv("JARVIS_MAX_PLAN_STEPS", "10"))


class StepStatus(str, Enum):
    PENDING = "PENDING"
    DONE = "DONE"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


@dataclass
class TaskStep:
    description: str
    # Name of a tool_registry tool this step would run, if any. None
    # means the step is informational/LLM-only (e.g. "ask what subject
    # if unknown") and never reaches the permission system at all.
    tool_name: Optional[str] = None
    tool_args: dict = field(default_factory=dict)
    status: StepStatus = StepStatus.PENDING
    result: Optional[str] = None
    step_id: str = ""
    dependencies: list[str] = field(default_factory=list)
    expected_result: str = ""
    risk_classification: str = "READ_ONLY"      # READ_ONLY | STATE_CHANGING | DESTRUCTIVE | BLOCKED
    requires_confirmation: bool = False
    evidence: Optional[str] = None
    failure_behavior: str = "HALT"              # HALT | SKIP | RECOVER
    verification_status: str = "UNVERIFIED"     # UNVERIFIED | VERIFIED_SUCCESS | VERIFIED_FAILURE


@dataclass
class TaskPlan:
    goal: str
    steps: list[TaskStep]
    # Section 4: "The planner must NOT execute dangerous or
    # irreversible actions without permission." Any plan containing a
    # step that maps to a non-SAFE tool must have this set True — see
    # _plan_requires_confirmation() below, which derives this rather
    # than trusting a caller-supplied flag, so a planner author can't
    # forget to set it.
    requires_confirmation: bool = True
    notes: list[str] = field(default_factory=list)
    plan_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    principal_id: str = ""
    session_id: str = ""
    constraints: list[str] = field(default_factory=list)
    is_private: bool = False
    reasoning_summary: str = ""

    def __post_init__(self) -> None:
        for idx, step in enumerate(self.steps, start=1):
            if not step.step_id:
                step.step_id = f"step_{idx}"
            if step.tool_name and step.tool_name not in _SAFE_PLANNING_TOOLS:
                step.requires_confirmation = True
                if step.risk_classification == "READ_ONLY":
                    step.risk_classification = "STATE_CHANGING"
        self.requires_confirmation = _plan_requires_confirmation(self.steps)

    def to_text(self) -> str:
        lines = [f"PLAN ({self.plan_id[:8]}): {self.goal}"]
        if self.reasoning_summary:
            lines.append(f"Summary: {self.reasoning_summary}")
        if self.constraints:
            lines.append(f"Constraints: {', '.join(self.constraints)}")
        lines.append("")
        for i, step in enumerate(self.steps, start=1):
            marker = {
                StepStatus.PENDING: " ",
                StepStatus.DONE: "x",
                StepStatus.FAILED: "!",
                StepStatus.SKIPPED: "-",
            }[step.status]
            deps = f" [after: {', '.join(step.dependencies)}]" if step.dependencies else ""
            conf = " [CONFIRM]" if step.requires_confirmation else ""
            lines.append(f"  [{marker}] {i}. {step.description}{deps}{conf}")
            if step.result:
                lines.append(f"        -> {step.result}")
        if self.notes:
            lines.append("")
            lines.extend(f"Note: {n}" for n in self.notes)
        return "\n".join(lines)


# Tools that are known-SAFE and read-only enough that a plan made
# entirely of them doesn't need up-front confirmation of the whole
# plan (individual CONFIRM/BLOCKED steps still go through
# permission_manager exactly as normal when the step actually runs —
# this only affects whether the *plan itself* is presented as
# "I'll do this" vs "here's what I'd do, proceed?").
_SAFE_PLANNING_TOOLS = {
    None, "inspect_environment", "read_terminal_output", "analyze_code",
    "gather_context", "get_weather", "search_web", "read_file", "read_relevant_file",
    "list_directory", "search_code", "find_files", "git_status", "git_diff", "git_log",
    "inspect_project", "get_system_status", "check_port_usage", "list_processes",
}

_MUTATING_TOOLS = {
    "write_file", "create_file", "apply_fix", "delete_file", "remove_file",
    "system_clean_junk", "execute_git_state_change", "run_terminal_command",
    "open_application", "close_application", "send_email",
}


def _plan_requires_confirmation(steps: list[TaskStep]) -> bool:
    return any(step.tool_name not in _SAFE_PLANNING_TOOLS or step.requires_confirmation for step in steps)


def _get_default_registry():
    try:
        from app.tools.tool_registry import tool_registry
        return tool_registry
    except Exception:
        try:
            import tool_registry as tr_mod
            return tr_mod.tool_registry
        except Exception:
            return None


def _violates_plan_constraint(step: TaskStep, constraints: list[str]) -> Optional[str]:
    tname = (step.tool_name or "").lower()
    args_str = json.dumps(step.tool_args or {}, sort_keys=True, default=str).lower()
    desc_lower = step.description.lower()
    for c in constraints:
        if c in ("NO_MODIFY_FILES", "ONLY_INSPECT"):
            if tname in ("write_file", "create_file", "apply_fix", "delete_file", "remove_file", "execute_git_state_change", "rollback_fix"):
                return f"Step '{step.description}' violates constraint {c}"
            if tname == "run_terminal_command" and any(k in args_str for k in ("write", "sed ", "rm ", "del ", "git commit", "git add", "git reset", "git push")):
                return f"Terminal step '{step.description}' violates constraint {c}"
        if c == "ONLY_INSPECT" and tname in ("run_terminal_command", "run_tests", "open_application", "close_application", "send_email", "system_clean_junk"):
            return f"Step '{step.description}' violates constraint ONLY_INSPECT"
        if c == "NO_DELETE" and (tname in ("delete_file", "remove_file", "system_clean_junk") or any(k in args_str for k in ("rm ", "del ", "rmdir", "clean"))):
            return f"Step '{step.description}' violates constraint NO_DELETE"
        if c == "NO_INSTALL" and any(k in args_str or k in desc_lower for k in ("pip install", "npm install", "apt install", "brew install", "install ")):
            return f"Step '{step.description}' violates constraint NO_INSTALL"
        if c == "NO_DOWNLOAD" and any(k in args_str or k in desc_lower for k in ("download", "ollama pull", "wget ", "curl ", "git clone")):
            return f"Step '{step.description}' violates constraint NO_DOWNLOAD"
        if c in ("NO_EXECUTE_COMMAND", "NO_EXECUTE_COMMANDS") and tname in ("run_terminal_command", "run_tests"):
            return f"Step '{step.description}' violates constraint {c}"
        if c in ("NO_COMMIT_OR_PUSH", "NO_GIT_PUSH") and (tname == "execute_git_state_change" or any(k in args_str or k in desc_lower for k in ("git push", "git commit", "git add", "git reset"))):
            return f"Step '{step.description}' violates constraint {c}"
        if c == "NO_RUN_TESTS" and (tname == "run_tests" or "pytest" in args_str):
            return f"Step '{step.description}' violates constraint NO_RUN_TESTS"
    return None


def validate_plan(
    plan: TaskPlan,
    *,
    registry: Optional[Any] = None,
    max_steps: int = MAX_PLAN_STEPS,
) -> tuple[bool, list[str]]:
    """
    Validate a TaskPlan structurally and against authoritative tool/permission/path security policies.
    Never grants permissions; a model-generated or heuristic plan is strictly a proposal.
    Returns (is_valid, errors).
    """
    errors: list[str] = []
    if not isinstance(plan, TaskPlan):
        return False, ["Plan must be a TaskPlan instance."]
    if not plan.steps:
        return False, ["Plan must contain at least one step."]
    if len(plan.steps) > max_steps:
        errors.append(f"Plan exceeds maximum allowed steps ({len(plan.steps)} > {max_steps}).")

    seen_ids: set[str] = set()
    for idx, step in enumerate(plan.steps, start=1):
        if not step.step_id:
            step.step_id = f"step_{idx}"
        if step.step_id in seen_ids:
            errors.append(f"Duplicate step_id '{step.step_id}'.")
        seen_ids.add(step.step_id)

    # Validate dependencies exist and detect cycles via DFS
    adj: dict[str, list[str]] = {}
    for step in plan.steps:
        adj[step.step_id] = list(step.dependencies)
        for dep in step.dependencies:
            if dep == step.step_id:
                errors.append(f"Step '{step.step_id}' cannot depend on itself.")
            elif dep not in seen_ids:
                errors.append(f"Step '{step.step_id}' references missing dependency '{dep}'.")

    visit_state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done

    def _has_cycle(node: str) -> bool:
        st = visit_state.get(node, 0)
        if st == 1:
            return True
        if st == 2:
            return False
        visit_state[node] = 1
        for dep in adj.get(node, []):
            if dep in adj and _has_cycle(dep):
                return True
        visit_state[node] = 2
        return False

    for sid in adj:
        if _has_cycle(sid):
            errors.append(f"Circular dependency detected involving '{sid}'.")
            break

    active_reg = registry if registry is not None else _get_default_registry()
    seen_actions: set[str] = set()

    try:
        from app.tools.permissions import PermissionLevel
    except ImportError:
        PermissionLevel = None

    try:
        from app.security.path_security import validate_safe_path
    except ImportError:
        validate_safe_path = None

    for step in plan.steps:
        # Constraint check
        c_err = _violates_plan_constraint(step, plan.constraints)
        if c_err:
            errors.append(c_err)

        if step.tool_name:
            # Duplicate identical action prevention
            action_sig = f"{step.tool_name}:{json.dumps(step.tool_args or {}, sort_keys=True, default=str)}"
            if action_sig in seen_actions:
                errors.append(f"Repeated identical action detected: '{step.tool_name}'.")
            seen_actions.add(action_sig)

            # Path safety check for filesystem arguments
            if validate_safe_path is not None and isinstance(step.tool_args, dict):
                for key in ("file_path", "path", "target_path", "directory"):
                    raw_path = step.tool_args.get(key)
                    if isinstance(raw_path, str) and raw_path.strip():
                        if "\x00" in raw_path or ".." in raw_path.replace("\\", "/").split("/"):
                            errors.append(f"Unsafe path argument in step '{step.step_id}': {key}={raw_path!r}")
                        else:
                            try:
                                validate_safe_path(raw_path, allow_absolute=True)
                            except Exception:
                                errors.append(f"Path outside authorized boundary in step '{step.step_id}': {key}={raw_path!r}")

            # Authoritative ToolRegistry + dynamic_classifier check
            if active_reg is not None:
                spec = active_reg.get(step.tool_name)
                if spec is None:
                    errors.append(f"Unknown or unapproved tool '{step.tool_name}' in step '{step.step_id}'.")
                    continue
                if not getattr(spec, "implemented", True):
                    errors.append(f"Unimplemented tool '{step.tool_name}' in step '{step.step_id}'.")
                    continue

                eff_perm = getattr(spec, "permission", None)
                if getattr(spec, "dynamic_classifier", None) is not None:
                    try:
                        cls_level, cls_reason = spec.dynamic_classifier(step.tool_args or {})
                        if PermissionLevel is not None:
                            rank = {PermissionLevel.SAFE: 0, PermissionLevel.CONFIRM: 1, PermissionLevel.BLOCKED: 2}
                            if rank.get(cls_level, 2) >= rank.get(eff_perm, 0):
                                eff_perm = cls_level
                            if eff_perm == PermissionLevel.BLOCKED:
                                errors.append(f"Blocked operation in step '{step.step_id}': {cls_reason}")
                    except Exception as exc:
                        errors.append(f"Tool classification failed for '{step.tool_name}': {exc}")

                if PermissionLevel is not None:
                    if eff_perm == PermissionLevel.BLOCKED:
                        errors.append(f"Tool '{step.tool_name}' is BLOCKED in step '{step.step_id}'.")
                    elif eff_perm == PermissionLevel.CONFIRM:
                        step.requires_confirmation = True
                        if step.risk_classification == "READ_ONLY":
                            step.risk_classification = "STATE_CHANGING"
                    else:
                        step.requires_confirmation = step.tool_name not in _SAFE_PLANNING_TOOLS
        else:
            step.requires_confirmation = False
            step.risk_classification = "READ_ONLY"

    plan.requires_confirmation = _plan_requires_confirmation(plan.steps)
    return len(errors) == 0, errors


def decompose_objective(
    objective: str,
    *,
    structured_intent: Optional[Any] = None,
    context: Optional[Any] = None,
    memory_context: Optional[Any] = None,
    principal_id: str = "",
    session_id: str = "",
    max_steps: int = MAX_PLAN_STEPS,
) -> TaskPlan:
    """
    Decompose a complex natural-language objective into a structured, bounded,
    validated TaskPlan with explicit dependencies, verification steps, constraints,
    and privacy metadata propagation (Phase 5 Tasks D & E).
    """
    text = (objective or "").strip()
    lower = text.lower()
    if structured_intent is None:
        try:
            from app.conversation.intent_router import analyze_structured_intent
            structured_intent = analyze_structured_intent(text)
        except Exception:
            structured_intent = None

    constraints = list(getattr(structured_intent, "constraints", []) or [])
    is_private = bool(
        memory_context is not None and (
            getattr(memory_context, "is_private", False)
            or getattr(memory_context, "local_only", False)
            or bool(getattr(memory_context, "text", ""))
        )
    )
    active_proj = getattr(context, "active_project_path", None) if context else None
    ref_files = list(getattr(structured_intent, "referenced_files", []) or [])
    target_file = ref_files[0] if ref_files else None

    steps: list[TaskStep] = []
    missing_info: list[str] = []

    if getattr(structured_intent, "is_discussion_only", False):
        steps = [
            TaskStep(
                step_id="step_1",
                description=f"Analyze and explain request without execution: {text}",
                expected_result="Clear explanation honoring read-only discussion boundary",
                risk_classification="READ_ONLY",
                requires_confirmation=False,
            ),
            TaskStep(
                step_id="step_2",
                description="Verify no state-changing tools were invoked",
                dependencies=["step_1"],
                expected_result="Zero side effects confirmed",
                risk_classification="READ_ONLY",
                requires_confirmation=False,
            ),
        ]
    elif "hackathon" in lower and "environment" in lower:
        return plan_hackathon_environment(project_name=active_proj)
    elif "exam" in lower:
        return plan_exam_prep()
    elif getattr(structured_intent, "is_conditional", False) and getattr(structured_intent, "dependencies", None):
        dep_info = structured_intent.dependencies[0]
        cond_text = dep_info.get("condition", "")
        then_text = dep_info.get("then", "")
        if "test" in cond_text.lower() or "pytest" in cond_text.lower():
            steps.append(TaskStep(
                step_id="step_1",
                description=f"Evaluate prerequisite condition: {cond_text}",
                tool_name="run_tests" if "NO_RUN_TESTS" not in constraints else "read_terminal_output",
                expected_result="Test suite status verified via exit code",
                risk_classification="READ_ONLY" if "NO_RUN_TESTS" in constraints else "STATE_CHANGING",
            ))
        else:
            steps.append(TaskStep(
                step_id="step_1",
                description=f"Inspect condition: {cond_text}",
                tool_name="gather_context",
                expected_result="Condition evaluated from real state",
                risk_classification="READ_ONLY",
            ))
        steps.append(TaskStep(
            step_id="step_2",
            description=f"Conditional action (only if step_1 succeeds): {then_text}",
            dependencies=["step_1"],
            expected_result="Outcome generated and verified against step_1",
            risk_classification="READ_ONLY",
        ))
    elif "summarize" in lower or "summarise" in lower:
        if target_file:
            steps.append(TaskStep(
                step_id="step_1",
                description=f"Read target file '{target_file}' safely (read-only)",
                tool_name="read_relevant_file",
                tool_args={"file_path": target_file},
                expected_result="File contents retrieved without modification",
                risk_classification="READ_ONLY",
            ))
        else:
            missing_info.append("target file path")
            steps.append(TaskStep(
                step_id="step_1",
                description="Identify target document or file from session context",
                tool_name="gather_context",
                expected_result="Target identified or clarification requested",
                risk_classification="READ_ONLY",
            ))
        steps.append(TaskStep(
            step_id="step_2",
            description="Produce concise summary preserving active user constraints",
            dependencies=["step_1"],
            expected_result="Accurate summary grounded in read evidence; zero file changes",
            risk_classification="READ_ONLY",
        ))
    elif any(k in lower for k in ("log", "error", "debug", "fail", "bug", "issue")):
        steps.append(TaskStep(
            step_id="step_1",
            description="Gather project and session context",
            tool_name="gather_context",
            expected_result="Active project/session context collected",
            risk_classification="READ_ONLY",
        ))
        steps.append(TaskStep(
            step_id="step_2",
            description="Inspect recent terminal/log output for concrete errors",
            tool_name="read_terminal_output",
            dependencies=["step_1"],
            expected_result="Actual error output extracted if present",
            risk_classification="READ_ONLY",
        ))
        if target_file:
            steps.append(TaskStep(
                step_id="step_3",
                description=f"Run static analysis on '{target_file}'",
                tool_name="analyze_code",
                tool_args={"file_path": target_file},
                dependencies=["step_2"],
                expected_result="Static issues identified",
                risk_classification="READ_ONLY",
            ))
        elif active_proj:
            steps.append(TaskStep(
                step_id="step_3",
                description=f"Inspect project structure in '{active_proj}'",
                tool_name="inspect_project",
                tool_args={"path": active_proj},
                dependencies=["step_2"],
                expected_result="Project layout and entry points identified",
                risk_classification="READ_ONLY",
            ))
        else:
            missing_info.append("target project or file")
        last_id = steps[-1].step_id
        steps.append(TaskStep(
            step_id=f"step_{len(steps) + 1}",
            description="Synthesize diagnosis and propose bounded solution honoring constraints",
            dependencies=[last_id],
            expected_result="Evidence-backed recommendation (no unauthorized mutations)",
            risk_classification="READ_ONLY",
        ))
    else:
        sub_goals = [structured_intent.primary_objective] + list(structured_intent.secondary_objectives) if structured_intent else [text]
        prev_id: Optional[str] = None
        for idx, sub in enumerate(sub_goals[:max_steps], start=1):
            sid = f"step_{idx}"
            sub_lower = sub.lower()
            tname: Optional[str] = None
            targs: dict[str, Any] = {}
            if "git status" in sub_lower:
                tname = "git_status"
            elif "project" in sub_lower and any(w in sub_lower for w in ("inspect", "review", "open")) and active_proj:
                tname = "inspect_project"
                targs = {"path": active_proj}
            elif "system" in sub_lower or "cpu" in sub_lower or "ram" in sub_lower:
                tname = "get_system_status"
            steps.append(TaskStep(
                step_id=sid,
                description=sub,
                tool_name=tname,
                tool_args=targs,
                dependencies=[prev_id] if prev_id else [],
                expected_result=f"Completed: {sub}",
            ))
            prev_id = sid

    notes = []
    if missing_info:
        notes.append(f"Missing information: {', '.join(missing_info)}")
    summary = (
        f"Objective='{text[:80]}'; known_project={bool(active_proj)}; "
        f"steps={len(steps)}; constraints={constraints or 'none'}"
    )
    plan = TaskPlan(
        goal=text or "Execute task",
        steps=steps[:max_steps],
        notes=notes,
        principal_id=principal_id,
        session_id=session_id,
        constraints=constraints,
        is_private=is_private,
        reasoning_summary=summary,
    )
    validate_plan(plan, max_steps=max_steps)
    return plan


def plan_hackathon_environment(project_name: Optional[str] = None) -> TaskPlan:
    """Section 4's literal example: 'Prepare my coding environment for the hackathon.'"""
    target = project_name or "the current project"
    steps = [
        TaskStep(f"Identify current project ({target})", tool_name="gather_context"),
        TaskStep("Check required files are present", tool_name="inspect_environment"),
        TaskStep("Check Python/Node environment is available", tool_name="inspect_environment"),
        TaskStep("Check Git status for uncommitted changes", tool_name="run_terminal_command",
                  tool_args={"command": "git status"}),
        TaskStep("Check dependencies are installed", tool_name="run_tests"),
        TaskStep("Report any problems found"),
    ]
    return TaskPlan(
        goal=f"Prepare coding environment for the hackathon ({target})",
        steps=steps,
        requires_confirmation=_plan_requires_confirmation(steps),
    )


def plan_exam_prep(subject: Optional[str] = None) -> TaskPlan:
    """Section 4's other literal example: 'Help me prepare for tomorrow's exam.'"""
    steps: list[TaskStep] = []
    if not subject:
        steps.append(TaskStep("Ask the user which subject the exam covers"))
    steps += [
        TaskStep(f"Check available study material for {subject or 'the subject'}"),
        TaskStep("Generate a study plan"),
        TaskStep("Create a revision timetable"),
        TaskStep("Offer revision questions / a quiz"),
    ]
    return TaskPlan(
        goal=f"Prepare for exam{f' ({subject})' if subject else ''}",
        steps=steps,
        requires_confirmation=_plan_requires_confirmation(steps),
    )


def plan_debug_investigation(target_file: Optional[str] = None) -> TaskPlan:
    """
    Mirrors debug_mode.py's own step sequence as a TaskPlan so it can
    be previewed/described the same way other plans are, without
    duplicating Investigation's actual execution logic — this planner
    is descriptive only; debug_mode.Investigation remains the single
    authoritative implementation that actually runs these steps.
    """
    steps = [
        TaskStep("Gather context", tool_name="gather_context"),
        TaskStep(f"Identify target file{f' ({target_file})' if target_file else ''}"),
        TaskStep("Check terminal output for a live error", tool_name="read_terminal_output"),
        TaskStep("Analyze code", tool_name="analyze_code",
                  tool_args={"file_path": target_file} if target_file else {}),
        TaskStep("Check project memory for known issues"),
        TaskStep("Form diagnosis"),
    ]
    return TaskPlan(
        goal=f"Debug{f' {target_file}' if target_file else ''}",
        steps=steps,
        requires_confirmation=_plan_requires_confirmation(steps),
    )


# Registry of named planners, keyed by a short id used by
# create_plan(). Each planner is a plain callable(**kwargs) -> TaskPlan
# so new goal shapes can be added without touching create_plan().
_PLANNERS: dict[str, Callable[..., TaskPlan]] = {
    "hackathon_environment": plan_hackathon_environment,
    "exam_prep": plan_exam_prep,
    "debug_investigation": plan_debug_investigation,
}


def create_plan(kind: str, **kwargs) -> TaskPlan:
    """
    Look up a named planner and build a TaskPlan. Raises ValueError for
    an unknown kind rather than silently returning an empty plan —
    callers (main.py) should catch this and fall back to a plain LLM
    response instead of pretending a plan exists.
    """
    planner = _PLANNERS.get(kind)
    if planner is None:
        raise ValueError(f"No planner registered for '{kind}'. Known: {sorted(_PLANNERS)}")
    return planner(**kwargs)


def available_plans() -> list[str]:
    return sorted(_PLANNERS)


def advance_step(plan: TaskPlan, index: int, status: StepStatus, result: Optional[str] = None) -> TaskPlan:
    """Mutates and returns the plan — used by a caller driving execution step by step."""
    if index < 0 or index >= len(plan.steps):
        raise IndexError(f"Step index {index} out of range for plan with {len(plan.steps)} steps.")
    plan.steps[index].status = status
    plan.steps[index].result = result
    return plan
