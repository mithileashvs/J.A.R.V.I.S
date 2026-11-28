"""
JARVIS entity-type resolution.

The missing middle step of:

    INTENT -> ENTITY TYPE -> REFERENCE RESOLUTION -> ACTION

ROOT CAUSE THIS EXISTS TO FIX
------------------------------
main.py decided which *thing* "analyze this ..." referred to by asking
whether the message mentioned any word from one of two flat lists —
_VISUAL_REFERENCE_WORDS and _DOCUMENT_REFERENCE_WORDS. Both lists
contained the bare pronouns "this", "that" and "it", and the image
branch was tested first and unconditionally. The consequences were
deterministic, not occasional:

    "Analyze this project"  -> matched "this" -> analyzed the last IMAGE
    "Analyze this PDF"      -> matched "this" -> analyzed the last IMAGE
    "Analyze this image"    -> with no image cached, matched "this" in
                               the document list -> analyzed the DOCUMENT

The type noun the user actually said ("project", "PDF", "image") was
never consulted; only the pronoun next to it was. No amount of adding
phrases to those lists fixes that, because the lists are the bug.

THE RULE
--------
1. If the message names an entity TYPE explicitly, that type wins
   outright. "this project" is a project even if an image was uploaded
   ten seconds ago. An explicit noun is evidence; a pronoun is not.
2. If the message is a bare reference ("what is its status?", "analyze
   this") with no type noun, resolve to the MOST RECENTLY ESTABLISHED
   entity — ranked by when each candidate was actually recorded, not by
   a fixed priority order that would always favour the same type.
3. If neither applies, return UNKNOWN and let the caller fall through
   to the ordinary pipeline. Guessing is what produced the bug.

This module is pure: text plus candidate metadata in, a decision out.
It performs no I/O, calls no LLM, and executes nothing.
"""

import re
from dataclasses import dataclass
from typing import Optional

# Entity types this resolver can name.
IMAGE = "image"
DOCUMENT = "document"
PROJECT = "project"
FILE = "file"
SCREEN = "screen"
UNKNOWN = None

# Explicit type nouns. Matched as whole words so "documentation" is not
# a "document" and "projection" is not a "project". Order within a type
# does not matter; a message naming two different types is treated as
# ambiguous (see resolve).
_TYPE_NOUNS = {
    IMAGE: (
        r"images?", r"screenshots?", r"pictures?", r"photos?", r"diagrams?",
        r"png", r"jpe?g", r"figures?", r"charts?",
    ),
    DOCUMENT: (
        r"pdfs?", r"documents?", r"docs?", r"docx", r"papers?", r"reports?",
        r"resumes?", r"cvs?", r"spreadsheets?", r"csvs?", r"txt", r"text files?",
        r"specs?", r"specifications?",
    ),
    PROJECT: (
        r"projects?", r"repos?", r"repository", r"repositories",
        r"codebases?", r"workspaces?", r"solutions?",
    ),
    FILE: (
        r"files?", r"scripts?", r"modules?", r"source files?",
        r"functions?", r"methods?", r"classes?",
    ),
    SCREEN: (
        r"screens?", r"windows?", r"displays?", r"monitors?",
    ),
}

_TYPE_PATTERNS = {
    kind: re.compile(r"\b(?:" + "|".join(nouns) + r")\b", re.IGNORECASE)
    for kind, nouns in _TYPE_NOUNS.items()
}

# Bare contextual references — a pronoun with no noun attached. These
# are the ONLY words that should trigger recency-based resolution, and
# on their own they are never evidence of a type.
_BARE_REFERENCE_RE = re.compile(
    r"\b(this|that|it|its|these|those|them|the above|the attached|the uploaded)\b",
    re.IGNORECASE,
)


@dataclass
class EntityResolution:
    entity_type: Optional[str]
    confidence: float          # 0.0 (nothing) .. 1.0 (explicit noun)
    was_referential: bool
    reason: str = ""
    ambiguous_types: tuple = ()


def detect_entity_type(message: str) -> Optional[str]:
    """The entity type explicitly NAMED in the message, or None.

    Returns None — not a guess — when the message names zero types or
    more than one. Callers treat None as "no explicit type", which is
    what sends a bare reference down the recency path.
    """
    if not message:
        return None
    matched = [kind for kind, pattern in _TYPE_PATTERNS.items() if pattern.search(message)]
    if len(matched) == 1:
        return matched[0]
    return None


def detected_types(message: str) -> tuple:
    """Every type named in the message (for reporting ambiguity)."""
    if not message:
        return ()
    return tuple(kind for kind, pattern in _TYPE_PATTERNS.items() if pattern.search(message))


def is_bare_reference(message: str) -> bool:
    """A pronoun-style reference with no entity type named alongside it."""
    if not message:
        return False
    return bool(_BARE_REFERENCE_RE.search(message)) and not detected_types(message)


def resolve(message: str, candidates: dict) -> EntityResolution:
    """Decide which entity type the message is pointing at.

    candidates: {entity_type: metadata-or-None}. Metadata may carry a
    "stored_at" float (epoch seconds) used to rank recency; a candidate
    with no timestamp still counts as present, just ranked oldest. A
    type whose candidate is None is treated as not available — the
    resolver will not name a type there is nothing behind.
    """
    available = {k: v for k, v in (candidates or {}).items() if v}

    named = detected_types(message)

    # 1. Exactly one explicit type noun -> that type, full confidence.
    if len(named) == 1:
        kind = named[0]
        if kind in available:
            return EntityResolution(
                entity_type=kind, confidence=1.0, was_referential=True,
                reason=f"Message explicitly names a {kind}.",
            )
        # Named a type we have nothing for. Say so rather than falling
        # back to a different type's entity, which is the original bug.
        return EntityResolution(
            entity_type=None, confidence=0.0, was_referential=True,
            reason=f"Message names a {kind}, but no {kind} is currently available.",
        )

    # 2. Several types named -> genuinely ambiguous, do not pick one,
    # unless all named types in available resolve to the exact same underlying candidate
    # (e.g. "pdf file", "document file", "specs.pdf file" where DOCUMENT and FILE both refer to cached_doc).
    if len(named) > 1:
        matching_candidates = [available.get(k) for k in named if k in available]
        if matching_candidates and all(c is matching_candidates[0] for c in matching_candidates):
            chosen_kind = DOCUMENT if DOCUMENT in named else named[0]
            return EntityResolution(
                entity_type=chosen_kind, confidence=1.0, was_referential=True,
                reason=f"Message references {', '.join(named)} pointing to the same candidate.",
            )
        return EntityResolution(
            entity_type=None, confidence=0.0, was_referential=True,
            reason="Message names more than one entity type.",
            ambiguous_types=named,
        )

    # 3. Bare pronoun -> most recently established candidate.
    if _BARE_REFERENCE_RE.search(message or ""):
        if not available:
            return EntityResolution(
                entity_type=None, confidence=0.0, was_referential=True,
                reason="Bare reference with no candidate entity available.",
            )
        ranked = sorted(
            available.items(),
            key=lambda item: (item[1] or {}).get("stored_at", 0) or 0,
            reverse=True,
        )
        kind = ranked[0][0]
        # Two candidates recorded at effectively the same moment cannot
        # be separated by recency; that is ambiguity, not a tie to break.
        if len(ranked) > 1:
            newest = (ranked[0][1] or {}).get("stored_at", 0) or 0
            second = (ranked[1][1] or {}).get("stored_at", 0) or 0
            if newest and second and abs(newest - second) < 0.5:
                return EntityResolution(
                    entity_type=None, confidence=0.0, was_referential=True,
                    reason="Multiple entities recorded at the same time — ambiguous.",
                    ambiguous_types=tuple(k for k, _ in ranked[:2]),
                )
        return EntityResolution(
            entity_type=kind, confidence=0.6, was_referential=True,
            reason=f"Bare reference resolved to the most recent entity ({kind}).",
        )

    # 4. Not a reference at all.
    return EntityResolution(
        entity_type=None, confidence=0.0, was_referential=False,
        reason="No entity reference detected.",
    )
