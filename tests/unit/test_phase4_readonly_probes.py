import pytest
from app.tools.terminal_tools import classify_command


def test_readonly_probe_exact_matches_are_safe():
    """Verify that exact read-only probe commands are classified as SAFE."""
    safe_probes = [
        "where git",
        "where python",
        "where node",
        "where java",
        "where npm",
        "node -v",
        "node --version",
        "python --version",
        "py --version",
        "git --version",
        "java -version",
        "npm -v",
        # Case insensitivity checks
        "Node -v",
        "NODE --version",
        "Git --version",
        "GIT --VERSION",
        "Java -version",
        "JAVA -VERSION",
        "WHERE git",
        "npm -V",
        "Py --version",
    ]
    for cmd in safe_probes:
        res = classify_command(cmd)
        assert res.level == "SAFE", f"Expected '{cmd}' to be SAFE, got {res.level}: {res.reason}"


def test_readonly_probe_with_extra_args_not_safe():
    """Probe commands with additional arguments must NOT be classified as SAFE."""
    probes_with_extra = [
        "where git python",
        "where git extra_arg",
        "where git /r",
        "node -v index.js",
        "node --version extra",
        "python --version -c 'print(1)'",
        "python --version test.py",
        "py --version script.py",
        "git --version --help",
        "git --version status",
        "java -version MainClass",
        "npm -v install",
        "where",  # bare where without target tool
    ]
    for cmd in probes_with_extra:
        res = classify_command(cmd)
        assert res.level != "SAFE", f"Expected '{cmd}' NOT to be SAFE, but got SAFE: {res.reason}"


def test_readonly_probe_with_shell_metacharacters_rejected():
    """Probe commands containing shell chaining or redirection must be REJECTED or NOT SAFE."""
    unsafe_injections = [
        "where git && echo hacked",
        "where git || dir",
        "where git ; whoami",
        "where git & calc.exe",
        "node -v | cat",
        "node -v > output.txt",
        "node -v < input.txt",
        "python --version ; id",
        "git --version > out.txt",
        "git --version >> out.txt",
        "java -version `whoami`",
        "npm -v $(whoami)",
        "node -v $PATH",
    ]
    for cmd in unsafe_injections:
        res = classify_command(cmd)
        assert res.level in ("REJECTED", "CONFIRM"), f"Expected '{cmd}' to be REJECTED or CONFIRM, got {res.level}"
        assert res.level != "SAFE", f"Expected '{cmd}' NOT to be SAFE"


def test_readonly_probe_sensitive_files_protected():
    """where probes targeting sensitive files must NOT be SAFE."""
    sensitive_probes = [
        "where .env",
        "where .env.local",
        "where id_rsa",
        "where id_ed25519",
        "where secrets.json",
        "where credentials.json",
    ]
    for cmd in sensitive_probes:
        res = classify_command(cmd)
        assert res.level in ("CONFIRM", "REJECTED"), f"Expected '{cmd}' to require CONFIRM or REJECTED, got {res.level}"
        assert res.level != "SAFE"
