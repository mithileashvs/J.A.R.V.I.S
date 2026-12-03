"""
JARVIS advanced context and reference resolution engine (P1 Phase 4).

Resolves contextual references across conversation turns, code blocks,
static analysis issues, document sections, and multi-document comparisons.

Core Capabilities:
1. Ordinal resolution ("the second one", "the third option", "the last suggestion").
2. Multi-turn antecedent continuity ("Explain the second one" -> "Why is that better?").
3. Code & function extraction ("the last function", "the second function", "the code above").
4. Static analysis issue resolution ("the second issue", "the previous error").
5. Document context integration ("the second section", "the conclusion", "the previous document").
6. Ambiguity detection and concise clarification questions (never hallucinating missing entities).
7. Strict preservation of non-referential messages.
"""

import ast
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# ── Reference Trigger Patterns ──────────────────────────────
_ORDINAL_WORDS = {
    "first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4,
    "sixth": 5, "seventh": 6, "eighth": 7, "ninth": 8, "tenth": 9,
    "last": -1, "previous": -1, "next": 1, "earlier": -1,
}

_REFERENCE_PATTERNS = [
    r"\b(it|its|that|those|them|these|this)\b",
    r"\bthe (first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last|previous|next|earlier) (one|option|approach|method|solution|suggestion|item|choice|example|alternative|function|issue|section|document|paper|file)\b",
    r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last|previous|next) (option|approach|method|solution|suggestion|item|choice|example|alternative|function|issue|section|document|paper|file)\b",
    r"\bthe (previous|last|earlier) (answer|response|result|file|command|code|error|suggestion|recommendation|output)\b",
    r"\bthe (same|other) (thing|approach|method|way|solution|option|strategy|pattern)\b",
    r"\banother (method|approach|way|one|example|alternative)\b",
    r"\banother example of (it|that|this)\b",
    r"\bexplain (that|it|this) again\b",
    r"\bexplain the error( you mentioned)?\b",
    r"\bwhat was your (last|previous) (suggestion|recommendation|advice)\b",
    r"\bfix (the\s+)?(previous\s+|last\s+|second\s+|first\s+)?(code|issue|error|bug|problem)\b",
    r"\b(can you\s+|could you\s+)?improve (that|it|this|the code|the function)\b",
    r"\bmake it (faster|better|simpler|cleaner)\b",
    r"\bcompare (those|these|the) (two|options|approaches|methods|solutions|papers|documents)\b",
    r"\bhow do (they|those|these) compare\b",
    r"\bwhy is (that|it|this) (better|faster|preferred|different)\b",
    r"\bhow does (that|it|this) work\b",
    r"\bthe (code|function|snippet) above\b",
    r"\bthe last function\b",
    r"\bthe second function\b",
    r"\bthe first function\b",
    r"\bthe second section\b",
    r"\bthe (first|second|third|last) section\b",
    r"\bthe (conclusion|methodology|abstract|intro|introduction|results)\b",
    r"\bthe (previous|earlier) (document|paper|file|dataset)\b",
    r"\bthe file we were working on\b",
    r"\brun (it|the previous command|the last command)\b",
    r"\b(?:my|the|this) current (?:project|repo|repository|workspace)\b",
    r"\bthe (?:other|previous) (?:project|folder|directory|repo|repository)\b",
    r"\bcontinue (?:the |that |this )?(?:previous|last|current|earlier|prior) task\b",
    r"\b(?:use|reuse) the same (?:approach|method|way|strategy|pattern)\b",
    r"\bundo (?:the )?last (?:change|edit|action|modification)\b",
]

_REFERENCE_RE = re.compile("|".join(_REFERENCE_PATTERNS), re.IGNORECASE)

# Standalone non-referential questions that must never be altered
_NON_REFERENTIAL_INDICATORS = [
    re.compile(r"^(?:hello|hi|hey|good morning|good evening|who are you|what is your name)\b", re.IGNORECASE),
]

# Patterns for lists and code blocks
_LIST_ITEM_RE = re.compile(r"^\s*(?:\d+[.)]|\(\d+\)|\d+\s*[-–]|[-*•])\s+(.+)$", re.MULTILINE)
_HEADER_OPTION_RE = re.compile(r"^(?:#{1,4}\s+|\*\*)?(?:Option|Solution|Method|Alternative|Approach)\s+(\d+)[:\s–-]+([^\n*]+)", re.MULTILINE | re.IGNORECASE)
_CODE_BLOCK_RE = re.compile(r"```(?:[a-zA-Z0-9_\-+]*\n)?([\s\S]*?)```")
_FILENAME_RE = re.compile(r"(?:[a-zA-Z0-9_\-\.\/\\]+[\\/])?[a-zA-Z0-9_\-]+\.(py|js|ts|tsx|jsx|java|c|cpp|h|hpp|cs|go|rs|sql|html|css|md|json|yaml|yml|csv)\b", re.IGNORECASE)
_ISSUE_RE = re.compile(r"(?:^|\n)(?:[-*•]|\d+[.)])\s*(?:\[(?:Confirmed|Warning|Error|Possible|Highly likely)\]\s*)?([^\n]+)", re.IGNORECASE)


@dataclass
class ResolvedReference:
    original_message: str
    resolved_message: str
    was_referential: bool
    confidence: float           # 0.0 (couldn't resolve / ambiguous) .. 1.0 (certain)
    resolved_entity: Optional[str] = None
    clarification_prompt: Optional[str] = None
    notes: List[str] = field(default_factory=list)
    user_override: bool = False


def _clean_markdown_text(text: str) -> str:
    """Strip markdown formatting and trailing punctuation without destroying snake_case identifiers."""
    if not text:
        return ""
    # Strip bold asterisks, backticks, and header hashes
    cleaned = re.sub(r"[*`#]", "", text)
    # Strip markdown italics delimiters only when not part of an identifier
    cleaned = re.sub(r"(?<!\w)_(.*?)(?!\w)_", r"\1", cleaned)
    return cleaned.strip()


# ── Content Extraction Helpers ──────────────────────────────
def _find_candidate_options(recent_messages: List[Dict[str, Any]]) -> List[str]:
    """
    Extracts structured choices/options/solutions presented by the assistant.
    Supports markdown headers, bold numbered items, and bullet lists.
    """
    for msg in reversed(recent_messages):
        if msg.get("role") != "assistant":
            continue
        content = (msg.get("content") or "").strip()
        if not content:
            continue

        # 1. Header options ("### Option 1: Redis", "Solution 2: SQLite")
        header_matches = _HEADER_OPTION_RE.findall(content)
        if len(header_matches) >= 2:
            return [_clean_markdown_text(m[1]) for m in header_matches]

        # 2. Numbered / bullet list items
        items = _LIST_ITEM_RE.findall(content)
        if len(items) >= 2:
            cleaned = []
            for it in items:
                c = _clean_markdown_text(it)
                # Strip parenthetical detail: "SQLite (serverless, zero-config...)" -> "SQLite"
                c = re.sub(r"\s*\([^)]*\)", "", c).strip()
                # If item has a separator like " - " or ":", take the title
                parts = re.split(r"\s+[-–:]\s+", c, maxsplit=1)
                cleaned.append(parts[0].strip() if parts else c)
            return cleaned

    return []


def _find_recent_code_blocks(recent_messages: List[Dict[str, Any]]) -> List[str]:
    """Finds all code blocks present in recent conversation turns."""
    blocks: List[str] = []
    for msg in reversed(recent_messages):
        content = msg.get("content") or ""
        matches = _CODE_BLOCK_RE.findall(content)
        if matches:
            for m in reversed(matches):
                snippet = m.strip()
                if snippet and snippet not in blocks:
                    blocks.append(snippet)
    return blocks


def _extract_functions_from_code(code: str) -> List[Tuple[str, str]]:
    """
    Extracts function names and signatures from a code snippet.
    Returns list of (function_name, full_signature_or_preview).
    """
    funcs: List[Tuple[str, str]] = []

    # 1. Try Python AST
    try:
        tree = ast.parse(code)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, getattr(ast, "AsyncFunctionDef", ()))):
                funcs.append((node.name, f"def {node.name}()"))
        if funcs:
            return funcs
    except Exception:
        pass

    # 2. Generic Regex for Python, JS/TS, C/C++, Java
    py_matches = re.findall(r"^\s*(?:async\s+)?def\s+([a-zA-Z_]\w*)\s*\(([^)]*)\)", code, re.MULTILINE)
    for m in py_matches:
        funcs.append((m[0], f"def {m[0]}({m[1]})"))
    if funcs:
        return funcs

    js_matches = re.findall(r"(?:function\s+([a-zA-Z_]\w*)|const\s+([a-zA-Z_]\w*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)", code)
    for m in js_matches:
        fn = m[0] or m[1]
        if fn:
            funcs.append((fn, f"function {fn}()"))
    if funcs:
        return funcs

    c_matches = re.findall(r"(?:[a-zA-Z_]\w*[\s*]+)+([a-zA-Z_]\w*)\s*\([^)]*\)\s*\{", code)
    for fn in c_matches:
        if fn not in ("if", "for", "while", "switch"):
            funcs.append((fn, f"{fn}()"))

    return funcs


def _find_recent_issues(recent_messages: List[Dict[str, Any]]) -> List[str]:
    """Extracts detected code analysis issues or diagnostics from assistant turns."""
    for msg in reversed(recent_messages):
        if msg.get("role") != "assistant":
            continue
        content = msg.get("content") or ""
        if "ISSUES FOUND" in content or "issues found" in content.lower():
            lines = content.split("ISSUES FOUND", 1)[-1].strip().splitlines()
            issues = []
            for line in lines:
                m = re.search(r"^\s*[-*•]\s*(?:\[(?:Confirmed|Warning|Error|Possible|Highly likely)\]\s*)?([^\n]+)", line)
                if m and "None detected" not in m.group(1):
                    issues.append(_clean_markdown_text(m.group(1)))
            if issues:
                return issues

        # Generic bulleted issues
        if "error" in content.lower() or "issue" in content.lower() or "warning" in content.lower():
            matches = _ISSUE_RE.findall(content)
            issues = [_clean_markdown_text(m) for m in matches if len(m) > 10 and not m.startswith("http")]
            if len(issues) >= 2:
                return issues

    return []


def _find_last_active_antecedent(recent_messages: List[Dict[str, Any]]) -> Optional[str]:
    """
    Requirement 1: Multi-turn antecedent continuity.
    Finds the active entity from the immediately preceding user or assistant turn.
    """
    if not recent_messages:
        return None

    # Check the immediate prior turn metadata or resolved entity
    for msg in reversed(recent_messages[-3:]):
        meta = msg.get("metadata") or {}
        if meta.get("resolved_entity"):
            return meta["resolved_entity"]
        if msg.get("resolved_entity"):
            return msg["resolved_entity"]

    # Check if last user message had a dereferenced antecedent appended
    for msg in reversed(recent_messages[-2:]):
        if msg.get("role") == "user":
            content = msg.get("content") or ""
            m = re.search(r"\(regarding:\s*([^)]+)\)", content)
            if m:
                return m.group(1).strip()
            m2 = re.search(r"referencing:\s*['\"]?([^'\"\n]+)['\"]?", content)
            if m2:
                return m2.group(1).strip()
            # Explicit function / method / class mentions in user messages:
            # "Explain the calculate_metrics function" -> "calculate_metrics"
            m3 = re.search(r"\b([a-zA-Z_]\w*)\s+(?:function|method|class)\b", content, re.IGNORECASE)
            if m3:
                return m3.group(1).strip()
            m4 = re.search(r"\b(?:function|method|class)\s+['\"`]?([a-zA-Z_]\w*)['\"`]?", content, re.IGNORECASE)
            if m4:
                return m4.group(1).strip()

    # Check if assistant's previous message focused on an explicit subject
    for msg in reversed(recent_messages[-2:]):
        if msg.get("role") == "assistant":
            content = (msg.get("content") or "").strip()
            # If assistant started with e.g. "SQLite is a..." or "### SQLite"
            lines = [l.strip() for l in content.splitlines() if l.strip()]
            if lines:
                first = _clean_markdown_text(lines[0])
                m_sub = re.match(r"^([A-Za-z0-9_\-\.\s]{2,30})\s+(?:is|provides|offers|implements|was|allows|computes|calculates|handles|defines|returns)\b", first, re.IGNORECASE)
                if m_sub:
                    return m_sub.group(1).strip()
                if first.startswith("### ") or first.startswith("## "):
                    return first.lstrip("# ").strip()

    return None


def _find_last_command(recent_messages: List[Dict[str, Any]]) -> Optional[str]:
    """Finds the most recent terminal command executed or mentioned."""
    for msg in reversed(recent_messages):
        content = msg.get("content") or ""
        m = re.search(r"(?:command|terminal|ran|executed):\s*`([^`]+)`", content, re.IGNORECASE)
        if m:
            return m.group(1).strip()
        m2 = re.search(r"```(?:bash|sh|cmd|powershell|shell)?\n([^\n]+)\n```", content)
        if m2:
            return m2.group(1).strip()
    return None


# ── Main Resolver Orchestrator ──────────────────────────────
def resolve(
    message: str,
    recent_messages: List[Dict[str, Any]],
    active_documents: Optional[List[Dict[str, Any]]] = None,
    *,
    session_context_state: Optional[Any] = None,
    project_context: Optional[Dict[str, Any]] = None,
    memory_context: Optional[Any] = None,
) -> ResolvedReference:
    """
    Resolves contextual references in user message against recent conversation history
    and active session documents.

    Requirements enforced:
    1. Multi-turn antecedent continuity.
    2. Strict preservation of non-referential messages.
    3. Voice and WebSocket parity.
    4. Document context integration (sections, conclusion, previous docs).
    5. Code function & issue references.
    6. Honest low confidence and concise clarification prompts on ambiguity.
    """
    if not message or not message.strip():
        return ResolvedReference(
            original_message=message,
            resolved_message=message,
            was_referential=False,
            confidence=1.0,
        )

    # 1. Non-referential pass-through (Requirement 2)
    clean_msg = message.strip()
    lower = clean_msg.lower()
    has_user_override = bool(
        re.search(r"\b(?:actually|instead(?:\s+of)?|from\s+now\s+on|override|forget\s+my\s+old|use\s+.+?\s+instead)\b", lower)
    )

    if not _REFERENCE_RE.search(clean_msg):
        return ResolvedReference(
            original_message=message,
            resolved_message=message,
            was_referential=False,
            confidence=1.0,
            user_override=has_user_override,
        )

    # Filter out standalone conversational greetings
    for pat in _NON_REFERENTIAL_INDICATORS:
        if pat.search(clean_msg) and not any(k in lower for k in ("what", "how", "why", "it", "that", "code", "file")):
            return ResolvedReference(
                original_message=message,
                resolved_message=message,
                was_referential=False,
                confidence=1.0,
            )

    notes: List[str] = []

    # ── 2. Multi-Turn Antecedent Continuity (Requirement 1 & 4.3)
    # Handles: "Why is that better?", "Make it faster", "How do I install that?"
    is_continuity_query = bool(re.search(r"\b(?:why is (?:that|it|this)|make it|how do I (?:install|use|run) (?:that|it)|tell me more about (?:that|it)|explain (?:that|it) further)\b", lower))
    if is_continuity_query:
        active_antecedent = _find_last_active_antecedent(recent_messages)
        if active_antecedent:
            resolved = re.sub(r"\b(that|it|this)\b", active_antecedent, clean_msg, count=1, flags=re.IGNORECASE)
            return ResolvedReference(
                original_message=message,
                resolved_message=f"{resolved} (referencing: '{active_antecedent}')",
                was_referential=True,
                confidence=0.95,
                resolved_entity=active_antecedent,
                notes=[f"Multi-turn continuity preserved active antecedent: {active_antecedent!r}"],
            )

    # ── 3. Code Function References (Requirement 4.4 & 5)
    # Handles: "Explain the last function", "The second function", "that function", "this function"
    func_ordinal_match = re.search(r"\b(first|second|third|fourth|fifth|last|previous|that|this|the)\s+function\b", lower)
    if func_ordinal_match:
        word = func_ordinal_match.group(1)
        if word in ("that", "this", "the"):
            active_fn = _find_last_active_antecedent(recent_messages)
            if active_fn:
                doc_name = active_documents[-1].get("filename") if active_documents else None
                target_desc = f"'{active_fn}' in {doc_name}" if doc_name else f"'{active_fn}'"
                resolved = f"{clean_msg} (referencing function {target_desc})"
                return ResolvedReference(
                    original_message=message,
                    resolved_message=resolved,
                    was_referential=True,
                    confidence=0.95,
                    resolved_entity=active_fn,
                    notes=[f"Resolved {word} function to recent active antecedent: {active_fn!r}"],
                )
        idx = _ORDINAL_WORDS.get(word, -1)
        code_blocks = _find_recent_code_blocks(recent_messages)
        if code_blocks:
            functions = _extract_functions_from_code(code_blocks[0])
            if functions:
                if idx == -1:
                    idx = len(functions) - 1
                if 0 <= idx < len(functions):
                    fn_name, fn_sig = functions[idx]
                    resolved = f"{clean_msg} (referencing function '{fn_name}': `{fn_sig}`)"
                    return ResolvedReference(
                        original_message=message,
                        resolved_message=resolved,
                        was_referential=True,
                        confidence=0.95,
                        resolved_entity=fn_name,
                        notes=[f"Resolved {word} function to '{fn_name}' from recent code block."],
                    )
        notes.append(f"Function reference '{word} function' detected but no matching function found in recent context.")

    # Code block reference ("the code above", "fix the code", "improve that code")
    if re.search(r"\b(?:the code above|improve (?:that|the) code|fix the code|test it|run the code)\b", lower):
        code_blocks = _find_recent_code_blocks(recent_messages)
        if code_blocks:
            snippet = code_blocks[0][:400]
            resolved = f"{clean_msg} (referencing code block:\n```\n{snippet}\n```)"
            return ResolvedReference(
                original_message=message,
                resolved_message=resolved,
                was_referential=True,
                confidence=0.9,
                resolved_entity=snippet,
                notes=["Resolved code reference to most recent code block."],
            )

    # ── 4. Static Analysis Issue References (Requirement 4.4 & 5)
    # Handles: "Fix the second issue", "Explain the first issue"
    issue_match = re.search(r"\b(first|second|third|fourth|fifth|last)\s+issue\b", lower)
    if issue_match:
        word = issue_match.group(1)
        idx = _ORDINAL_WORDS.get(word, -1)
        issues = _find_recent_issues(recent_messages)
        if issues:
            if idx == -1:
                idx = len(issues) - 1
            if 0 <= idx < len(issues):
                chosen_issue = issues[idx]
                resolved = f"{clean_msg} (referencing issue {idx + 1}: '{chosen_issue}')"
                return ResolvedReference(
                    original_message=message,
                    resolved_message=resolved,
                    was_referential=True,
                    confidence=0.95,
                    resolved_entity=chosen_issue,
                    notes=[f"Resolved {word} issue to: {chosen_issue!r}"],
                )
        notes.append(f"Issue reference '{word} issue' detected but insufficient issues found in recent context.")

    # ── 5. Document Section & Context References (Requirement 4.5 & 4)
    # Handles: "What does the second section say?", "Explain the conclusion", "The previous document"
    if active_documents:
        # Check for "the previous document" / "the earlier paper"
        if re.search(r"\b(?:previous|earlier)\s+(?:document|paper|file|dataset)\b", lower):
            if len(active_documents) >= 2:
                prev_doc = active_documents[-2]
                fname = prev_doc.get("filename", "previous_document")
                resolved = f"{clean_msg} (referencing previous document: '{fname}')"
                return ResolvedReference(
                    original_message=message,
                    resolved_message=resolved,
                    was_referential=True,
                    confidence=0.95,
                    resolved_entity=fname,
                    notes=[f"Resolved previous document reference to: '{fname}'"],
                )

        # Check for section ordinals ("second section", "third section")
        sec_ordinal = re.search(r"\b(first|second|third|fourth|fifth|last)\s+(?:section|methodology)\b", lower)
        if sec_ordinal:
            word = sec_ordinal.group(1)
            idx = _ORDINAL_WORDS.get(word, -1)
            latest_doc = active_documents[-1]
            chunks = latest_doc.get("chunks") or []
            # Gather unique section titles
            sections = []
            for c in chunks:
                title = getattr(c, "section_title", None) or (c.get("section_title") if isinstance(c, dict) else None)
                if title and title not in sections and title != "General":
                    sections.append(title)

            if sections:
                if idx == -1:
                    idx = len(sections) - 1
                if 0 <= idx < len(sections):
                    target_sec = sections[idx]
                    fname = latest_doc.get("filename", "document")
                    resolved = f"{clean_msg} (referencing section '{target_sec}' in '{fname}')"
                    return ResolvedReference(
                        original_message=message,
                        resolved_message=resolved,
                        was_referential=True,
                        confidence=0.95,
                        resolved_entity=target_sec,
                        notes=[f"Resolved {word} section to '{target_sec}' in '{fname}'."],
                    )

        # Check for named sections ("the conclusion", "the methodology", "the abstract")
        named_sec_match = re.search(r"\bthe\s+(conclusion|methodology|abstract|results|introduction|executive summary)\b", lower)
        if named_sec_match:
            sec_name = named_sec_match.group(1)
            latest_doc = active_documents[-1]
            fname = latest_doc.get("filename", "document")
            resolved = f"{clean_msg} (referencing section '{sec_name}' in '{fname}')"
            return ResolvedReference(
                original_message=message,
                resolved_message=resolved,
                was_referential=True,
                confidence=0.95,
                resolved_entity=sec_name,
                notes=[f"Resolved named section reference to '{sec_name}' in '{fname}'."],
            )

    # ── 6. Multi-Turn Comparison & Ambiguity (Requirement 4.6 & 2)
    # Handles: "Compare those two", "Compare the options"
    if re.search(r"\bcompare (?:those|these|the) (?:two|options|approaches|methods|solutions|papers|documents)\b", lower):
        # 1. Check if comparing active documents
        if active_documents and len(active_documents) == 2:
            doc_names = f"'{active_documents[0]['filename']}' and '{active_documents[1]['filename']}'"
            return ResolvedReference(
                original_message=message,
                resolved_message=f"Compare {doc_names}",
                was_referential=True,
                confidence=0.95,
                resolved_entity=doc_names,
                notes=[f"Resolved comparison to the two active documents: {doc_names}"],
            )
        elif active_documents and len(active_documents) > 2:
            names = ", ".join(f"'{d['filename']}'" for d in active_documents)
            return ResolvedReference(
                original_message=message,
                resolved_message=message,
                was_referential=True,
                confidence=0.0,
                clarification_prompt=f"Which two documents do you want to compare: {names}?",
                notes=["Ambiguous document comparison: more than 2 documents active."],
            )

        # 2. Check candidate options in conversation
        options = _find_candidate_options(recent_messages)
        if len(options) == 2:
            pair = f"'{options[0]}' and '{options[1]}'"
            return ResolvedReference(
                original_message=message,
                resolved_message=f"Compare {pair}",
                was_referential=True,
                confidence=0.95,
                resolved_entity=pair,
                notes=[f"Resolved comparison to candidate options: {pair}"],
            )
        elif len(options) > 2:
            prompt_opts = ", ".join(f"'{opt}'" for opt in options[:4])
            return ResolvedReference(
                original_message=message,
                resolved_message=message,
                was_referential=True,
                confidence=0.0,
                clarification_prompt=f"Which options do you want to compare: {prompt_opts}?",
                notes=[f"Ambiguous comparison: {len(options)} options present."],
            )

    # ── 7. Ordinal List Resolution (Requirement 4.2 & 4.3)
    # Handles: "Explain the second one", "What about the third option?"
    ordinal_match = re.search(r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last|previous)\b", lower)
    if ordinal_match:
        word = ordinal_match.group(1)
        idx = _ORDINAL_WORDS.get(word, 0)
        options = _find_candidate_options(recent_messages)
        if options:
            if idx == -1:
                idx = len(options) - 1
            if 0 <= idx < len(options):
                entity = options[idx]
                resolved = _REFERENCE_RE.sub(entity, clean_msg, count=1)
                return ResolvedReference(
                    original_message=message,
                    resolved_message=resolved,
                    was_referential=True,
                    confidence=0.95,
                    resolved_entity=entity,
                    notes=[f"Resolved ordinal reference '{word}' to option {idx + 1}: {entity!r}"],
                )
        notes.append(f"Ordinal reference '{word}' found but no candidate options available.")

    # ── 8. Voice & Command References (Requirement 3)
    # Handles: "Run the previous command", "Run it"
    if re.search(r"\b(?:run (?:the previous command|the last command|it))\b", lower):
        cmd = _find_last_command(recent_messages)
        if cmd:
            resolved = f"Run terminal command `{cmd}`"
            return ResolvedReference(
                original_message=message,
                resolved_message=resolved,
                was_referential=True,
                confidence=0.9,
                resolved_entity=cmd,
                notes=[f"Resolved command reference to: {cmd!r}"],
            )

    # ── 8B. Project, Task Continuity, Approach & Undo References (Phase 5 Task C)
    pctx = project_context or {}
    if re.search(r"\b(?:my|the|this)\s+current\s+(?:project|repo|repository|workspace)\b", lower):
        active_proj = pctx.get("active_project_path")
        if active_proj:
            resolved = re.sub(
                r"\b(?:my|the|this)\s+current\s+(?:project|repo|repository|workspace)\b",
                lambda _m: active_proj,
                clean_msg,
                count=1,
                flags=re.IGNORECASE,
            )
            return ResolvedReference(
                original_message=message,
                resolved_message=resolved,
                was_referential=True,
                confidence=0.95,
                resolved_entity=active_proj,
                notes=[f"Resolved current project to '{active_proj}'."],
                user_override=has_user_override,
            )
        return ResolvedReference(
            original_message=message,
            resolved_message=message,
            was_referential=True,
            confidence=0.0,
            clarification_prompt="No active project is currently set in this session. Which project directory do you mean?",
            notes=["Unresolved current project reference (never invent path)."],
            user_override=has_user_override,
        )

    if re.search(r"\bthe\s+(?:other|previous)\s+(?:project|folder|directory|repo|repository)\b", lower):
        other_proj = pctx.get("other_project_path") or pctx.get("previous_project_path")
        candidates = pctx.get("candidate_projects") or []
        if other_proj:
            resolved = re.sub(
                r"\bthe\s+(?:other|previous)\s+(?:project|folder|directory|repo|repository)\b",
                lambda _m: other_proj,
                clean_msg,
                count=1,
                flags=re.IGNORECASE,
            )
            return ResolvedReference(
                original_message=message,
                resolved_message=resolved,
                was_referential=True,
                confidence=0.9,
                resolved_entity=other_proj,
                notes=[f"Resolved other project/folder to '{other_proj}'."],
                user_override=has_user_override,
            )
        cand_prompt = f" Known candidates: {', '.join(candidates)}." if candidates else ""
        return ResolvedReference(
            original_message=message,
            resolved_message=message,
            was_referential=True,
            confidence=0.0,
            clarification_prompt=f"Which specific project or folder do you want me to target?{cand_prompt}",
            notes=["Ambiguous or missing 'other project/folder' context."],
            user_override=has_user_override,
        )

    if re.search(r"\bcontinue\s+(?:the\s+|that\s+|this\s+)?(?:previous|last|current|earlier|prior)\s+task\b", lower):
        task_desc = getattr(session_context_state, "current_task", None) or pctx.get("last_workflow_goal")
        if task_desc:
            return ResolvedReference(
                original_message=message,
                resolved_message=f"{clean_msg} (continuing task: '{task_desc}')",
                was_referential=True,
                confidence=0.9,
                resolved_entity=str(task_desc),
                notes=[f"Resolved task continuation to '{task_desc}'."],
                user_override=has_user_override,
            )
        return ResolvedReference(
            original_message=message,
            resolved_message=message,
            was_referential=True,
            confidence=0.0,
            clarification_prompt="There is no active previous task recorded in this session. Which task would you like me to continue?",
            notes=["No previous task found in session state."],
            user_override=has_user_override,
        )

    if re.search(r"\b(?:use|reuse)\s+the\s+same\s+(?:approach|method|way|strategy|pattern)\b", lower):
        approach_antecedent = pctx.get("last_approach") or _find_last_active_antecedent(recent_messages)
        if approach_antecedent:
            return ResolvedReference(
                original_message=message,
                resolved_message=f"{clean_msg} (using approach: '{approach_antecedent}')",
                was_referential=True,
                confidence=0.85,
                resolved_entity=str(approach_antecedent),
                notes=[f"Resolved same-approach reference to '{approach_antecedent}'."],
                user_override=has_user_override,
            )
        return ResolvedReference(
            original_message=message,
            resolved_message=message,
            was_referential=True,
            confidence=0.0,
            clarification_prompt="Which previous approach would you like me to reuse?",
            notes=["No prior approach found in recent messages."],
            user_override=has_user_override,
        )

    if re.search(r"\bundo\s+(?:the\s+)?last\s+(?:change|edit|action|modification)\b", lower):
        last_mod = pctx.get("last_modifying_action")
        if last_mod:
            return ResolvedReference(
                original_message=message,
                resolved_message=f"{clean_msg} (target action: '{last_mod}')",
                was_referential=True,
                confidence=0.85,
                resolved_entity=str(last_mod),
                notes=[f"Resolved undo target to '{last_mod}'."],
                user_override=has_user_override,
            )
        return ResolvedReference(
            original_message=message,
            resolved_message=message,
            was_referential=True,
            confidence=0.0,
            clarification_prompt="No tracked reversible modification was found in this session. Which file or change should be reverted?",
            notes=["No tracked modifying action to undo (refusing to guess)."],
            user_override=has_user_override,
        )

    # ── 9. File References ("open it", "read it", "the file we were working on")
    if "file" in lower or re.search(r"\b(?:open it|read it|inspect it|close that)\b", lower):
        target_fname = None
        # Check active documents first
        if active_documents:
            target_fname = active_documents[-1].get("filename")
        if not target_fname:
            # Check filenames in text
            for msg in reversed(recent_messages):
                m = _FILENAME_RE.search(msg.get("content") or "")
                if m:
                    target_fname = m.group(0)
                    break

        if target_fname:
            resolved = re.sub(r"\b(?:it|that|this|the file)\b", target_fname, clean_msg, count=1, flags=re.IGNORECASE)
            if resolved.lower() == clean_msg.lower():
                resolved = f"{clean_msg} (file: '{target_fname}')"
            return ResolvedReference(
                original_message=message,
                resolved_message=resolved,
                was_referential=True,
                confidence=0.9,
                resolved_entity=target_fname,
                notes=[f"Resolved file reference to: '{target_fname}'"],
            )

    # ── 10. Fallback Antecedent / Topic Resolution
    active_antecedent = _find_last_active_antecedent(recent_messages)
    if active_antecedent:
        resolved = f"{clean_msg} (regarding: {active_antecedent})"
        return ResolvedReference(
            original_message=message,
            resolved_message=resolved,
            was_referential=True,
            confidence=0.8,
            resolved_entity=active_antecedent,
            notes=notes + [f"Resolved reference to recent antecedent: {active_antecedent!r}"],
        )

    # ── 11. Unresolvable Reference (Requirement 2: Honest Low Confidence)
    return ResolvedReference(
        original_message=message,
        resolved_message=message,
        was_referential=True,
        confidence=0.0,
        notes=notes + ["No prior context or antecedent available to ground this reference."],
    )


# Backward-compatible alias
resolve_reference = resolve
