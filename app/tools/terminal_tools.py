"""

JARVIS terminal tool (Phase 3, Sections 6-8).



Security model (Section 7), implemented as actual code, not just

categories on paper:



  - Commands are NEVER run through a shell (no shell=True, no

    create_subprocess_shell). asyncio.create_subprocess_exec is used

    exclusively, which passes argv directly to the OS with no shell

    interpretation at all — "&&", "|", ";", backticks, "$()", and

    redirection operators are inert, literal argument text, not shell

    syntax, regardless of what the command string contains.

  - As a second, independent layer (defense in depth — not required

    for safety given the above, but makes intent explicit and catches

    attempts to chain commands even before they'd fail at the shell

    level), any command containing a shell metacharacter TOKEN is

    rejected outright by classify_command() before execution is even

    considered.

  - Every command is classified SAFE / CONFIRM / DANGEROUS by

    matching its first token (the actual program being run) against

    explicit allow/require-confirmation/require-explicit-confirmation

    lists from Section 7 — never a substring match on the whole

    command string, which would be trivially bypassed

    ("echo git status" is not "git status").

  - Unknown commands (not on any list) default to CONFIRM, never SAFE

    — an unrecognized command is not assumed harmless.

  - This module itself never decides to skip confirmation; it reports

    a classification. tool_registry.py's existing permission_manager

    (Phase 1) is what actually enforces the CONFIRM gate — this file

    doesn't duplicate that system, per the Phase 3 brief.

"""



import asyncio
import contextvars
import logging
import os
import re
import sys
import time
import types

from dataclasses import dataclass, field

from typing import Optional, Union, Tuple, Any

logger = logging.getLogger("jarvis-terminal")

_WINDOWS = sys.platform.startswith("win")

# Concurrency throttle: maximum simultaneous subprocess executions
_SUBPROCESS_SEMAPHORE = asyncio.Semaphore(5)


def _kill_process_tree(pid: int) -> None:
    """Terminates a process and all of its spawned child processes cleanly."""
    try:
        if _WINDOWS:
            import subprocess as _sp
            _sp.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=5.0)
        else:
            import os, signal
            os.killpg(os.getpgid(pid), signal.SIGKILL)
    except Exception:
        pass


@dataclass
class CanonicalCommand:
    """
    Canonical, structured representation of an authorized workstation operation.
    Guarantees that classification and execution receive identical arguments,
    canonical working directory, and resolved targets without re-parsing.
    """
    executable: str
    args: list[str]
    cwd: str
    resolved_targets: list[str] = field(default_factory=list)
    adapter: str = "direct"
    level: str = "CONFIRM"
    reason: str = ""
    principal_id: str = ""
    session_id: str = ""
    confirmation_id: Optional[str] = None
    raw_command: str = ""


def parse_command_tokens(command: str) -> list[str]:
    """
    Parse a command string into discrete arguments using platform-consistent tokenization.
    On Windows, uses CommandLineToArgvW via ctypes to preserve literal backslashes in file
    paths (e.g. C:\\temp\\file.txt without consuming \\t or \\r as escape sequences) and
    native Windows quoting semantics.
    On non-Windows systems, uses shlex.split(..., posix=True).
    """
    stripped = command.strip()
    if not stripped:
        return []
    if _WINDOWS:
        try:
            import ctypes
            import ctypes.wintypes
            n = ctypes.c_int()
            ctypes.windll.shell32.CommandLineToArgvW.argtypes = [ctypes.wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
            ctypes.windll.shell32.CommandLineToArgvW.restype = ctypes.POINTER(ctypes.wintypes.LPWSTR)
            ptr = ctypes.windll.shell32.CommandLineToArgvW(stripped, ctypes.byref(n))
            if ptr:
                try:
                    return [ptr[i] for i in range(n.value)]
                finally:
                    ctypes.windll.kernel32.LocalFree(ptr)
        except Exception:
            pass
        # Fallback to shlex on Windows with posix=False, stripping outer quotes if present
        import shlex
        tokens = shlex.split(stripped, posix=False)
        clean = []
        for tok in tokens:
            if (tok.startswith('"') and tok.endswith('"')) or (tok.startswith("'") and tok.endswith("'")):
                clean.append(tok[1:-1])
            else:
                clean.append(tok)
        return clean
    else:
        import shlex
        return shlex.split(stripped, posix=True)



# Programs that are cmd.exe *builtins* on Windows rather than standalone

# executables on PATH — e.g. `echo`/`dir`/`type` only exist as commands

# cmd.exe itself interprets, so create_subprocess_exec can never find them

# directly (there is no echo.exe). Routing just these through `cmd /c`

# with the already-tokenized argv (never the raw string) preserves the

# "no shell interpretation of user input" guarantee: classify_command()

# already rejected any shell metacharacter in the original command before

# execution reaches here, so there is nothing left for cmd.exe to expand.

_WINDOWS_CMD_BUILTINS = {

    "echo", "dir", "type", "cls", "ver", "vol",

    # del/erase/rmdir/rd are ALSO cmd.exe builtins with no standalone

    # .exe on stock Windows — before this fix they were correctly

    # classified DANGEROUS by classify_command() below (so still

    # safely gated) but would have failed with "file not found" at

    # execution time even after a user explicitly confirmed, silently

    # never actually doing what was approved. Routed through `cmd /c`

    # exactly like the other builtins above — same "already-tokenized

    # argv only, no shell metacharacters survive classify_command's

    # rejection" guarantee, nothing new is exposed to shell

    # interpretation.

    "del", "erase", "rmdir", "rd",

}





def _adapt_tokens_for_platform(tokens: list[str]) -> list[str]:

    """

    Translate a handful of Unix-only command names to a Windows-runnable

    equivalent when running on Windows. No-op everywhere else, and a

    no-op for anything not explicitly listed here — this only patches

    over real cross-platform gaps, it never changes behavior for

    commands that already work as typed.

    """

    if not _WINDOWS or not tokens:

        return tokens



    program = tokens[0].lower()



    # `sleep` has no standalone executable on stock Windows. Reproduce

    # "block for N seconds, still killable/timeout-able like any other

    # subprocess" using the same Python interpreter running JARVIS,

    # rather than shelling out to a Windows-only equivalent.

    if program == "sleep" and len(tokens) == 2:

        try:

            seconds = float(tokens[1])

        except ValueError:

            return tokens

        return [sys.executable, "-c", f"import time; time.sleep({seconds})"]



    if program in ("python3", "python"):

        return [sys.executable, *tokens[1:]]



    if program == "cat":
        # Hardened Windows adapter: reject arguments containing shell metacharacters
        for tok in tokens[1:]:
            if any(c in tok for c in ("&", "|", ";", ">", "<", "^", "%")):
                raise ValueError(f"Unsafe shell metacharacter in arguments: '{tok}'")
        return ["cmd", "/c", "type", *tokens[1:]]

    if program in _WINDOWS_CMD_BUILTINS:
        # Hardened Windows adapter: reject arguments containing shell metacharacters
        for tok in tokens[1:]:
            if any(c in tok for c in ("&", "|", ";", ">", "<", "^", "%")):
                raise ValueError(f"Unsafe shell metacharacter in arguments: '{tok}'")
        return ["cmd", "/c", *tokens]

    return tokens



# Any of these appearing as a standalone token means "reject outright,
# this looks like an attempt to chain/redirect/substitute commands" —
# defense in depth on top of create_subprocess_exec already making
# shell interpretation impossible (see module docstring).
_SHELL_METACHARACTERS = {"&&", "||", ";", "|", ">", ">>", "<", "`", "$(", "&"}



# First-token classification. Matched against the program name only
# (argv[0]), not the full command string.
_EXACT_READONLY_PROBES = {
    ("node", "-v"),
    ("node", "--version"),
    ("python", "--version"),
    ("python3", "--version"),
    ("py", "--version"),
    ("git", "--version"),
    ("java", "-version"),
    ("java", "--version"),
    ("npm", "-v"),
    ("npm", "--version"),
}

_SAFE_COMMANDS = {
    # Note: 'git' is no longer listed in _SAFE_COMMANDS because fine-grained,
    # argument-aware classification is strictly enforced in classify_command()
    # (JAR-011: git branch creation/deletion and git remote mutations require CONFIRM).
    "pip": {"list", "show", "--version"},
    "npm": {"list"},
    "ls": None, "dir": None, "pwd": None, "cd": None,  # None = any args are SAFE for these
    "whoami": None, "echo": None,
}



_CONFIRM_COMMANDS = {

    "pip": {"install", "uninstall"},

    "npm": {"install", "uninstall", "run", "start", "build", "test"},

    "python": None, "python3": None, "py": None,  # running a script — could do anything

    "pytest": None, "node": None,

    "git": {"add", "checkout", "merge", "pull", "fetch", "stash", "commit", "push", "reset"},

}



_DANGEROUS_COMMANDS = {

    "rm", "rmdir", "rd", "del", "erase", "format", "taskkill", "kill",

    "shutdown", "mkfs",

}

# Git subcommands that are CONFIRM by default (see _CONFIRM_COMMANDS)

# but escalate to DANGEROUS specifically when a destructive flag is

# present — "git checkout main" just switches branches (CONFIRM is

# right for that); "git checkout -- ." or "git checkout -f" discards

# uncommitted work, which is what Section 7 actually means by

# "checkout with destructive effects". Checking for the flag, not

# blanket-flagging the subcommand, is what keeps this matching the

# spec instead of over-blocking an everyday branch switch.

_GIT_DESTRUCTIVE_FLAGS = {"-f", "--force", "--hard"}

# Per Section 7's explicit DANGEROUS list: "git reset --hard, git clean"

# — not bare "git reset" or "git push". Plain "git reset" (no --hard)

# only unstages files, which is far less destructive and stays CONFIRM

# via _CONFIRM_COMMANDS below; "git push" (even without force) stays

# CONFIRM too, matching Section 7 of the original Phase 2 spec.

_DANGEROUS_GIT_SUBCOMMANDS = {"clean"}  # clean is unconditionally dangerous (deletes untracked files)



_MAX_OUTPUT_CHARS = 20_000  # cap captured stdout/stderr so a runaway command can't blow up memory/context



# How long a command's result stays "recent enough" for debug_mode.py's

# investigation to treat it as relevant to a live "why isn't this

# working" question. Past this, an old error is more likely to

# misdiagnose a since-fixed problem than help — see get_last_result().

_LAST_RESULT_MAX_AGE_SECONDS = 600.0  # 10 minutes





@dataclass
class CommandClassification:
    level: str          # "SAFE" | "CONFIRM" | "DANGEROUS" | "REJECTED"
    reason: str
    canonical: Optional[CanonicalCommand] = None





def classify_command(
    command_or_tokens: Union[str, list[str]],
    cwd: Optional[str] = None,
    principal_id: str = "",
    session_id: str = "",
) -> CommandClassification:
    """
    Classify without executing. REJECTED is stronger than DANGEROUS —
    DANGEROUS commands can still run with confirmation; REJECTED
    commands never run at all (chaining/redirection attempts).
    Produces and attaches a CanonicalCommand representation ensuring
    argument consistency across classification and execution.
    """
    if isinstance(command_or_tokens, str):
        raw_cmd = command_or_tokens
        stripped = raw_cmd.strip()
        if not stripped:
            return CommandClassification("REJECTED", "Empty command.")

        if any(c in stripped for c in ("\x00", "\n", "\r")):
            return CommandClassification("REJECTED", "Command contains invalid line breaks or null bytes.")

        # Check shell metacharacters directly on command string
        for meta in _SHELL_METACHARACTERS:
            if meta in stripped:
                return CommandClassification(
                    "REJECTED",
                    f"Command contains a shell metacharacter ('{meta}') — chaining, redirection, "
                    f"and substitution are not allowed. Run one command at a time.",
                )

        # Reject environment variable expansion attempts (%VAR%, $env:VAR)
        if re.search(r"%[a-zA-Z0-9_]+%", stripped) or "$env:" in stripped.lower():
            return CommandClassification(
                "REJECTED",
                "Command contains shell environment variable expansion ('%VAR%' or '$env:') which is prohibited.",
            )

        try:
            tokens = parse_command_tokens(stripped)
        except Exception as e:
            return CommandClassification("REJECTED", f"Could not parse command safely: {e}")
    else:
        tokens = [str(t) for t in command_or_tokens]
        raw_cmd = " ".join(tokens)
        if not tokens:
            return CommandClassification("REJECTED", "Empty command after parsing.")
        for t in tokens:
            if any(c in t for c in ("\x00", "\n", "\r")):
                return CommandClassification("REJECTED", "Command contains invalid line breaks or null bytes.")
            if t in _SHELL_METACHARACTERS:
                return CommandClassification(
                    "REJECTED",
                    f"Command contains a shell metacharacter ('{t}') — chaining, redirection, "
                    f"and substitution are not allowed. Run one command at a time.",
                )

    if not tokens:
        return CommandClassification("REJECTED", "Empty command after parsing.")

    # Canonicalize working directory (JAR-031: working directory security enforcement)
    if cwd:
        try:
            from app.security.path_security import is_safe_file_path
            safe, canonical_cwd = is_safe_file_path(cwd, allow_absolute=True)
            if not safe or not canonical_cwd:
                canonical_cwd = os.path.abspath(cwd)
        except Exception:
            canonical_cwd = os.path.abspath(cwd)
    else:
        canonical_cwd = os.path.abspath(os.getcwd())

    # Check if any argument targets a sensitive file (.env, private keys, secrets)
    from app.security.path_security import is_sensitive_path
    resolved_targets = []
    for tok in tokens[1:]:
        clean_tok = tok.strip().strip('"\'')
        if "=" in clean_tok:
            clean_tok = clean_tok.split("=", 1)[1].strip('"\'')
        if clean_tok and not clean_tok.startswith(("-", "/")):
            target_path = os.path.normpath(os.path.join(canonical_cwd, clean_tok)) if not os.path.isabs(clean_tok) else os.path.normpath(clean_tok)
            resolved_targets.append(target_path)
            is_sens, sens_reason = is_sensitive_path(target_path)
            if is_sens:
                canonical = CanonicalCommand(
                    executable=tokens[0],
                    args=tokens,
                    cwd=canonical_cwd,
                    resolved_targets=resolved_targets,
                    level="CONFIRM",
                    reason=f"Command targets sensitive file '{os.path.basename(clean_tok)}'. Explicit user confirmation required.",
                    principal_id=principal_id,
                    session_id=session_id,
                    raw_command=raw_cmd,
                )
                return CommandClassification(
                    "CONFIRM",
                    f"Command targets sensitive file '{os.path.basename(clean_tok)}'. Explicit user confirmation required.",
                    canonical=canonical,
                )

    raw_prog = tokens[0].lower().replace("/", "\\")
    program = os.path.basename(raw_prog).removesuffix(".exe")
    args = tokens[1:]
    subcommand = args[0].lower() if args else None
    lower_args = [a.lower() for a in args]

    # Privilege elevation detection
    if program in ("runas", "sudo", "takeown", "icacls"):
        if program == "icacls" and any("/grant" in a for a in lower_args):
            return CommandClassification("REJECTED", "Privilege elevation and ACL modifications are prohibited.")
        elif program in ("runas", "sudo", "takeown"):
            return CommandClassification("REJECTED", f"Privilege elevation tool '{program}' is prohibited.")

    # File inspection tools (cat, type)
    if program in ("cat", "type"):
        if not args:
            canonical = CanonicalCommand(executable=program, args=tokens, cwd=canonical_cwd, level="SAFE", raw_command=raw_cmd)
            return CommandClassification("SAFE", f"'{program}' without arguments is informational.", canonical=canonical)

        for arg in args:
            clean_arg = arg.strip().strip('"\'')
            if clean_arg.startswith("-") or clean_arg.startswith("/"):
                continue

            target_file = os.path.normpath(os.path.join(canonical_cwd, clean_arg)) if not os.path.isabs(clean_arg) else os.path.normpath(clean_arg)
            is_sens, _ = is_sensitive_path(target_file)
            if is_sens:
                return CommandClassification(
                    "CONFIRM",
                    f"'{program}' targets sensitive file '{os.path.basename(clean_arg)}'. Explicit user confirmation required."
                )

            try:
                if os.path.commonpath([canonical_cwd, target_file]) != canonical_cwd:
                    return CommandClassification(
                        "CONFIRM",
                        f"'{program}' targets file outside active project directory. Explicit user confirmation required."
                    )
            except ValueError:
                return CommandClassification(
                    "CONFIRM",
                    f"'{program}' targets file outside active project directory. Explicit user confirmation required."
                )

        canonical = CanonicalCommand(executable=program, args=tokens, cwd=canonical_cwd, level="SAFE", raw_command=raw_cmd)
        return CommandClassification("SAFE", f"'{program}' reading file within active project.", canonical=canonical)

    # Obfuscated or nested shell execution
    if program in ("powershell", "pwsh"):
        if any(a in ("-enc", "-encodedcommand", "/enc", "/encodedcommand") for a in lower_args):
            return CommandClassification(
                "DANGEROUS",
                "PowerShell encoded command execution ('-enc') bypasses inspection and is potentially dangerous.",
            )
        if any(a in ("-c", "-command", "/c", "/command") for a in lower_args):
            return CommandClassification("CONFIRM", "'powershell -c' executes inline shell commands.")

    if program == "cmd":
        if any(a in ("/c", "/k", "-c") for a in lower_args):
            return CommandClassification("CONFIRM", "'cmd /c' executes an inline Windows Command Prompt command.")

    if program in ("python", "python3", "py"):
        if any(a in ("-c",) for a in lower_args):
            return CommandClassification("CONFIRM", "'python -c' executes inline Python code.")

    if program in ("curl", "wget", "invoke-webrequest", "iwr"):
        return CommandClassification("CONFIRM", f"'{program}' performs network operations.")

    if program in _DANGEROUS_COMMANDS:
        return CommandClassification("DANGEROUS", f"'{program}' can destroy data or kill processes.")

    # Fine-grained argument-aware Git classification (JAR-011)
    if program == "git":
        if not subcommand:
            canonical = CanonicalCommand(executable="git", args=tokens, cwd=canonical_cwd, level="SAFE", raw_command=raw_cmd)
            return CommandClassification("SAFE", "'git' without arguments shows usage information.", canonical=canonical)

        if subcommand in ("diff", "log", "show"):
            for a in lower_args:
                if a in ("-o", "--ext-diff", "--textconv") or a.startswith("--output"):
                    return CommandClassification(
                        "REJECTED",
                        f"Git flag '{a}' on 'git {subcommand}' can write arbitrary files or execute external binaries and is prohibited."
                    )
            canonical = CanonicalCommand(executable="git", args=tokens, cwd=canonical_cwd, level="SAFE", raw_command=raw_cmd)
            return CommandClassification("SAFE", f"'git {subcommand}' is a read-only repository query.", canonical=canonical)

        if subcommand == "rev-parse":
            canonical = CanonicalCommand(executable="git", args=tokens, cwd=canonical_cwd, level="SAFE", raw_command=raw_cmd)
            return CommandClassification("SAFE", "'git rev-parse' is a read-only repository query.", canonical=canonical)

        if subcommand == "status":
            canonical = CanonicalCommand(executable="git", args=tokens, cwd=canonical_cwd, level="SAFE", raw_command=raw_cmd)
            return CommandClassification("SAFE", "'git status' is read-only/informational.", canonical=canonical)

        if subcommand == "remote":
            if any(a in ("add", "set-url", "remove", "rm", "rename", "set-head", "prune") for a in lower_args):
                return CommandClassification(
                    "CONFIRM",
                    "'git remote' modification command can alter repository remote configuration."
                )
            canonical = CanonicalCommand(executable="git", args=tokens, cwd=canonical_cwd, level="SAFE", raw_command=raw_cmd)
            return CommandClassification("SAFE", "'git remote' inspection is read-only.", canonical=canonical)

        if subcommand == "clean":
            return CommandClassification("DANGEROUS", "'git clean' permanently deletes all untracked files and directories.")

        if subcommand == "reset" and any(a in ("--hard", "-f", "--force") for a in lower_args):
            return CommandClassification("DANGEROUS", "'git reset --hard' discards all uncommitted working tree and staged changes.")

        if subcommand == "checkout" and (
            any(a in _GIT_DESTRUCTIVE_FLAGS for a in lower_args)
            or ("--" in lower_args and "." in lower_args)
        ):
            return CommandClassification(
                "DANGEROUS",
                "'git checkout' with discard flags permanently discards uncommitted working tree modifications.",
            )

        if subcommand == "push" and any(a in ("-f", "--force", "--force-with-lease") for a in lower_args):
            return CommandClassification("DANGEROUS", "'git push --force' force-overwrites remote commit history.")

        if subcommand == "branch":
            if "-D" in args or ("-d" in lower_args and ("--force" in lower_args or "-f" in lower_args)):
                return CommandClassification("DANGEROUS", "'git branch -D' force-deletes unmerged branches permanently.")
            if any(a in ("-d", "--delete") for a in lower_args):
                return CommandClassification("CONFIRM", "'git branch -d' deletes a branch.")
            if any(a in ("-m", "-M", "--move") for a in lower_args):
                return CommandClassification("CONFIRM", "'git branch -m' renames a branch.")
            if any(a in ("-c", "-C", "--copy") for a in lower_args):
                return CommandClassification("CONFIRM", "'git branch -c' copies a branch.")

            # Check if positional arguments (branch name) exist -> branch creation
            pos_args = [a for a in args[1:] if not a.startswith("-")]
            if pos_args:
                return CommandClassification("CONFIRM", f"'git branch {pos_args[0]}' creates or alters a branch.")

            ro_branch_flags = {
                "-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose",
                "--list", "--show-current", "--contains", "--merged", "--no-merged",
                "--sort", "--column", "--no-column"
            }
            unknown_flags = [a for a in lower_args[1:] if a.startswith("-") and a not in ro_branch_flags]
            if unknown_flags:
                return CommandClassification("CONFIRM", f"'git branch' with flag '{unknown_flags[0]}' requires confirmation.")

            canonical = CanonicalCommand(executable="git", args=tokens, cwd=canonical_cwd, level="SAFE", raw_command=raw_cmd)
            return CommandClassification("SAFE", "'git branch' is read-only/informational.", canonical=canonical)

        if subcommand == "config":
            if any(a in ("--get", "--get-all", "--get-regexp", "-l", "--list") for a in lower_args):
                canonical = CanonicalCommand(executable="git", args=tokens, cwd=canonical_cwd, level="SAFE", raw_command=raw_cmd)
                return CommandClassification("SAFE", "'git config' read-only query is informational.", canonical=canonical)
            return CommandClassification("CONFIRM", "'git config' modification changes repository configuration.")

        if subcommand in _CONFIRM_COMMANDS.get("git", set()) or subcommand in (
            "commit", "add", "checkout", "switch", "merge", "pull", "push", "fetch", "stash", "reset", "tag", "restore"
        ):
            return CommandClassification("CONFIRM", f"'git {subcommand}' can change repository state.")

    # Exact read-only probe commands: where <tool> and version probes (Phase 4 Task X1)
    if program == "where":
        if len(args) == 1:
            clean_tool = args[0].strip().strip('"\'')
            if not clean_tool.startswith(("-", "/")) and re.fullmatch(r"[A-Za-z0-9_\-\.]+", clean_tool):
                canonical = CanonicalCommand(executable="where", args=tokens, cwd=canonical_cwd, level="SAFE", raw_command=raw_cmd)
                return CommandClassification("SAFE", f"'where {clean_tool}' is a read-only environment probe.", canonical=canonical)
            return CommandClassification("CONFIRM", f"'where' command with flag or complex target '{clean_tool}' requires confirmation.")
        elif len(args) == 0:
            return CommandClassification("REJECTED", "'where' requires a target tool.")
        else:
            return CommandClassification("CONFIRM", "'where' with multiple arguments requires confirmation.")

    if len(args) == 1 and (program, lower_args[0]) in _EXACT_READONLY_PROBES:
        canonical = CanonicalCommand(executable=program, args=tokens, cwd=canonical_cwd, level="SAFE", raw_command=raw_cmd)
        return CommandClassification("SAFE", f"'{program} {args[0]}' is a read-only environment probe.", canonical=canonical)

    if program in _SAFE_COMMANDS:
        allowed_subs = _SAFE_COMMANDS[program]
        if allowed_subs is None or subcommand in allowed_subs:
            canonical = CanonicalCommand(executable=program, args=tokens, cwd=canonical_cwd, level="SAFE", raw_command=raw_cmd)
            return CommandClassification("SAFE", f"'{program}{' ' + subcommand if subcommand else ''}' is read-only/informational.", canonical=canonical)

    if program in _CONFIRM_COMMANDS:
        allowed_subs = _CONFIRM_COMMANDS[program]
        if allowed_subs is None or subcommand in allowed_subs:
            return CommandClassification("CONFIRM", f"'{program}{' ' + subcommand if subcommand else ''}' can change project state.")

    # Unknown command entirely -> defaults conservatively to CONFIRM
    canonical = CanonicalCommand(
        executable=program,
        args=tokens,
        cwd=canonical_cwd,
        resolved_targets=resolved_targets,
        level="CONFIRM",
        reason=f"'{program}' is not on the recognized-safe list.",
        principal_id=principal_id,
        session_id=session_id,
        raw_command=raw_cmd,
    )
    return CommandClassification("CONFIRM", f"'{program}' is not on the recognized-safe list.", canonical=canonical)





@dataclass

class CommandResult:

    command: str

    exit_code: Optional[int]

    stdout: str

    stderr: str

    execution_time: float

    timed_out: bool = False

    truncated: bool = False





# Module-level "last command result" cache. This is what lets Debug

# Mode's investigation (Section 10: "CHECK TERMINAL / ERROR OUTPUT")

# actually see terminal activity without continuously capturing the

# screen — JARVIS only ever knows about a terminal command if IT ran

# one via run_terminal_command, which is exactly the privacy boundary

# Section 15 asks for ("prefer targeted extraction", never continuous

# capture). A single global is enough for this project's actual

# architecture (one JARVIS backend process, one user, no

# multi-tenancy anywhere else in the codebase) — see

# get_last_result()/reset_last_result() for how callers read/clear it.

# Request/task-isolated context variables for command outcome tracking.
# Guarantees that concurrent requests (REST, WebSocket, Android companion)
# never overwrite, reset, or cross-read each other's execution outcomes.
_last_result_var: contextvars.ContextVar[Optional[CommandResult]] = contextvars.ContextVar("_last_result", default=None)
_last_result_at_var: contextvars.ContextVar[Optional[float]] = contextvars.ContextVar("_last_result_at", default=None)


def set_last_result(result: Optional[CommandResult], timestamp: Optional[float] = None) -> None:
    """Explicitly record a command result for the current task/request."""
    ts = timestamp if timestamp is not None else time.monotonic()
    _last_result_var.set(result)
    _last_result_at_var.set(ts if result is not None else None)


def _record_result(result: CommandResult) -> None:
    set_last_result(result, time.monotonic())


def get_last_result(max_age_seconds: float = _LAST_RESULT_MAX_AGE_SECONDS) -> Optional[CommandResult]:
    """
    Return the most recent run_command() result for the current task/request, or None if there
    isn't one or it's older than max_age_seconds.
    """
    res = _last_result_var.get()
    res_at = _last_result_at_var.get()
    if res is None or res_at is None:
        return None
    if time.monotonic() - res_at > max_age_seconds:
        return None
    return res


def reset_last_result() -> None:
    """Clear the result cache for the current task/request. Does not affect concurrent requests."""
    _last_result_var.set(None)
    _last_result_at_var.set(None)


def get_result_since(timestamp: float) -> Optional[CommandResult]:
    """Return the last command result ONLY if it completed at or after the given monotonic timestamp.
    Reads exclusively from request/task-local context to guarantee that concurrent requests
    cannot cross-contaminate or read each other's command outcomes.
    """
    res = _last_result_var.get()
    res_at = _last_result_at_var.get()
    if res is None or res_at is None:
        return None
    if res_at >= timestamp:
        return res
    return None


class _TerminalToolsModule(types.ModuleType):
    """Module wrapper providing task-isolated properties for _last_result and _last_result_at."""
    @property
    def _last_result(self) -> Optional[CommandResult]:
        return _last_result_var.get()

    @_last_result.setter
    def _last_result(self, val: Optional[CommandResult]) -> None:
        _last_result_var.set(val)

    @property
    def _last_result_at(self) -> Optional[float]:
        return _last_result_at_var.get()

    @_last_result_at.setter
    def _last_result_at(self, val: Optional[float]) -> None:
        _last_result_at_var.set(val)


sys.modules[__name__].__class__ = _TerminalToolsModule





_ALLOWED_SYSTEM_ENV_VARS = {
    # Windows system core
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
    "TEMP", "TMP", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
    "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)",
    "PROGRAMDATA", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)",
    "PUBLIC", "OS", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    "PROCESSOR_IDENTIFIER", "PROCESSOR_LEVEL", "PROCESSOR_REVISION",
    "ALLUSERSPROFILE", "COMPUTERNAME",
    # Safe tool & runtime execution
    "TERM", "LANG", "LC_ALL", "VIRTUAL_ENV", "PYTHONIOENCODING", "PYTHONUTF8",
    # POSIX core
    "SHELL", "PWD", "HOME", "USER", "LOGNAME", "HOSTNAME",
}


def get_sanitized_subprocess_env(extra_env: Optional[dict[str, str]] = None) -> dict[str, str]:
    """
    Constructs a minimal, explicitly permitted environment for child processes (allowlist approach).
    Only well-known, safe operating system and runtime variables are inherited.
    All unknown environment variables, secrets, custom tokens, and credentials
    (both familiar and unfamiliar names) are excluded by default.
    """
    clean_env = {}
    for k, v in os.environ.items():
        if k.upper() in _ALLOWED_SYSTEM_ENV_VARS:
            clean_env[k] = v

    if extra_env:
        for k, v in extra_env.items():
            upper = k.upper()
            if any(s in upper for s in ("KEY", "SECRET", "TOKEN", "PASSWORD", "AUTH")):
                continue
            clean_env[k] = v

    return clean_env


async def run_command(
    command_or_canonical: Union[str, CanonicalCommand, list[str]],
    cwd: Optional[str] = None,
    timeout: float = 30.0,
    allow_sensitive: bool = False,
) -> CommandResult:
    """
    Execute a command via create_subprocess_exec — NEVER shell=True,
    see module docstring. Callers are responsible for having already
    checked classify_command() and gone through the permission system
    for anything above SAFE. Access to sensitive files (.env, keys)
    strictly requires allow_sensitive=True (explicit confirmation).
    """
    start = time.monotonic()

    if isinstance(command_or_canonical, CanonicalCommand):
        canonical = command_or_canonical
        command_str = canonical.raw_command or " ".join(canonical.args)
        raw_tokens = list(canonical.args)
        exec_cwd = canonical.cwd or cwd or os.getcwd()
        if canonical.level == "REJECTED":
            res = CommandResult(
                command=command_str,
                exit_code=1,
                stdout="",
                stderr=f"Command rejected by security policy: {canonical.reason}",
                execution_time=0.0,
            )
            _record_result(res)
            return res
    elif isinstance(command_or_canonical, list):
        raw_tokens = [str(t) for t in command_or_canonical]
        command_str = " ".join(raw_tokens)
        classification = classify_command(raw_tokens, cwd=cwd)
        if classification.level == "REJECTED":
            res = CommandResult(
                command=command_str,
                exit_code=1,
                stdout="",
                stderr=f"Command rejected by security policy: {classification.reason}",
                execution_time=0.0,
            )
            _record_result(res)
            return res
        canonical = classification.canonical
        exec_cwd = (canonical.cwd if canonical else cwd) or os.getcwd()
    else:
        command_str = str(command_or_canonical).strip()
        classification = classify_command(command_str, cwd=cwd)
        if classification.level == "REJECTED":
            res = CommandResult(
                command=command_str,
                exit_code=1,
                stdout="",
                stderr=f"Command rejected by security policy: {classification.reason}",
                execution_time=0.0,
            )
            _record_result(res)
            return res
        canonical = classification.canonical
        raw_tokens = canonical.args if canonical else parse_command_tokens(command_str)
        exec_cwd = (canonical.cwd if canonical else cwd) or os.getcwd()

    try:
        tokens = _adapt_tokens_for_platform(raw_tokens)
    except ValueError as val_err:
        elapsed = time.monotonic() - start
        result = CommandResult(
            command=command_str,
            exit_code=1,
            stdout="",
            stderr=f"Command rejected: {val_err}",
            execution_time=elapsed,
        )
        _record_result(result)
        return result

    # Block unauthorized access to sensitive files
    if not allow_sensitive:
        from app.security.path_security import is_sensitive_path
        for tok in raw_tokens[1:]:
            clean_tok = tok.strip().strip('"\'')
            if "=" in clean_tok:
                clean_tok = clean_tok.split("=", 1)[1].strip('"\'')
            if clean_tok and not clean_tok.startswith(("-", "/")):
                target_check = os.path.normpath(os.path.join(exec_cwd, clean_tok)) if not os.path.isabs(clean_tok) else os.path.normpath(clean_tok)
                is_sens, _ = is_sensitive_path(target_check)
                if is_sens:
                    elapsed = time.monotonic() - start
                    result = CommandResult(
                        command=command_str,
                        exit_code=1,
                        stdout="",
                        stderr=f"Access denied: Command targets sensitive file '{os.path.basename(clean_tok)}'. Explicit user authorization required.",
                        execution_time=elapsed,
                    )
                    _record_result(result)
                    return result

    try:
        async with _SUBPROCESS_SEMAPHORE:
            proc = await asyncio.create_subprocess_exec(
                *tokens,
                cwd=exec_cwd,
                env=get_sanitized_subprocess_env(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            async def _read_stream_bounded(stream: Optional[asyncio.StreamReader], max_bytes: int = 1_048_576) -> tuple[bytes, bool]:
                if stream is None:
                    return b"", False
                chunks = []
                total = 0
                truncated = False
                while True:
                    chunk = await stream.read(65536)
                    if not chunk:
                        break
                    if total + len(chunk) <= max_bytes:
                        chunks.append(chunk)
                        total += len(chunk)
                    else:
                        if not truncated:
                            excess = (total + len(chunk)) - max_bytes
                            keep = max(0, len(chunk) - excess)
                            if keep > 0:
                                chunks.append(chunk[:keep])
                            truncated = True
                        # Drain remaining data without buffering to prevent child process pipe deadlocks
                        continue
                return b"".join(chunks), truncated

            try:
                stdout_task = asyncio.create_task(_read_stream_bounded(proc.stdout, 1_048_576))
                stderr_task = asyncio.create_task(_read_stream_bounded(proc.stderr, 1_048_576))
                stdout_res, stderr_res = await asyncio.wait_for(
                    asyncio.gather(stdout_task, stderr_task),
                    timeout=timeout,
                )
                stdout_bytes, stdout_stream_trunc = stdout_res
                stderr_bytes, stderr_stream_trunc = stderr_res
                await proc.wait()
                timed_out = False
            except asyncio.TimeoutError:
                _kill_process_tree(proc.pid)
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    await proc.wait()
                except Exception:
                    pass
                stdout_bytes, stderr_bytes = b"", b""
                stdout_stream_trunc, stderr_stream_trunc = False, False
                timed_out = True

    except FileNotFoundError:
        elapsed = time.monotonic() - start
        result = CommandResult(
            command=command_str, exit_code=None, stdout="",
            stderr=f"Command not found: '{tokens[0]}'",
            execution_time=elapsed,
        )
        _record_result(result)
        return result

    except Exception as e:
        elapsed = time.monotonic() - start
        result = CommandResult(
            command=command_str, exit_code=None, stdout="",
            stderr=f"Failed to launch command: {e}",
            execution_time=elapsed,
        )
        _record_result(result)
        return result

    elapsed = time.monotonic() - start
    from app.tools.action_lifecycle import redact_sensitive_data
    stdout = redact_sensitive_data(stdout_bytes.decode(errors="replace"))
    stderr = redact_sensitive_data(stderr_bytes.decode(errors="replace"))
    truncated = False

    if len(stdout) > _MAX_OUTPUT_CHARS:
        stdout = stdout[:_MAX_OUTPUT_CHARS] + "\n... [output truncated]"
        truncated = True

    if len(stderr) > _MAX_OUTPUT_CHARS:
        stderr = stderr[:_MAX_OUTPUT_CHARS] + "\n... [output truncated]"
        truncated = True

    result = CommandResult(
        command=command_str,
        exit_code=proc.returncode if not timed_out else None,
        stdout=stdout,
        stderr=stderr,
        execution_time=elapsed,
        timed_out=timed_out,
        truncated=truncated or stdout_stream_trunc or stderr_stream_trunc,
    )
    _record_result(result)
    return result





def extract_command_from_message(message: str) -> Optional[str]:

    """

    Best-effort extraction of a literal command from a natural-language

    TERMINAL-intent chat message — e.g. "run `pytest -k foo`" or

    "what does git status show". Deliberately conservative: returns

    None rather than guessing when nothing looks like an actual

    command, so the caller can ask the user to clarify instead of

    running the wrong thing (same "don't supply unstated assumptions"

    principle code_analysis.py's guess_target_file() follows).



    Checked in order of reliability:

      1. Backtick-quoted text: `pytest -k foo` — most reliable, the

         user explicitly delimited it.

      2. Text after "run"/"execute" (case-insensitive) to the end of

         the message.

      3. Nothing recognized -> None.

    """

    import re



    backtick_match = re.search(r"`([^`]+)`", message)

    if backtick_match:

        candidate = backtick_match.group(1).strip()

        return candidate or None



    trigger_match = re.search(r"\b(?:run|execute)\b\s+(.+)", message, re.IGNORECASE)
    if trigger_match:
        candidate = trigger_match.group(1).strip().rstrip("?.!")
        candidate = re.sub(r"^(?:(?:the|a)\s+)?(?:terminal\s+)?command\s+", "", candidate, flags=re.IGNORECASE).strip()
        return candidate or None

    # 3. Direct bare shell command (e.g. "cat .env", "type .env", "ls", "dir", "whoami")
    stripped = message.strip()
    first_token = stripped.split()[0].lower() if stripped.split() else ""
    if first_token in (
        "cat", "type", "ls", "dir", "pwd", "whoami", "ps", "rm", "del", "echo",
        "mkdir", "touch", "grep", "findstr", "head", "tail", "curl", "wget",
        "python", "node", "npm", "pip", "pytest", "git"
    ):
        # Exclude common English prose false positives
        tokens = stripped.lower().split()
        if first_token == "cat" and len(tokens) > 2 and tokens[1] in ("is", "are", "was", "were", "food", "can"):
            return None
        if first_token == "type" and len(tokens) > 2 and tokens[1] in ("of", "is", "are"):
            return None
        return stripped

    return None





# ── Error extraction (Section 8) ────────────────────────────────────



@dataclass

class ExtractedError:

    primary_error: Optional[str] = None

    likely_root_cause: Optional[str] = None

    secondary_errors: list[str] = field(default_factory=list)

    relevant_files: list[str] = field(default_factory=list)

    error_type: Optional[str] = None  # "python_traceback" | "npm" | "port_conflict" | "permission" | "generic" | None





_PATTERNS = {

    "module_not_found": re.compile(r"ModuleNotFoundError: No module named '([^']+)'"),

    "import_error": re.compile(r"ImportError: (.+)"),

    "python_syntax_error": re.compile(r"SyntaxError: (.+)"),

    "npm_error": re.compile(r"npm ERR! (.+)"),

    "port_in_use": re.compile(r"(?:EADDRINUSE|address already in use).*?:(\d+)", re.IGNORECASE),

    "permission_denied": re.compile(r"(?:PermissionError|EACCES|Permission denied)", re.IGNORECASE),

    "file_ref": re.compile(r'File "([^"]+)", line (\d+)'),

}





# ── Environment inspection (Section 6/17: inspect_environment) ─────

#

# Deliberately a fixed, hardcoded set of read-only commands per

# target — never user-supplied strings — so this can safely run as

# SAFE (no confirmation) even though it goes through the same

# create_subprocess_exec path as arbitrary terminal commands. Nothing

# here ever writes, installs, or modifies anything.

_ENVIRONMENT_COMMANDS = {

    "python": [

        ("version", "python --version"),

        ("packages", "pip list"),

    ],

    "node": [

        ("version", "node --version"),

        ("npm_version", "npm --version"),

        ("packages", "npm list --depth=0"),

    ],

}





async def inspect_environment(target: str, cwd: Optional[str] = None) -> dict:

    """

    Run a fixed set of read-only version/package-listing commands for

    'python' or 'node' and return the combined result. This is what

    lets a debugging investigation distinguish "package genuinely

    missing" from "wrong interpreter/environment active" (Section

    11's own worked example) without the model guessing.

    """

    target = target.lower().strip()

    if target not in _ENVIRONMENT_COMMANDS:

        return {

            "available": False,

            "reason": f"Unknown environment target '{target}'. Must be one of: {sorted(_ENVIRONMENT_COMMANDS)}.",

        }



    results = {}

    for label, command in _ENVIRONMENT_COMMANDS[target]:

        outcome = await run_command(command, cwd=cwd, timeout=15.0)

        results[label] = {

            "command": command,

            "exit_code": outcome.exit_code,

            "stdout": outcome.stdout.strip(),

            "stderr": outcome.stderr.strip(),

        }



    return {"available": True, "target": target, "results": results}





async def probe_installed_tool(tool_name: str) -> dict:

    """

    Honestly probe whether a tool or runtime is installed on the system using where/which and --version.

    Never claims a tool is installed without verifying a real executable and exit code 0.

    """

    clean_name = tool_name.strip().lower()

    probe_cmd = f"where {clean_name}" if _WINDOWS else f"which {clean_name}"

    where_res = await run_command(probe_cmd, timeout=5.0)



    if where_res.exit_code != 0 or not where_res.stdout.strip():

        return {

            "tool": clean_name,

            "installed": False,

            "path": None,

            "version": None,

            "reason": f"Tool '{clean_name}' was not found on system PATH (exit code {where_res.exit_code}).",

        }



    first_path = where_res.stdout.strip().splitlines()[0].strip()

    ver_cmd = f"{clean_name} --version"

    ver_res = await run_command(ver_cmd, timeout=5.0)

    ver_str = ver_res.stdout.strip() or ver_res.stderr.strip() if ver_res.exit_code == 0 else None



    return {

        "tool": clean_name,

        "installed": True,

        "path": first_path,

        "version": ver_str,

        "reason": None,

    }





def extract_errors(output: str) -> ExtractedError:

    """

    Pull structured signal out of raw terminal output rather than

    handing the whole blob to an LLM — Section 8 explicitly asks for

    this. Pattern-based, so it only reports what it can genuinely

    identify; anything not matched stays out of the structured result

    (still available in the raw output the caller already has).

    """

    result = ExtractedError()



    if not output.strip():

        return result



    lines = output.splitlines()



    mod_match = _PATTERNS["module_not_found"].search(output)

    if mod_match:

        result.primary_error = f"ModuleNotFoundError: No module named '{mod_match.group(1)}'"

        result.likely_root_cause = (

            f"The '{mod_match.group(1)}' package is not installed in the active Python "

            f"environment, or the wrong environment/interpreter is active."

        )

        result.error_type = "python_traceback"



    elif _PATTERNS["import_error"].search(output):

        m = _PATTERNS["import_error"].search(output)

        result.primary_error = f"ImportError: {m.group(1)}"

        result.error_type = "python_traceback"



    elif _PATTERNS["python_syntax_error"].search(output):

        m = _PATTERNS["python_syntax_error"].search(output)

        result.primary_error = f"SyntaxError: {m.group(1)}"

        result.error_type = "python_traceback"



    elif _PATTERNS["port_in_use"].search(output):

        m = _PATTERNS["port_in_use"].search(output)

        port = m.group(1) if m.lastindex else "unknown"

        result.primary_error = f"Port already in use (port {port})."

        result.likely_root_cause = "Another process is already listening on this port."

        result.error_type = "port_conflict"



    elif _PATTERNS["permission_denied"].search(output):

        result.primary_error = "Permission denied."

        result.error_type = "permission"



    elif _PATTERNS["npm_error"].search(output):

        m = _PATTERNS["npm_error"].search(output)

        result.primary_error = f"npm error: {m.group(1)}"

        result.error_type = "npm"



    else:

        # No recognized pattern — report the last non-empty line as a

        # weak signal rather than nothing, but do NOT claim a type or

        # root cause we don't actually have evidence for.

        non_empty = [l for l in lines if l.strip()]

        if non_empty:

            result.primary_error = non_empty[-1].strip()

            result.error_type = "generic"



    # File references (Python tracebacks) — collected regardless of

    # which primary pattern matched, since a traceback can span

    # several files.

    for m in _PATTERNS["file_ref"].finditer(output):

        path = m.group(1)

        if path not in result.relevant_files:

            result.relevant_files.append(path)



    return result
