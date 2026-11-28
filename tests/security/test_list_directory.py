"""
Tests for list_directory tool and file_ops implementation.
Validates:
- Successful directory listing
- Directory vs file categorization and file sizes
- max_items bounding and truncation flag
- Hidden file exclusion by default and inclusion when requested
- Missing directory raises FileNotFoundError
- File path passed instead of directory raises NotADirectoryError
- Directory traversal escaping allowed_root raises PermissionError
- Access to sensitive system locations raises PermissionError
- Integration via tool_registry.run_tool
"""

import os
import pytest
from file_ops import list_directory
from tool_registry import tool_registry


def test_list_directory_valid(tmp_path):
    d = tmp_path / "test_valid"
    d.mkdir()
    sub = d / "sub"
    sub.mkdir()
    f1 = d / "a.txt"
    f1.write_text("hello", encoding="utf-8")
    f2 = d / "b.py"
    f2.write_text("print('test')", encoding="utf-8")

    res = list_directory(str(d))
    assert res["total_entries"] == 3
    assert res["truncated"] is False
    assert len(res["entries"]) == 3

    # Directories sort before files
    assert res["entries"][0]["name"] == "sub"
    assert res["entries"][0]["type"] == "directory"

    file_names = [e["name"] for e in res["entries"] if e["type"] == "file"]
    assert file_names == ["a.txt", "b.py"]
    assert res["entries"][1]["size_bytes"] == 5


def test_list_directory_max_items_truncation(tmp_path):
    d = tmp_path / "test_trunc"
    d.mkdir()
    for i in range(10):
        (d / f"file_{i:02d}.txt").write_text("x", encoding="utf-8")

    res = list_directory(str(d), max_items=4)
    assert res["total_entries"] == 10
    assert len(res["entries"]) == 4
    assert res["truncated"] is True


def test_list_directory_hidden_files(tmp_path):
    d = tmp_path / "test_hidden"
    d.mkdir()
    (d / ".hidden").write_text("secret", encoding="utf-8")
    (d / "visible.txt").write_text("public", encoding="utf-8")

    # Default: hidden excluded
    res_default = list_directory(str(d))
    assert res_default["total_entries"] == 1
    assert res_default["entries"][0]["name"] == "visible.txt"

    # include_hidden=True
    res_hidden = list_directory(str(d), include_hidden=True)
    assert res_hidden["total_entries"] == 2
    names = {e["name"] for e in res_hidden["entries"]}
    assert names == {".hidden", "visible.txt"}


def test_list_directory_non_existent():
    with pytest.raises(FileNotFoundError) as exc:
        list_directory("C:/non_existent_folder_xyz_12345")
    assert "does not exist" in str(exc.value)


def test_list_directory_file_passed_instead_of_dir(tmp_path):
    d = tmp_path / "test_file_dir"
    d.mkdir()
    f = d / "file.txt"
    f.write_text("content", encoding="utf-8")

    with pytest.raises(NotADirectoryError) as exc:
        list_directory(str(f))
    assert "is a file, not a directory" in str(exc.value)


def test_list_directory_traversal_protection(tmp_path):
    root = tmp_path / "traversal_test"
    root.mkdir()
    allowed = root / "allowed"
    allowed.mkdir()
    outside = root / "outside"
    outside.mkdir()

    # Attempting to escape allowed root via ..
    traversal_target = str(allowed / ".." / "outside")
    with pytest.raises(PermissionError) as exc:
        list_directory(traversal_target, allowed_root=str(allowed))
    assert "Directory traversal detected" in str(exc.value)


def test_list_directory_sensitive_path_blocked():
    with pytest.raises(PermissionError) as exc:
        list_directory(r"C:\Windows\System32\config")
    assert "Access to sensitive system path" in str(exc.value)


@pytest.mark.asyncio
async def test_list_directory_via_tool_registry(tmp_path):
    d = tmp_path / "test_reg"
    d.mkdir()
    (d / "test.txt").write_text("hello", encoding="utf-8")

    result = await tool_registry.run_tool("list_directory", {"dir_path": str(d)})
    assert result["status"] == "ok"
    assert "result" in result
    assert result["result"]["total_entries"] == 1
    assert result["result"]["entries"][0]["name"] == "test.txt"
