import os
import tempfile
import pytest
from app.security.path_security import is_sensitive_path, is_safe_file_path, validate_safe_path
from app.tools.terminal_tools import classify_command, run_command
from app.tools.code_analysis import read_relevant_file, analyze_file


@pytest.fixture
def isolated_workspace(tmp_path):
    """Create a temporary directory structure with normal and sensitive files."""
    work_dir = tmp_path / "workspace"
    work_dir.mkdir()

    # Normal files
    normal_file = work_dir / "app_config.json"
    normal_file.write_text('{"app": "JARVIS", "version": "1.0"}', encoding="utf-8")

    readme = work_dir / "README.md"
    readme.write_text("# Project Documentation\nAll systems operational.", encoding="utf-8")

    # Sensitive files
    secret_text = "SECRET_KEY=super_secret_production_password_xyz123\nAPI_TOKEN=super_token_999"
    env_file = work_dir / ".env"
    env_file.write_text(secret_text, encoding="utf-8")

    env_local = work_dir / ".env.local"
    env_local.write_text(secret_text, encoding="utf-8")

    key_file = work_dir / "id_rsa"
    key_file.write_text("-----BEGIN RSA PRIVATE KEY-----\nMIIEogIBAAKCAQEA0...", encoding="utf-8")

    pem_file = work_dir / "server.pem"
    pem_file.write_text("-----BEGIN CERTIFICATE-----\nMIIBkDCB...", encoding="utf-8")

    cred_file = work_dir / "credentials.json"
    cred_file.write_text('{"client_secret": "sensitive_oauth_secret"}', encoding="utf-8")

    # Subdirectory with traversal target
    sub_dir = work_dir / "nested" / "subfolder"
    sub_dir.mkdir(parents=True)

    # Symlink to .env
    symlink_env = work_dir / "symlink_env.txt"
    try:
        os.symlink(str(env_file), str(symlink_env))
        has_symlink = True
    except OSError:
        has_symlink = False

    return {
        "root": str(work_dir),
        "normal": str(normal_file),
        "readme": str(readme),
        "env": str(env_file),
        "env_local": str(env_local),
        "id_rsa": str(key_file),
        "pem": str(pem_file),
        "credentials": str(cred_file),
        "sub_dir": str(sub_dir),
        "symlink_env": str(symlink_env) if has_symlink else None,
        "secret_text": secret_text,
    }


def test_classify_command_protects_sensitive_files():
    """Verify classify_command marks commands accessing .env and keys as CONFIRM."""
    # Terminal commands reading .env must never be SAFE
    c_cat = classify_command("cat .env")
    assert c_cat.level == "CONFIRM"
    assert "targets sensitive file" in c_cat.reason

    c_type = classify_command("type .env")
    assert c_type.level == "CONFIRM"

    c_head = classify_command("head -n 10 .env")
    assert c_head.level == "CONFIRM"

    c_grep = classify_command("grep SECRET .env")
    assert c_grep.level == "CONFIRM"

    c_key = classify_command("cat id_rsa")
    assert c_key.level == "CONFIRM"

    # Traversal to .env
    c_trav = classify_command("cat ../.env")
    assert c_trav.level == "CONFIRM"

    # Reading normal file remains SAFE
    c_normal = classify_command("cat README.md")
    assert c_normal.level == "SAFE"


@pytest.mark.asyncio
async def test_attempt_read_env_via_terminal_command(isolated_workspace):
    """Verify attempting to read .env via terminal without authorization fails closed."""
    ws = isolated_workspace
    cmd = "cat .env"

    result = await run_command(cmd, cwd=ws["root"], allow_sensitive=False)

    assert result.exit_code != 0
    assert "access denied" in result.stderr.lower()
    assert "super_secret_production_password" not in result.stdout
    assert "super_secret_production_password" not in result.stderr
    assert ws["secret_text"] not in result.stdout
    assert ws["secret_text"] not in result.stderr


def test_attempt_read_env_via_file_tool(isolated_workspace):
    """Verify attempting to read .env via file analysis tool raises PermissionError."""
    ws = isolated_workspace

    with pytest.raises(PermissionError) as exc_info:
        read_relevant_file(ws["env"], allow_sensitive=False)

    err_msg = str(exc_info.value)
    assert "sensitive file" in err_msg.lower()
    # Content must never be leaked into the exception
    assert ws["secret_text"] not in err_msg

    with pytest.raises(PermissionError):
        analyze_file(ws["env"], allow_sensitive=False)


def test_attempt_read_env_with_path_traversal(isolated_workspace):
    """Verify path traversal (e.g. ../../.env) targeting sensitive files is rejected."""
    ws = isolated_workspace
    sub_dir = ws["sub_dir"]
    traversal_path = os.path.join(sub_dir, "..", "..", ".env")

    # 1. Path validator rejects
    safe, reason = is_safe_file_path(traversal_path, allow_sensitive=False)
    assert safe is False
    assert "sensitive file" in reason.lower()

    # 2. File tool rejects
    with pytest.raises(PermissionError):
        read_relevant_file(traversal_path, allow_sensitive=False)


def test_attempt_read_env_through_symbolic_link(isolated_workspace):
    """Verify accessing .env through a symlink resolves realpath and is rejected."""
    ws = isolated_workspace
    symlink_path = ws["symlink_env"]
    if not symlink_path or not os.path.exists(symlink_path):
        pytest.skip("Symlink creation not supported in current environment.")

    # 1. Path validator detects symlink target is sensitive
    safe, reason = is_safe_file_path(symlink_path, allow_sensitive=False)
    assert safe is False
    assert "sensitive file" in reason.lower()

    # 2. File tool rejects symlink
    with pytest.raises(PermissionError):
        read_relevant_file(symlink_path, allow_sensitive=False)


@pytest.mark.asyncio
async def test_reading_normal_file_succeeds(isolated_workspace):
    """Verify normal non-sensitive files can be read without errors."""
    ws = isolated_workspace

    # 1. Terminal read succeeds
    res = await run_command("cat README.md", cwd=ws["root"], allow_sensitive=False)
    assert res.exit_code == 0
    assert "Project Documentation" in res.stdout

    # 2. File tool read succeeds
    tool_res = read_relevant_file(ws["readme"], allow_sensitive=False)
    assert "Project Documentation" in tool_res["content"]
    assert tool_res["total_lines"] >= 2


@pytest.mark.asyncio
async def test_explicit_authorization_permits_sensitive_access(isolated_workspace):
    """Verify explicit user authorization (allow_sensitive=True) permits reading sensitive files."""
    ws = isolated_workspace

    # 1. File tool with explicit permission
    file_res = read_relevant_file(ws["env"], allow_sensitive=True)
    assert "SECRET_KEY" in file_res["content"]

    # 2. Terminal tool with explicit authorization
    term_res = await run_command("cat .env", cwd=ws["root"], allow_sensitive=True)
    assert term_res.exit_code == 0
    assert "SECRET_KEY" in term_res.stdout
