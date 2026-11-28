"""
JARVIS controlled file modification (Phase 3, Section 14).

Closes the one gap Section 14 explicitly warned about: JARVIS
proposing a fix but never having any way to actually apply it. This
module is the "APPLY FIX" + "VERIFY RESULT" half of that workflow —
the "PROPOSE FIX" / "SHOW SUMMARY" half already happens in prose
before this is ever called, and "REQUEST USER CONFIRMATION" is
enforced by tool_registry.py registering apply_fix as CONFIRM (never
SAFE) — this module has no opinion on permissions, it only executes
once told to.

Safety properties:
  - Never called directly from a chat turn. Only reachable via
    tool_registry.py's apply_fix ToolSpec, which is CONFIRM-tier — the
    existing permission_manager confirmation flow (Allow/Deny in the
    UI) is what actually gates this, exactly like Section 14 asks.
  - A timestamped backup of the original file is always written
    alongside it before the new content is applied, so a bad fix is
    trivially reversible without relying on git.
  - "Verify result" is real, not decorative: for Python files it
    re-runs the same pyflakes pass code_analysis.py uses, so the
    caller can see immediately whether the fix introduced a NEW
    syntax/undefined-name problem, not just that the write succeeded.
  - Bounded like everything else in Phase 3: same _MAX_FILE_BYTES
    ceiling code_analysis.py uses, so this can't be used to silently
    dump an enormous amount of content into a file at once.
"""

import hashlib
import json
import logging
import os
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, Tuple

from app.security.path_security import validate_safe_path

logger = logging.getLogger("jarvis-file-ops")

_MAX_FILE_BYTES = 500_000  # matches code_analysis.py's ceiling — same reasoning


def compute_file_sha256(path: str) -> str:
    """Computes SHA-256 hash of a file for backup and integrity verification."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def prune_backups(project_root: str, project_name: str, max_backups: int = 50) -> int:
    """
    Prunes oldest backups when total exceeds max_backups to prevent
    unbounded disk growth.
    """
    backups_dir = os.path.join(project_root, ".jarvis", "backups", project_name)
    if not os.path.isdir(backups_dir):
        return 0
    try:
        entries = []
        for d in os.scandir(backups_dir):
            if d.is_dir():
                entries.append((d.stat().st_mtime, d.path))
        if len(entries) <= max_backups:
            return 0
        entries.sort(key=lambda x: x[0])  # oldest first
        to_prune = entries[: len(entries) - max_backups]
        pruned = 0
        for _, path in to_prune:
            shutil.rmtree(path, ignore_errors=True)
            pruned += 1
        logger.debug(f"[file_ops] Pruned {pruned} old backup(s) in '{project_name}'")
        return pruned
    except Exception as e:
        logger.warning(f"[file_ops] Error pruning backups: {e}")
        return 0


def find_project_root(file_path: str) -> tuple[str, str]:
    """
    Locates the project root directory and project name for a given file path.
    Walks up the directory tree until it finds a marker such as .git, .jarvis,
    pyproject.toml, package.json, or requirements.txt.
    Defaults to current working directory or the file's parent directory.
    """
    abs_dir = os.path.dirname(os.path.abspath(file_path))
    curr = abs_dir
    markers = (".git", ".jarvis", "pyproject.toml", "package.json", "requirements.txt")
    while True:
        if any(os.path.exists(os.path.join(curr, m)) for m in markers):
            return curr, os.path.basename(curr) or "default"
        parent = os.path.dirname(curr)
        if parent == curr:  # reached filesystem root
            break
        curr = parent
    cwd = os.path.abspath(os.getcwd())
    if abs_dir.startswith(cwd):
        return cwd, os.path.basename(cwd) or "default"
    return abs_dir, os.path.basename(abs_dir) or "default"


def get_backup_dir(file_path: str, timestamp: str) -> str:
    """
    Returns .jarvis/backups/<project>/<timestamp>/ for a file.
    Creates directory if it does not exist.
    """
    project_root, project_name = find_project_root(file_path)
    b_dir = os.path.join(project_root, ".jarvis", "backups", project_name, timestamp)
    os.makedirs(b_dir, exist_ok=True)
    return b_dir


def migrate_existing_backups(search_root: Optional[str] = None) -> list[str]:
    """
    Finds legacy beside-source backups (*.jarvis-backup-*) and moves them
    to .jarvis/backups/<project>/<timestamp>/<filename>.
    Returns list of moved destination paths.
    """
    if search_root is None:
        search_root = os.getcwd()
    moved = []
    for root, dirs, files in os.walk(search_root):
        if ".git" in dirs:
            dirs.remove(".git")
        if ".jarvis" in dirs:
            dirs.remove(".jarvis")
        if "venv" in dirs:
            dirs.remove("venv")
        for f in files:
            if ".jarvis-backup-" in f:
                src_path = os.path.join(root, f)
                parts = f.split(".jarvis-backup-")
                orig_name = parts[0]
                ts = parts[1] if len(parts) > 1 else "legacy"
                b_dir = get_backup_dir(src_path, ts)
                dst_path = os.path.join(b_dir, orig_name)
                shutil.move(src_path, dst_path)
                moved.append(dst_path)
    return moved


@dataclass
class ApplyFixResult:
    file_path: str
    backup_path: str
    bytes_written: int
    verification: Optional[dict] = None
    rolled_back: bool = False
    rollback_reason: Optional[str] = None


def _validate_apply_fix_input(file_path: str, new_content: str) -> Tuple[str, bytes]:
    """Validate input parameters, safe path traversal, and size limits."""
    if "\x00" in file_path or "\x00" in new_content:
        raise ValueError("Null bytes are not permitted in file path or content.")

    abs_path = validate_safe_path(file_path.strip().strip('"\''))

    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"'{file_path}' does not exist or is not a file — apply_fix only modifies existing files.")

    encoded = new_content.encode("utf-8")
    if len(encoded) > _MAX_FILE_BYTES:
        raise ValueError(
            f"New content is {len(encoded):,} bytes, over the {_MAX_FILE_BYTES:,}-byte limit "
            f"for a single apply_fix call."
        )
    return abs_path, encoded


def _create_file_backup(abs_path: str, action_id: str = "") -> str:
    """Create timestamped backup before modifying file, record metadata and prune old backups."""
    timestamp = datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y%m%d%H%M%S")
    backup_dir = get_backup_dir(abs_path, timestamp)
    backup_file_name = os.path.basename(abs_path)
    backup_path = os.path.join(backup_dir, backup_file_name)
    shutil.copy2(abs_path, backup_path)

    # Store backup metadata
    meta = {
        "action_id": action_id,
        "file_path": abs_path,
        "sha256_before": compute_file_sha256(abs_path),
        "bytes_before": os.path.getsize(abs_path),
        "timestamp": timestamp,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    meta_path = os.path.join(backup_dir, "backup_meta.json")
    try:
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)
    except Exception as e:
        logger.warning(f"[file_ops] Failed to write backup metadata: {e}")

    # Enforce retention limits
    project_root, project_name = find_project_root(abs_path)
    prune_backups(project_root, project_name, max_backups=50)

    logger.info(f"[file_ops] Backed up '{abs_path}' -> '{backup_path}' (action_id: {action_id or 'none'})")
    return backup_path


def _verify_and_maybe_rollback(abs_path: str, backup_path: str, auto_rollback: bool) -> Tuple[Optional[dict], bool, Optional[str]]:
    """Run verification and restore from backup if syntax or parsing error detected."""
    verification = _verify(abs_path)
    rolled_back = False
    rollback_reason = None
    if auto_rollback and verification and verification.get("ran"):
        syntax_errors = [
            i.get("message", "")
            for i in verification.get("issues", [])
            if i.get("severity") == "error" or "syntax" in i.get("message", "").lower()
        ]
        if syntax_errors:
            logger.warning(
                f"[file_ops] Verification failed with syntax error(s): {syntax_errors}. "
                f"Rolling back '{abs_path}' to '{backup_path}'"
            )
            shutil.copy2(backup_path, abs_path)
            rolled_back = True
            rollback_reason = (
                f"Automatic rollback triggered: post-modification syntax verification failed "
                f"({'; '.join(syntax_errors[:2])}). File restored to backup."
            )
    return verification, rolled_back, rollback_reason


def apply_fix(
    file_path: str,
    new_content: str,
    description: str = "",
    auto_rollback: bool = True,
    action_id: str = "",
) -> ApplyFixResult:
    """
    Overwrite file_path with new_content, after backing up the
    original. Raises rather than silently no-op'ing on any precondition
    failure.
    """
    abs_path, encoded = _validate_apply_fix_input(file_path, new_content)
    backup_path = _create_file_backup(abs_path, action_id=action_id)

    try:
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(new_content)
    except OSError as e:
        logger.error(f"[file_ops] Write failed for '{abs_path}', restoring from backup: {e}")
        shutil.copy2(backup_path, abs_path)
        raise

    verification, rolled_back, rollback_reason = _verify_and_maybe_rollback(
        abs_path, backup_path, auto_rollback
    )

    logger.info(f"[file_ops] Applied fix to '{abs_path}' ({description or 'no description given'})")

    return ApplyFixResult(
        file_path=abs_path,
        backup_path=backup_path,
        bytes_written=len(encoded),
        verification=verification,
        rolled_back=rolled_back,
        rollback_reason=rollback_reason,
    )


def rollback_fix(file_path: str, backup_path: Optional[str] = None, force: bool = False) -> dict:
    """
    Restores file_path from a backup.
    If backup_path is not specified, finds the most recent backup for file_path.
    Verifies integrity and avoids redundant overwrites unless force=True.
    """
    abs_path = validate_safe_path(file_path.strip().strip('"\''))
    if backup_path:
        validate_safe_path(backup_path.strip().strip('"\''))
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"Target file '{file_path}' does not exist.")

    chosen_backup = backup_path
    if not chosen_backup:
        candidates = []
        base_name = os.path.basename(abs_path)
        project_root, project_name = find_project_root(abs_path)
        jarvis_backups_root = os.path.join(project_root, ".jarvis", "backups", project_name)
        if os.path.isdir(jarvis_backups_root):
            try:
                for entry in os.scandir(jarvis_backups_root):
                    if entry.is_dir():
                        cand = os.path.join(entry.path, base_name)
                        if os.path.isfile(cand):
                            candidates.append((entry.stat().st_mtime, cand))
            except OSError as e:
                logger.warning(f"[file_ops] Could not inspect .jarvis backup directory: {e}")

        # Also check legacy beside-source backups for backward compatibility
        parent_dir = os.path.dirname(abs_path)
        prefix = f"{base_name}.jarvis-backup-"
        try:
            for entry in os.scandir(parent_dir):
                if entry.is_file() and entry.name.startswith(prefix):
                    candidates.append((entry.stat().st_mtime, entry.path))
        except OSError:
            pass

        if not candidates:
            raise FileNotFoundError(f"No backup files found for '{file_path}'.")

        # Sort by mtime descending (most recent first)
        candidates.sort(key=lambda x: x[0], reverse=True)
        chosen_backup = candidates[0][1]

    if not os.path.isfile(chosen_backup):
        raise FileNotFoundError(f"Backup file '{chosen_backup}' does not exist.")

    # Check metadata if available to verify if restore is needed or conflicts exist
    meta_file = os.path.join(os.path.dirname(chosen_backup), "backup_meta.json")
    if os.path.isfile(meta_file) and not force:
        try:
            with open(meta_file, "r", encoding="utf-8") as f:
                meta = json.load(f)
            cur_hash = compute_file_sha256(abs_path)
            backup_orig_hash = meta.get("sha256_before")
            if cur_hash == backup_orig_hash:
                return {
                    "status": "ok",
                    "file_path": abs_path,
                    "restored_from": chosen_backup,
                    "message": f"'{os.path.basename(abs_path)}' is already identical to the backup state; no restore needed.",
                    "verification": _verify(abs_path),
                }
        except Exception as e:
            logger.debug(f"[file_ops] Could not inspect backup metadata: {e}")

    shutil.copy2(chosen_backup, abs_path)
    logger.info(f"[file_ops] Restored '{abs_path}' from backup '{chosen_backup}'")

    # Re-verify restored file
    verification = _verify(abs_path)

    return {
        "status": "ok",
        "file_path": abs_path,
        "restored_from": chosen_backup,
        "message": f"Successfully rolled back '{os.path.basename(abs_path)}' to backup '{os.path.basename(chosen_backup)}'.",
        "verification": verification,
    }


def _verify(file_path: str) -> dict:
    """
    Real verification, not a rubber stamp: re-analyze the file with
    the same static-analysis pass code_analysis.py uses, so the caller
    (and the user, via the chat reply) can see whether the fix
    introduced a new confirmed issue, not just that bytes were
    written. Never raises — a verification failure is itself useful
    information, not a reason to hide the fact the write succeeded.
    """
    try:
        try:
            from . import code_analysis
        except ImportError:
            import code_analysis
        result = code_analysis.analyze_file(file_path)
        return {
            "ran": True,
            "analysis_depth": result.analysis_depth,
            "issue_count": len(result.issues),
            "issues": [
                {"severity": i.severity, "confidence": i.confidence, "message": i.message, "line": i.line}
                for i in result.issues
            ],
        }
    except Exception as e:
        logger.warning(f"[file_ops] Post-fix verification failed: {e}")
        return {"ran": False, "reason": str(e)}


def build_diff_preview(file_path: str, new_content: str, context_lines: int = 3) -> str:
    """
    Unified diff between the current file content and the proposed
    new content — this is what a caller shows the user as "SHOW
    SUMMARY OF CHANGES" (Section 14) BEFORE requesting confirmation,
    i.e. before apply_fix() is ever called. Kept separate from
    apply_fix() itself so the confirmation prompt can display this
    without writing anything.
    """
    import difflib

    abs_path = validate_safe_path(file_path.strip().strip('"\''))

    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"'{file_path}' does not exist or is not a file.")

    with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
        old_lines = f.readlines()
    new_lines = new_content.splitlines(keepends=True)

    diff = difflib.unified_diff(
        old_lines, new_lines,
        fromfile=f"{file_path} (current)",
        tofile=f"{file_path} (proposed)",
        n=context_lines,
    )
    return "".join(diff)


def _validate_directory_path(dir_path: str, allowed_root: Optional[str] = None) -> str:
    """Validate directory existence, permissions, and directory traversal constraints."""
    if not dir_path or not isinstance(dir_path, str) or not dir_path.strip():
        raise ValueError("dir_path must be a non-empty string.")

    norm_target = os.path.normpath(dir_path.strip().strip('"\''))
    abs_path = os.path.abspath(os.path.expanduser(norm_target))

    if allowed_root:
        abs_allowed = os.path.abspath(os.path.expanduser(allowed_root))
        try:
            common = os.path.commonpath([abs_path, abs_allowed])
        except ValueError:
            common = ""
        if common != abs_allowed:
            raise PermissionError(
                f"Directory traversal detected: '{dir_path}' escapes allowed root '{allowed_root}'."
            )

    sensitive_markers = [
        os.path.normpath("windows/system32/config").lower(),
        os.path.normpath("windows/system32/sam").lower(),
        os.path.normpath("windows/system32/security").lower(),
    ]
    abs_lower = abs_path.lower()
    if any(m in abs_lower for m in sensitive_markers):
        raise PermissionError(f"Access to sensitive system path '{abs_path}' is denied.")

    if not os.path.exists(abs_path):
        raise FileNotFoundError(f"Directory '{dir_path}' does not exist.")

    if not os.path.isdir(abs_path):
        raise NotADirectoryError(f"'{dir_path}' is a file, not a directory.")

    return abs_path


def list_directory(
    dir_path: str,
    max_items: int = 100,
    include_hidden: bool = False,
    allowed_root: Optional[str] = None,
) -> dict:
    """
    List entries in a directory with strict path validation and traversal protection.
    Returns a structured dictionary of entries.
    """
    abs_path = _validate_directory_path(dir_path, allowed_root=allowed_root)

    entries = []
    total_count = 0
    try:
        with os.scandir(abs_path) as it:
            for entry in it:
                if not include_hidden and entry.name.startswith("."):
                    continue
                total_count += 1
                if len(entries) < max(1, min(max_items, 500)):
                    try:
                        is_d = entry.is_dir(follow_symlinks=False)
                        size = entry.stat(follow_symlinks=False).st_size if not is_d else 0
                        mtime = datetime.fromtimestamp(
                            entry.stat(follow_symlinks=False).st_mtime, timezone.utc
                        ).isoformat()
                    except (OSError, PermissionError):
                        is_d = False
                        size = 0
                        mtime = ""
                    entries.append({
                        "name": entry.name,
                        "type": "directory" if is_d else "file",
                        "size_bytes": size,
                        "modified": mtime,
                    })
    except PermissionError as e:
        raise PermissionError(f"Permission denied accessing directory '{abs_path}': {e}")

    # Sort directories first, then alphabetical
    entries.sort(key=lambda x: (0 if x["type"] == "directory" else 1, x["name"].lower()))

    return {
        "path": abs_path,
        "total_entries": total_count,
        "entries": entries,
        "truncated": total_count > len(entries),
    }
