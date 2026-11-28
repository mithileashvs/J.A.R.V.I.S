"""
tests/security/test_s3_file_ops_security.py - Security tests for S3 (git flags/remotes) and FILE_OPS (denylist & redaction).
"""

import pytest
import os
from app.tools.terminal_tools import classify_command, run_command
from app.tools.file_ops import build_diff_preview
from app.security.path_security import is_sensitive_path


class TestS3GitSecurity:
    def test_git_diff_output_flags_rejected(self):
        """Reject --output, -o, --ext-diff, --textconv on git diff/log/show."""
        assert classify_command("git diff --output=test.txt").level == "REJECTED"
        assert classify_command("git diff -o test.txt").level == "REJECTED"
        assert classify_command("git diff --output test.txt").level == "REJECTED"
        assert classify_command("git diff --ext-diff").level == "REJECTED"
        assert classify_command("git log --textconv").level == "REJECTED"
        assert classify_command("git show --output=exploit.bin").level == "REJECTED"

    def test_git_diff_safe_flags_allowed(self):
        """Normal git diff, log, and show without dangerous flags remain SAFE."""
        assert classify_command("git diff").level == "SAFE"
        assert classify_command("git diff HEAD~1").level == "SAFE"
        assert classify_command("git log -n 5").level == "SAFE"
        assert classify_command("git show HEAD").level == "SAFE"

    def test_git_remote_commands(self):
        """git remote listing is SAFE; add/set-url/remove require CONFIRM."""
        assert classify_command("git remote").level == "SAFE"
        assert classify_command("git remote -v").level == "SAFE"
        assert classify_command("git remote add origin https://github.com/test/repo.git").level == "CONFIRM"
        assert classify_command("git remote set-url origin https://github.com/test/repo.git").level == "CONFIRM"
        assert classify_command("git remote remove origin").level == "CONFIRM"


class TestTerminalFileReaders:
    def test_cat_inside_project_is_safe(self):
        """cat/type inside active project and not on denylist stays SAFE."""
        assert classify_command("cat app/main.py").level == "SAFE"
        assert classify_command("type app/main.py").level == "SAFE"

    def test_cat_outside_project_requires_confirm(self):
        """cat/type targeting paths outside active project requires CONFIRM."""
        assert classify_command("cat C:\\Windows\\System32\\drivers\\etc\\hosts").level == "CONFIRM"
        assert classify_command("type C:\\Windows\\System32\\drivers\\etc\\hosts").level == "CONFIRM"

    def test_cat_sensitive_denylist_requires_confirm(self):
        """cat/type targeting sensitive paths (.env, keys) requires CONFIRM."""
        assert classify_command("cat .env").level == "CONFIRM"
        assert classify_command("cat .env.local").level == "CONFIRM"
        assert classify_command("cat id_rsa").level == "CONFIRM"


class TestFileOpsDenylistAndRedaction:
    def test_sensitive_path_denylist_coverage(self):
        """Denylist covers .env*, *.pem, *.key, id_*, .git-credentials, .npmrc, browser profiles, JARVIS DBs."""
        assert is_sensitive_path(".env")[0] is True
        assert is_sensitive_path(".env.local")[0] is True
        assert is_sensitive_path(".env.staging")[0] is True
        assert is_sensitive_path("cert.pem")[0] is True
        assert is_sensitive_path("priv.key")[0] is True
        assert is_sensitive_path("id_rsa")[0] is True
        assert is_sensitive_path("id_ed25519")[0] is True
        assert is_sensitive_path(".git-credentials")[0] is True
        assert is_sensitive_path(".npmrc")[0] is True
        assert is_sensitive_path("jarvis_memory.db")[0] is True
        assert is_sensitive_path("jarvis_chat.db")[0] is True
        assert is_sensitive_path("cookies")[0] is True

    def test_build_diff_preview_blocks_sensitive_files(self, tmp_path):
        """build_diff_preview must refuse to read sensitive files."""
        fake_env = tmp_path / ".env"
        fake_env.write_text("SECRET_KEY=12345", encoding="utf-8")
        with pytest.raises(PermissionError):
            build_diff_preview(str(fake_env), "SECRET_KEY=67890")

    @pytest.mark.asyncio
    async def test_command_output_redaction(self):
        """Terminal command stdout and stderr must be redacted for sensitive tokens."""
        res = await run_command("python -c \"print('my secret is sk-abcdef1234567890')\"")
        assert "sk-abcdef1234567890" not in res.stdout
        assert "[REDACTED]" in res.stdout
