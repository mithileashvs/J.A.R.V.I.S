import os
import shutil
import tempfile
import pytest

from app.tools.file_ops import (
    apply_fix,
    rollback_fix,
    find_project_root,
    get_backup_dir,
    migrate_existing_backups,
)


class TestApplyFixBackupHygiene:
    """
    Task C3.3: apply_fix backups moved from beside source files to
    .jarvis/backups/<project>/<timestamp>/, legacy backup migration,
    and rollback behavior with no stray files left in the project.
    """

    def test_apply_fix_creates_backup_in_jarvis_directory(self, tmp_path):
        # Create a mock project tree with a marker (.git)
        project_dir = tmp_path / "my_project"
        project_dir.mkdir()
        (project_dir / ".git").mkdir()

        src_dir = project_dir / "src"
        src_dir.mkdir()
        target_file = src_dir / "module.py"
        target_file.write_text("x = 1\n", encoding="utf-8")

        new_content = "x = 2\n"
        result = apply_fix(str(target_file), new_content, description="Update x")

        # 1. Target file updated
        assert target_file.read_text(encoding="utf-8") == new_content

        # 2. Backup path is in .jarvis/backups/<project>/<timestamp>/
        assert os.path.exists(result.backup_path)
        rel_backup = os.path.relpath(result.backup_path, str(project_dir))
        assert rel_backup.replace("\\", "/").startswith(".jarvis/backups/my_project/")
        assert os.path.basename(result.backup_path) == "module.py"

        # 3. Content in backup is original content
        with open(result.backup_path, "r", encoding="utf-8") as bf:
            assert bf.read() == "x = 1\n"

        # 4. Crucial: NO stray backup files left in src_dir
        src_files = os.listdir(str(src_dir))
        assert src_files == ["module.py"], f"Found stray files in src: {src_files}"

    def test_rollback_restores_from_jarvis_backup(self, tmp_path):
        project_dir = tmp_path / "rollback_proj"
        project_dir.mkdir()
        (project_dir / "pyproject.toml").write_text("[project]\nname='test'\n", encoding="utf-8")

        target_file = project_dir / "calc.py"
        target_file.write_text("def add(a, b): return a + b\n", encoding="utf-8")

        # Apply edit
        res = apply_fix(str(target_file), "def add(a, b): return a * b\n", description="Break add")
        assert target_file.read_text(encoding="utf-8") == "def add(a, b): return a * b\n"

        # Rollback without explicit backup_path (must find it in .jarvis/backups)
        rb_res = rollback_fix(str(target_file))
        assert rb_res["status"] == "ok"
        assert target_file.read_text(encoding="utf-8") == "def add(a, b): return a + b\n"

        # No stray backup files beside source
        proj_files = sorted(os.listdir(str(project_dir)))
        assert ".jarvis" in proj_files
        assert "calc.py" in proj_files
        assert "pyproject.toml" in proj_files
        # No .jarvis-backup-* file in root
        stray = [f for f in proj_files if "backup" in f]
        assert stray == [], f"Found stray backup in project dir: {stray}"

    def test_migrate_existing_beside_source_backups(self, tmp_path):
        project_dir = tmp_path / "migr_proj"
        project_dir.mkdir()
        (project_dir / ".git").mkdir()

        # Place a source file and a legacy beside-source backup
        target_file = project_dir / "service.py"
        target_file.write_text("service = 2\n", encoding="utf-8")

        legacy_backup = project_dir / "service.py.jarvis-backup-20260101120000"
        legacy_backup.write_text("service = 1\n", encoding="utf-8")

        # Run migration
        moved = migrate_existing_backups(str(project_dir))
        assert len(moved) == 1

        # Legacy file beside source is gone
        assert not legacy_backup.exists()

        # Destination file is in .jarvis/backups/
        assert os.path.exists(moved[0])
        assert ".jarvis" in moved[0]
        with open(moved[0], "r", encoding="utf-8") as f:
            assert f.read() == "service = 1\n"

        # Rollback can restore from the migrated backup
        rb_res = rollback_fix(str(target_file))
        assert rb_res["status"] == "ok"
        assert target_file.read_text(encoding="utf-8") == "service = 1\n"
