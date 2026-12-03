"""
JARVIS confidence system (Phase 5, Section 12/13).

Turns "how sure am I about what the user wants" into one of three
levels — HIGH / MEDIUM / LOW — and a recommended next action. This
module makes a *recommendation only*; it has no ability to run
anything itself and never touches permissions.py or tool_registry.py
directly. The actual execute/confirm/block decision for a given tool
call still goes through the existing Permission Manager exactly as it
does today — this module cannot be used to bypass that, by design
(Section 12: "Never allow the LLM to bypass the permission system
because it is highly confident").

What this module actually decides: whether JARVIS should (a) just go
ahead and let the normal permission flow run, (b) ask a one-line
"are you sure you meant X" confirmation before even attempting the
action, or (c) stop and ask a clarifying question because it doesn't
know what the user wants yet. That's a conversational decision, not a
security one — security is still 100% permissions.py's job.
"""

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class Confidence(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class RecommendedAction(str, Enum):
    PROCEED = "PROCEED"                    # let the normal permission flow run
    CONFIRM_INTENT = "CONFIRM_INTENT"      # ask "did you mean X?" before attempting
    CLARIFY = "CLARIFY"                    # stop, ask what they actually want


class EvidenceType(str, Enum):
    """Distinguishes factual evidence from assumptions or gaps (Task N)."""
    VERIFIED_FACT = "VERIFIED_FACT"
    SUPPORTED_INFERENCE = "SUPPORTED_INFERENCE"
    ASSUMPTION = "ASSUMPTION"
    UNCERTAIN = "UNCERTAIN"
    MISSING_INFO = "MISSING_INFO"


@dataclass
class ConfidenceDecision:
    confidence: Confidence
    action: RecommendedAction
    reason: str
    evidence_type: EvidenceType = EvidenceType.SUPPORTED_INFERENCE
    missing_prerequisites: tuple[str, ...] = ()


# Below this, JARVIS shouldn't guess at all — matches intent_router.py's
# own fallback-to-GENERAL_CHAT behavior on classification failure
# (confidence 0.0), so LOW here lines up with "the router itself wasn't
# sure" rather than introducing a second, inconsistent threshold.
_LOW_THRESHOLD = 0.45
# Above this, treat the classification as solid enough to act on
# without double-checking, unless the action itself is consequential.
_HIGH_THRESHOLD = 0.75


def evaluate(
    intent_confidence: float,
    *,
    is_consequential: bool,
    reference_resolution_confidence: Optional[float] = None,
) -> ConfidenceDecision:
    """
    Combine the intent router's own confidence with (optionally) how
    sure the reference resolver was about resolving a contextual
    command ("open it", "the second one") into something concrete.

    is_consequential marks whether the action this intent would lead
    to has real-world effect if wrong (running a command, modifying a
    file, deleting something) vs. purely informational (answering a
    question, explaining code). Section 12's HIGH/MEDIUM/LOW table is
    defined in terms of "the action" being consequential or not, so
    that's a required input rather than something this module infers.
    """
    combined = intent_confidence
    if reference_resolution_confidence is not None:
        # A reference that couldn't be resolved caps the combined
        # confidence — being sure about the *verb* ("open") doesn't
        # help if we're not sure what "it" refers to.
        combined = min(combined, reference_resolution_confidence)

    if combined < _LOW_THRESHOLD:
        return ConfidenceDecision(
            confidence=Confidence.LOW,
            action=RecommendedAction.CLARIFY,
            reason=f"Combined confidence {combined:.2f} is below the clarify threshold.",
        )

    if combined < _HIGH_THRESHOLD or is_consequential:
        # MEDIUM confidence always asks for confirmation on anything
        # consequential too — a HIGH-confidence guess about a
        # destructive action still gets a "did you mean X?" per
        # Section 12 ("MEDIUM: Ask confirmation if the action is
        # consequential"), read together with Section 13's stricter
        # rule for destructive actions.
        level = Confidence.HIGH if combined >= _HIGH_THRESHOLD else Confidence.MEDIUM
        reason = (
            "Consequential action — confirming intent before proceeding."
            if is_consequential and level == Confidence.HIGH
            else f"Combined confidence {combined:.2f} is in the confirm range."
        )
        return ConfidenceDecision(
            confidence=level,
            action=RecommendedAction.CONFIRM_INTENT,
            reason=reason,
        )

    return ConfidenceDecision(
        confidence=Confidence.HIGH,
        action=RecommendedAction.PROCEED,
        reason=f"Combined confidence {combined:.2f} is high and the action is not consequential.",
        evidence_type=EvidenceType.VERIFIED_FACT if combined >= 0.88 else EvidenceType.SUPPORTED_INFERENCE,
    )


def evaluate_with_evidence(
    intent_confidence: float,
    *,
    is_consequential: bool,
    reference_resolution_confidence: Optional[float] = None,
    tool_reliability: float = 1.0,
    data_freshness: float = 1.0,
    verification_status: str = "UNVERIFIED",  # VERIFIED | PARTIAL | UNVERIFIED | FAILED
    missing_prerequisites: Optional[list[str]] = None,
    contradiction_detected: bool = False,
) -> ConfidenceDecision:
    """Comprehensive confidence + evidence-quality evaluation (Task N).

    Combines intent clarity, reference certainty, tool reliability, data
    freshness, verification outcomes, missing prerequisites, and
    contradictions. Never weakens permissions.py authority.
    """
    missing = tuple(m.strip() for m in (missing_prerequisites or []) if str(m).strip())
    if missing:
        return ConfidenceDecision(
            confidence=Confidence.LOW,
            action=RecommendedAction.CLARIFY,
            reason=f"Missing prerequisite(s): {', '.join(missing)}.",
            evidence_type=EvidenceType.MISSING_INFO,
            missing_prerequisites=missing,
        )

    if contradiction_detected or verification_status.upper() == "FAILED":
        return ConfidenceDecision(
            confidence=Confidence.LOW,
            action=RecommendedAction.CLARIFY,
            reason="Contradicting evidence or verification failure detected; clarification required.",
            evidence_type=EvidenceType.UNCERTAIN,
        )

    effective = max(0.0, min(1.0, float(intent_confidence)))
    if reference_resolution_confidence is not None:
        effective = min(effective, max(0.0, min(1.0, float(reference_resolution_confidence))))
    effective = min(effective, max(0.0, min(1.0, float(tool_reliability))))
    if data_freshness < 0.6:
        effective = min(effective, 0.7)

    base = evaluate(
        effective,
        is_consequential=is_consequential,
        reference_resolution_confidence=None,
    )
    ver_upper = (verification_status or "UNVERIFIED").upper()
    if ver_upper == "VERIFIED" and base.confidence == Confidence.HIGH and data_freshness >= 0.8:
        ev_type = EvidenceType.VERIFIED_FACT
    elif base.confidence == Confidence.LOW:
        ev_type = EvidenceType.UNCERTAIN
    elif ver_upper == "PARTIAL" or data_freshness < 0.7:
        ev_type = EvidenceType.ASSUMPTION
    else:
        ev_type = EvidenceType.SUPPORTED_INFERENCE

    return ConfidenceDecision(
        confidence=base.confidence,
        action=base.action,
        reason=base.reason,
        evidence_type=ev_type,
        missing_prerequisites=(),
    )
