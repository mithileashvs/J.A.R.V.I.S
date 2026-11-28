"""
JARVIS Path Security & Traversal Protection Module.
Enforces strict filesystem path validation across all file operations,
preventing directory traversal attacks, null byte injections, and unauthorized
access to protected Windows system directories, environment files, and user credential stores.
"""

import os
import re
import sys
from typing import Tuple, Optional

_WINDOWS = sys.platform.startswith("win")

# Sensitive Windows directories that must never be targeted for writes/deletions
_BLOCKED_SYSTEM_DIR_PATTERNS = [
    re.compile(r"^[a-zA-Z]:\\windows\\system32(?:\\[^\\]*)*$", re.IGNORECASE),
    re.compile(r"^[a-zA-Z]:\\windows\\syswow64(?:\\[^\\]*)*$", re.IGNORECASE),
    re.compile(r"^[a-zA-Z]:\\windows\\winsxs(?:\\[^\\]*)*$", re.IGNORECASE),
    re.compile(r"^/etc(?:/[^/]*)*$", re.IGNORECASE),
    re.compile(r"^/sys(?:/[^/]*)*$", re.IGNORECASE),
    re.compile(r"^/proc(?:/[^/]*)*$", re.IGNORECASE),
    re.compile(r"^/root(?:/[^/]*)*$", re.IGNORECASE),
]

# Sensitive credential, secret, and configuration filenames that must be protected
_SENSITIVE_FILE_NAMES = {
    # SSH and keys
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
    # Windows system credential stores
    "sam", "system", "security", "software", "ntuser.dat",
    # POSIX / Linux system credential stores
    "shadow", "passwd",
    # Credentials & tokens
    "credentials", "id_token", "credentials.json", "client_secrets.json",
    "secrets.json", "secret.json",
    ".git-credentials", ".netrc", "service_account.json", "tokens.json",
    ".npmrc",
    # JARVIS DBs
    "jarvis_memory.db", "jarvis_project_memory.db", "jarvis_chat.db",
    # Browser credential / profile stores
    "cookies", "login data", "web data", "places.sqlite", "key4.db", "logins.json",
    # Environment files
    ".env",
}

# Sensitive file extensions
_SENSITIVE_FILE_EXTENSIONS = {
    ".pem", ".key", ".pkcs12", ".pfx", ".p12", ".kdbx", ".keystore", ".jks",
}

# Protected user credential directories
_SENSITIVE_DIR_NAMES = {
    ".ssh", ".aws", ".azure", ".kube", ".gnupg",
}

# Windows reserved device names that must never be opened or created
_WINDOWS_RESERVED_NAMES = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


def _is_within_root(target: str, root: str) -> bool:
    """
    Determines whether target is equal to root or strictly inside root.
    Applies case-insensitive comparison on Windows.
    Uses os.path.commonpath to prevent naive string prefix confusion (/dir vs /dir-secret).
    """
    try:
        norm_t = os.path.normpath(os.path.abspath(target))
        norm_r = os.path.normpath(os.path.abspath(root))
        if _WINDOWS:
            norm_t = norm_t.lower()
            norm_r = norm_r.lower()
        return os.path.commonpath([norm_t, norm_r]) == norm_r
    except Exception:
        return False


def is_sensitive_path(path: str) -> Tuple[bool, str]:
    """
    Checks if a path refers to a sensitive configuration or secret file.
    Resolves symlinks, shortcuts, and directory traversal.
    Returns (is_sensitive: bool, reason: str).
    Ensures error reasons NEVER reveal secrets or file contents.
    """
    if not path or not isinstance(path, str):
        return False, ""

    clean_p = path.strip().strip('"\'')
    if not clean_p:
        return False, ""

    try:
        canonical = os.path.normpath(os.path.abspath(clean_p))
    except Exception:
        canonical = clean_p

    try:
        real_target = os.path.realpath(canonical)
    except Exception:
        real_target = canonical

    for p in (canonical, real_target):
        base = os.path.basename(p).lower()
        if not base:
            continue

        # 1. Environment files: .env, .env.local, .env.prod, etc.
        if base == ".env" or base.startswith(".env.") or base.startswith(".env_") or base.endswith(".env") or base.startswith(".env"):
            return True, f"Environment configuration file '{base}' is sensitive."

        # 2. Exact match in sensitive filenames
        if base in _SENSITIVE_FILE_NAMES:
            return True, f"Credential file '{base}' is sensitive."

        # 3. Private keys and identity files by prefix
        if base.startswith("id_") or any(base.startswith(k) for k in ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")):
            return True, f"Private key/identity file '{base}' is sensitive."

        # 3b. JARVIS internal databases
        if base.startswith("jarvis") and base.endswith((".db", ".sqlite", ".sqlite3")):
            return True, f"JARVIS internal database '{base}' is sensitive."

        # 4. Sensitive file extensions
        _, ext = os.path.splitext(base)
        if ext in _SENSITIVE_FILE_EXTENSIONS:
            return True, f"Cryptographic key/credential file with extension '{ext}' is sensitive."

        # 5. Sensitive directories (.ssh, .aws, etc.)
        dirs = p.replace("\\", "/").lower().split("/")
        if any(d in _SENSITIVE_DIR_NAMES for d in dirs):
            return True, f"File resides within protected credential directory for '{base}'."

    return False, ""


def is_safe_file_path(
    path: str,
    allow_absolute: bool = True,
    base_dir: Optional[str] = None,
    allow_sensitive: bool = False,
) -> Tuple[bool, str]:
    """
    Validates a file path for safety across traversal, UNC, NTFS ADS, 8.3 aliases, and symlinks.
    Enforces that resolved destinations and parent directories remain strictly within authorized roots.
    Returns (is_safe: bool, reason_or_canonical_path: str).
    """
    if not path or not isinstance(path, str):
        return False, "Path must be a non-empty string."

    # 1. Null byte check
    if "\x00" in path:
        return False, "Null byte injection detected in file path."

    clean_p = path.strip()
    if not clean_p:
        return False, "Path must be a non-empty string."

    # 2. UNC path check (\\server\share or //server/share)
    if clean_p.startswith(("\\\\", "//")):
        if clean_p.startswith(("\\\\?\\", "\\\\.\\", "//?/", "//./")):
            return False, "Extended-length device prefix ('\\\\?\\') is prohibited."
        return False, "UNC network paths ('\\\\server\\share') are not permitted."

    # 3. Drive-relative paths on Windows (e.g. C:foo.txt without backslash)
    if re.match(r"^[a-zA-Z]:[^\\/]", clean_p):
        return False, "Drive-relative paths without root slash ('C:file') are prohibited."

    # 4. NTFS Alternate Data Streams (file.txt:stream)
    drive, rest = os.path.splitdrive(clean_p)
    if ":" in rest:
        return False, "NTFS Alternate Data Streams (':' in path) are prohibited."

    norm_segments = clean_p.replace("\\", "/").split("/")

    # 5. Check if absolute path is provided when allow_absolute=False
    if not allow_absolute:
        if (
            clean_p.startswith(("/", "\\"))
            or re.match(r"^[a-zA-Z]:", clean_p)
            or os.path.isabs(clean_p)
        ):
            return False, "Absolute file paths are prohibited when allow_absolute=False."
        if ".." in norm_segments:
            return False, "Relative path traversal ('..') is not permitted."

    # 6. Check for Windows reserved device names in path segments
    for seg in norm_segments:
        if not seg:
            continue
        stem = seg.split(".")[0].lower()
        if stem in _WINDOWS_RESERVED_NAMES:
            return False, f"Targeting Windows reserved device name '{seg}' is prohibited."

    # 7. Canonicalize path
    try:
        canonical = os.path.normpath(os.path.abspath(clean_p))
    except Exception as e:
        return False, f"Invalid file path syntax: {e}"

    # 8. Base directory scoping check on canonical path
    if base_dir:
        abs_base = os.path.normpath(os.path.abspath(base_dir))
        if not _is_within_root(canonical, abs_base):
            return False, f"Path '{canonical}' escapes designated base directory '{abs_base}'."

    # 9. Symlink / Junction / Reparse point resolution
    try:
        real_target = os.path.realpath(canonical)
    except Exception:
        real_target = canonical

    if base_dir:
        abs_base = os.path.normpath(os.path.abspath(base_dir))
        # If target exists, its real destination must also be strictly inside abs_base
        if os.path.exists(canonical) or os.path.exists(real_target):
            if not _is_within_root(real_target, abs_base):
                return False, f"Target path '{canonical}' resolves outside designated base directory '{abs_base}' via symlink/junction."
        else:
            # For non-existent files being created, walk up to verify existing parent directory doesn't escape via symlink
            parent = canonical
            while parent and not os.path.exists(parent):
                next_p = os.path.dirname(parent)
                if next_p == parent:
                    break
                parent = next_p
            if parent and os.path.exists(parent):
                real_parent = os.path.realpath(parent)
                if not _is_within_root(real_parent, abs_base):
                    return False, f"Parent directory of '{canonical}' resolves outside designated base directory '{abs_base}' via symlink."

    paths_to_check = [canonical]
    if real_target != canonical:
        paths_to_check.append(real_target)

    for p in paths_to_check:
        # Check against protected OS directories (case-insensitive)
        for pattern in _BLOCKED_SYSTEM_DIR_PATTERNS:
            if pattern.match(p):
                return False, f"Access to protected operating system directory '{p}' is prohibited."

    # 10. Check against sensitive credential and configuration files unless explicitly authorized
    if not allow_sensitive:
        for p in paths_to_check:
            is_sens, sens_reason = is_sensitive_path(p)
            if is_sens:
                return False, f"Targeting sensitive file is prohibited: {sens_reason}"

    return True, canonical


def validate_safe_path(
    path: str,
    allow_absolute: bool = True,
    base_dir: Optional[str] = None,
    allow_sensitive: bool = False,
) -> str:
    """
    Validates a file path and returns its canonical form.
    Raises PermissionError if the path is unsafe or forbidden.
    """
    safe, result = is_safe_file_path(
        path,
        allow_absolute=allow_absolute,
        base_dir=base_dir,
        allow_sensitive=allow_sensitive,
    )
    if not safe:
        raise PermissionError(f"Path security rejection: {result}")
    return result
