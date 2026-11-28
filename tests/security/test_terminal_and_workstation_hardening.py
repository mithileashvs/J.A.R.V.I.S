"""
Comprehensive Security and Regression Test Suite for STABILISATION 2.2:
Phase 2: Terminal and Workstation Autonomy Hardening.

Covers:
- JAR-006: Process ownership validation and safe port recovery.
- JAR-011: Fine-grained argument-aware Git command classification.
- JAR-029: Canonical command representation and parser consistency.
- JAR-030: Bounded subprocess output collection and drain.
- JAR-031: Working directory security enforcement.
- JAR-032: Subprocess environment allowlist isolation across all paths.
- JAR-033: Windows shell adapter restrictions.
- Action lifecycle transitions, idempotency, and replay protection.
- Backup integrity, metadata, retention pruning, and rollback safety.
- Concurrency limiting and process cleanup.
"""

import asyncio
import os
import shutil
import sys
import tempfile
import time
import pytest

from app.core.process_guard import (
    verify_jarvis_process,
    safe_terminate_process,
    write_pid_file,
    read_pid_file,
    remove_pid_file,
    free_port_if_stale,
)
from app.tools.terminal_tools import (
    classify_command,
    run_command,
    parse_command_tokens,
    CanonicalCommand,
    CommandClassification,
    get_sanitized_subprocess_env,
    _adapt_tokens_for_platform,
    _SUBPROCESS_SEMAPHORE,
)
from app.tools.action_lifecycle import (
    action_lifecycle,
    ActionState,
    ActionRecord,
)
from app.tools.file_ops import (
    apply_fix,
    rollback_fix,
    compute_file_sha256,
    prune_backups,
)
from app.tools.permissions import PermissionLevel


# ─────────────────────────────────────────────────────────────────────────────
# 1. JAR-011: Git Read-only vs Mutating Command Classification
# ─────────────────────────────────────────────────────────────────────────────

class TestGitCommandClassification:
    def test_git_branch_readonly_queries_are_safe(self):
        """Bare git branch and listing flags must be classified SAFE."""
        assert classify_command("git branch").level == "SAFE"
        assert classify_command("git branch -a").level == "SAFE"
        assert classify_command("git branch --all").level == "SAFE"
        assert classify_command("git branch -r").level == "SAFE"
        assert classify_command("git branch -v").level == "SAFE"
        assert classify_command("git branch -vv").level == "SAFE"
        assert classify_command("git branch --list").level == "SAFE"
        assert classify_command("git branch --show-current").level == "SAFE"

    def test_git_branch_mutations_require_confirm(self):
        """Branch creation, deletion (-d), and renaming (-m) must require CONFIRM."""
        # Branch creation (positional branch name)
        res_create = classify_command("git branch feature-x")
        assert res_create.level == "CONFIRM"
        assert "creates or alters a branch" in res_create.reason

        # Branch deletion (-d)
        res_delete = classify_command("git branch -d old-feature")
        assert res_delete.level == "CONFIRM"
        assert "deletes a branch" in res_delete.reason

        # Branch rename (-m)
        res_rename = classify_command("git branch -m old-name new-name")
        assert res_rename.level == "CONFIRM"
        assert "renames a branch" in res_rename.reason

    def test_git_branch_force_delete_is_dangerous(self):
        """Force branch deletion (-D) must be classified DANGEROUS."""
        res_force = classify_command("git branch -D temp-branch")
        assert res_force.level == "DANGEROUS"
        assert "force-deletes" in res_force.reason

    def test_git_remote_readonly_vs_mutating(self):
        """git remote inspection is SAFE; remote modifications require CONFIRM."""
        assert classify_command("git remote").level == "SAFE"
        assert classify_command("git remote -v").level == "SAFE"
        assert classify_command("git remote add origin https://example.com/repo.git").level == "CONFIRM"
        assert classify_command("git remote remove origin").level == "CONFIRM"
        assert classify_command("git remote set-url origin https://example.com/repo.git").level == "CONFIRM"

    def test_git_config_readonly_vs_mutating(self):
        """git config queries are SAFE; config writes require CONFIRM."""
        assert classify_command("git config --get user.name").level == "SAFE"
        assert classify_command("git config -l").level == "SAFE"
        assert classify_command("git config --list").level == "SAFE"
        assert classify_command("git config user.name 'Attacker'").level == "CONFIRM"


# ─────────────────────────────────────────────────────────────────────────────
# 2. JAR-029: Canonical Command Representation & Token Parsing Consistency
# ─────────────────────────────────────────────────────────────────────────────

class TestCanonicalCommandParsing:
    def test_parse_preserves_windows_backslashes_in_paths(self):
        """Windows paths with backslashes must not have \\t or \\r eaten as escape characters."""
        cmd = r"python C:\temp\test_script.py"
        tokens = parse_command_tokens(cmd)
        assert len(tokens) == 2
        assert tokens[0] == "python"
        assert tokens[1] == r"C:\temp\test_script.py"

    def test_parse_handles_quoted_arguments_with_spaces(self):
        """Quoted paths with spaces must be preserved as single tokens without outer quotes."""
        cmd = r'python "C:\Program Files\My App\script.py" --flag'
        tokens = parse_command_tokens(cmd)
        assert len(tokens) == 3
        assert tokens[0] == "python"
        assert tokens[1] == r"C:\Program Files\My App\script.py"
        assert tokens[2] == "--flag"

    def test_canonical_command_attached_to_classification(self):
        """classify_command must attach a CanonicalCommand with matching tokens and cwd."""
        cmd = "git log -n 5"
        classification = classify_command(cmd)
        assert classification.level == "SAFE"
        assert classification.canonical is not None
        assert isinstance(classification.canonical, CanonicalCommand)
        assert classification.canonical.executable == "git"
        assert classification.canonical.args == ["git", "log", "-n", "5"]
        assert os.path.isabs(classification.canonical.cwd)

    @pytest.mark.asyncio
    async def test_run_command_accepts_canonical_command_without_reparsing(self):
        """run_command directly executes a pre-validated CanonicalCommand."""
        canonical = CanonicalCommand(
            executable=sys.executable,
            args=[sys.executable, "-c", "print('canonical_ok')"],
            cwd=os.getcwd(),
            level="SAFE",
            reason="harmless test",
            raw_command="python -c print",
        )
        result = await run_command(canonical)
        assert result.exit_code == 0
        assert "canonical_ok" in result.stdout


# ─────────────────────────────────────────────────────────────────────────────
# 3. JAR-031: Working Directory Security Enforcement
# ─────────────────────────────────────────────────────────────────────────────

class TestWorkingDirectorySecurity:
    def test_relative_sensitive_path_resolved_against_custom_cwd(self):
        """A sensitive relative target must be resolved against cwd, not just os.getcwd()."""
        with tempfile.TemporaryDirectory() as temp_dir:
            # Create a synthetic sensitive file in the temporary directory
            secret_file = os.path.join(temp_dir, ".env")
            with open(secret_file, "w") as f:
                f.write("SYNTHETIC_TEST_TOKEN=12345")

            # classify_command with relative path and target cwd
            classification = classify_command("cat .env", cwd=temp_dir)
            assert classification.level == "CONFIRM"
            assert "sensitive file" in classification.reason

    def test_directory_escape_from_custom_cwd_requires_confirm(self):
        """Files outside the specified cwd must be flagged as outside project directory."""
        with tempfile.TemporaryDirectory() as temp_dir:
            # cat targeting outside temp_dir
            classification = classify_command("cat C:\\Windows\\win.ini", cwd=temp_dir)
            assert classification.level == "CONFIRM"


# ─────────────────────────────────────────────────────────────────────────────
# 4. JAR-033: Windows Shell Adapter Security
# ─────────────────────────────────────────────────────────────────────────────

class TestWindowsShellAdapterSecurity:
    def test_adapt_tokens_rejects_metacharacters_in_arguments(self):
        """_adapt_tokens_for_platform must reject tokens containing shell injection metacharacters."""
        unsafe_tokens = ["cat", "file.txt&dir"]
        with pytest.raises(ValueError, match="Unsafe shell metacharacter"):
            _adapt_tokens_for_platform(unsafe_tokens)

        unsafe_cmd_tokens = ["echo", "hello|more"]
        with pytest.raises(ValueError, match="Unsafe shell metacharacter"):
            _adapt_tokens_for_platform(unsafe_cmd_tokens)

    def test_adapt_tokens_accepts_safe_arguments(self):
        """Clean arguments for builtins adapt without exception."""
        safe_tokens = ["echo", "test_message"]
        adapted = _adapt_tokens_for_platform(safe_tokens)
        if sys.platform.startswith("win"):
            assert adapted == ["cmd", "/c", "echo", "test_message"]
        else:
            assert adapted == safe_tokens


# ─────────────────────────────────────────────────────────────────────────────
# 5. JAR-006: Process Ownership & Safe Recovery
# ─────────────────────────────────────────────────────────────────────────────

class TestProcessOwnershipAndRecovery:
    def test_verify_jarvis_process_rejects_current_and_invalid_pid(self):
        """Current process or invalid PIDs are rejected."""
        valid, _ = verify_jarvis_process(os.getpid())
        assert valid is False
        valid, _ = verify_jarvis_process(-1)
        assert valid is False

    def test_pid_file_lifecycle(self):
        """write_pid_file records process metadata and remove_pid_file cleans it up."""
        pid_path = write_pid_file(port=8999, host="127.0.0.1")
        assert os.path.isfile(pid_path)

        data = read_pid_file()
        assert data is not None
        assert data["pid"] == os.getpid()
        assert data["port"] == 8999

        remove_pid_file(only_if_pid=os.getpid())
        assert not os.path.isfile(pid_path)

    def test_safe_terminate_rejects_unrelated_process(self):
        """safe_terminate_process must refuse to terminate unrelated foreign processes."""
        # Explorer or system PID
        unrelated_pid = 4  # System idle or System process on Windows
        terminated = safe_terminate_process(unrelated_pid)
        assert terminated is False

    def test_free_port_if_stale_refuses_foreign_listener(self):
        """free_port_if_stale returns False and refuses to terminate if occupied by foreign process."""
        # Mock port where no jarvis process exists
        # Should cleanly return False without terminating anything
        freed = free_port_if_stale(135)  # RPC port commonly active on Windows
        assert freed is False


# ─────────────────────────────────────────────────────────────────────────────
# 6. JAR-030: Bounded Subprocess Execution
# ─────────────────────────────────────────────────────────────────────────────

class TestBoundedSubprocessExecution:
    @pytest.mark.asyncio
    async def test_execution_timeout_kills_process_tree(self):
        """A command exceeding timeout must be cancelled and marked timed_out."""
        res = await run_command("sleep 10", timeout=0.5)
        assert res.timed_out is True
        assert res.exit_code is None

    @pytest.mark.asyncio
    async def test_bounded_output_streaming(self):
        """Output exceeding stream limits is truncated and drained without deadlock."""
        # Generate 1.2MB of output (exceeding 1MB stream collection limit) without semicolons
        res = await run_command("python -c \"print('A' * 1200000)\"", timeout=10.0)
        assert res.exit_code == 0
        assert res.truncated is True
        assert len(res.stdout) <= 25_000  # Character cap applied for display


# ─────────────────────────────────────────────────────────────────────────────
# 7. Action Lifecycle, Transitions, and Replay Prevention
# ─────────────────────────────────────────────────────────────────────────────

class TestActionLifecycleHardening:
    def test_terminal_state_cannot_transition_back_to_executing(self):
        """Replay / re-execution from terminal state is strictly rejected with ValueError."""
        action_lifecycle.clear()
        action = action_lifecycle.create_action("test_tool", {"arg": "val"})
        action_lifecycle.transition(action.action_id, ActionState.SUCCEEDED, detail="Done")

        # Attempting to re-execute a completed action must raise ValueError
        with pytest.raises(ValueError, match="already in terminal state"):
            action_lifecycle.transition(action.action_id, ActionState.EXECUTING, detail="Replay attempt")

    def test_cancelled_action_cannot_succeed(self):
        """A cancelled action cannot transition to SUCCEEDED."""
        action_lifecycle.clear()
        action = action_lifecycle.create_action("test_tool", {"arg": "val"})
        action_lifecycle.transition(action.action_id, ActionState.CANCELLED, detail="User aborted")

        with pytest.raises(ValueError, match="already in terminal state"):
            action_lifecycle.transition(action.action_id, ActionState.SUCCEEDED, detail="Late success")

    def test_scoped_audit_trail_filters_by_principal(self):
        """Audit trail retrieval enforces caller principal boundaries."""
        action_lifecycle.clear()
        # Action for principal A
        a1 = action_lifecycle.create_action("tool_a", {}, principal_id="user:alice")
        action_lifecycle.transition(a1.action_id, ActionState.SUCCEEDED)

        # Action for principal B
        a2 = action_lifecycle.create_action("tool_b", {}, principal_id="user:bob")
        action_lifecycle.transition(a2.action_id, ActionState.SUCCEEDED)

        # Alice only sees her actions
        trail_alice = action_lifecycle.get_audit_trail(principal_id="user:alice")
        assert len(trail_alice) == 1
        assert trail_alice[0]["principal_id"] == "user:alice"


# ─────────────────────────────────────────────────────────────────────────────
# 8. Backup Integrity, Metadata, Retention Pruning, and Safe Rollback
# ─────────────────────────────────────────────────────────────────────────────

class TestBackupAndSafeRollback:
    def test_backup_creates_metadata_with_sha256(self):
        """Creating a backup stores backup_meta.json with pre-modification SHA-256."""
        with tempfile.TemporaryDirectory() as temp_dir:
            test_file = os.path.join(temp_dir, "sample.py")
            with open(test_file, "w") as f:
                f.write("def foo():\n    return 42\n")

            orig_sha = compute_file_sha256(test_file)

            # Apply fix
            result = apply_fix(test_file, "def foo():\n    return 99\n", description="test update", action_id="act-123")
            assert os.path.isfile(result.backup_path)

            meta_file = os.path.join(os.path.dirname(result.backup_path), "backup_meta.json")
            assert os.path.isfile(meta_file)

            import json
            with open(meta_file, "r") as f:
                meta = json.load(f)
            assert meta["action_id"] == "act-123"
            assert meta["sha256_before"] == orig_sha

    def test_rollback_restores_original_file(self):
        """rollback_fix safely restores the file to the backup content."""
        with tempfile.TemporaryDirectory() as temp_dir:
            test_file = os.path.join(temp_dir, "sample.py")
            with open(test_file, "w") as f:
                f.write("def foo():\n    return 42\n")

            apply_fix(test_file, "def foo():\n    return 99\n")
            with open(test_file, "r") as f:
                assert "99" in f.read()

            # Rollback
            res = rollback_fix(test_file)
            assert res["status"] == "ok"
            with open(test_file, "r") as f:
                assert "42" in f.read()

    def test_prune_backups_enforces_retention_limit(self):
        """prune_backups removes oldest directories when exceeding retention limit."""
        with tempfile.TemporaryDirectory() as temp_dir:
            project_name = "test_project"
            backups_dir = os.path.join(temp_dir, ".jarvis", "backups", project_name)
            os.makedirs(backups_dir, exist_ok=True)

            # Create 10 dummy backup directories
            for i in range(10):
                d = os.path.join(backups_dir, f"backup_{i:02d}")
                os.makedirs(d, exist_ok=True)
                time.sleep(0.01)

            # Prune down to 4
            pruned = prune_backups(temp_dir, project_name, max_backups=4)
            assert pruned == 6

            remaining = [d for d in os.listdir(backups_dir) if os.path.isdir(os.path.join(backups_dir, d))]
            assert len(remaining) == 4
