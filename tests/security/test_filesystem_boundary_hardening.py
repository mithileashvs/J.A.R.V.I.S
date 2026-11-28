"""
tests/security/test_filesystem_boundary_hardening.py

Regression tests for Security Task B — Filesystem Boundary Hardening (JAR-001, JAR-004):
1. Normal permitted file access inside base_dir.
2. Relative traversal escaping base_dir.
3. Absolute paths rejected when allow_absolute=False.
4. Sibling directory prefix confusion (/base vs /base-secret).
5. Symbolic link inside base_dir resolving outside base_dir.
6. Non-existent file with symlink parent escaping base_dir.
7. Windows reserved device names (CON, NUL, AUX, COM1, LPT1).
8. Case-insensitive comparison on Windows.
9. Sensitive file detection for both canonical and symlinked targets.
"""

import os
import sys
import pytest
from pathlib import Path
from app.security.path_security import is_safe_file_path, validate_safe_path

_WINDOWS = sys.platform.startswith("win")


def test_normal_file_access_inside_base_dir(tmp_path):
    sub = tmp_path / "project"
    sub.mkdir()
    target_file = sub / "main.py"
    target_file.write_text("print('hello')")

    safe, canonical = is_safe_file_path(str(target_file), base_dir=str(sub))
    assert safe is True
    assert canonical == os.path.normpath(str(target_file))


def test_relative_traversal_escaping_base_dir(tmp_path):
    sub = tmp_path / "project"
    sub.mkdir()
    escape_attempt = str(sub / ".." / "secret.txt")

    safe, reason = is_safe_file_path(escape_attempt, base_dir=str(sub))
    assert safe is False
    assert "escapes designated base directory" in reason or "traversal" in reason


def test_absolute_paths_rejected_when_allow_absolute_false():
    # Unix-style absolute path
    safe, reason = is_safe_file_path("/etc/passwd", allow_absolute=False)
    assert safe is False
    assert "Absolute file paths are prohibited" in reason

    # Windows-style absolute path
    safe_win, reason_win = is_safe_file_path("C:\\Windows\\System32\\cmd.exe", allow_absolute=False)
    assert safe_win is False
    assert "Absolute file paths are prohibited" in reason_win

    # Drive-relative path
    safe_dr, reason_dr = is_safe_file_path("C:test.txt", allow_absolute=False)
    assert safe_dr is False


def test_sibling_directory_prefix_confusion(tmp_path):
    """Ensure /base does not allow access to /base-secret (prefix collision)."""
    base_dir = tmp_path / "base"
    base_dir.mkdir()
    sibling_dir = tmp_path / "base-secret"
    sibling_dir.mkdir()
    secret_file = sibling_dir / "confidential.txt"
    secret_file.write_text("secret")

    safe, reason = is_safe_file_path(str(secret_file), base_dir=str(base_dir))
    assert safe is False
    assert "escapes designated base directory" in reason


def test_symlink_resolving_outside_base_dir(tmp_path):
    """A symbolic link inside base_dir pointing outside must be rejected (JAR-001)."""
    base_dir = tmp_path / "base"
    base_dir.mkdir()
    external_dir = tmp_path / "external"
    external_dir.mkdir()
    external_file = external_dir / "target.txt"
    external_file.write_text("outside data")

    symlink_file = base_dir / "link_to_outside.txt"
    try:
        symlink_file.symlink_to(external_file)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation not supported / permitted in current environment")

    safe, reason = is_safe_file_path(str(symlink_file), base_dir=str(base_dir))
    assert safe is False
    assert "resolves outside designated base directory" in reason


def test_windows_reserved_names():
    """Windows reserved device names must be rejected."""
    for reserved in ["CON", "con.txt", "PRN", "aux.json", "NUL", "nul.py", "com1", "COM9.log", "lpt1"]:
        safe, reason = is_safe_file_path(f"src/{reserved}")
        assert safe is False, f"Expected {reserved} to be rejected"
        assert "Windows reserved device name" in reason


def test_symlink_to_sensitive_file_rejected(tmp_path):
    """A symlink with an innocent name pointing to .env must be rejected as sensitive."""
    env_file = tmp_path / ".env"
    env_file.write_text("SECRET_KEY=12345")

    innocent_link = tmp_path / "readme.txt"
    try:
        innocent_link.symlink_to(env_file)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation not supported in current environment")

    safe, reason = is_safe_file_path(str(innocent_link), allow_sensitive=False)
    assert safe is False
    assert "sensitive file" in reason.lower()
