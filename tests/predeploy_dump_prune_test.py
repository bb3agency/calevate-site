"""Pre-deploy pg_dumps are pruned to the newest 5 or the last 14 days, never fewer.

Only the names `calevate-predeploy-backup` writes are pruned; a dump made by hand in the same
directory survives every rule.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

from tests.platform_support import requires_posix_shell

REPO_ROOT = Path(__file__).resolve().parents[1]
PRUNE = REPO_ROOT / "scripts" / "backup" / "prune-predeploy-dumps.sh"
PREDEPLOY_BACKUP = REPO_ROOT / "infra" / "privileged" / "sbin" / "calevate-predeploy-backup"
DAY = 86400
_OWN_DUMP = re.compile(r"^OWN_DUMP='([^']+)'$", re.MULTILINE)


def _own_name(when: float) -> str:
    """The name `calevate-predeploy-backup` gives a dump taken at `when`."""
    stamp = datetime.fromtimestamp(when, tz=UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"pre-deploy-{stamp}.dump"


def _aged(path: Path, age_days: int) -> Path:
    when = time.time() - age_days * DAY
    path.write_bytes(b"x")
    os.utime(path, (when, when))
    return path


def _dumps(directory: Path, ages_days: list[int]) -> list[Path]:
    # A minute apart as well, so two dumps of the same age never share a name.
    now = time.time()
    return [
        _aged(directory / _own_name(now - age * DAY - i * 60), age)
        for i, age in enumerate(ages_days)
    ]


def _prune(directory: Path, **env: str) -> subprocess.CompletedProcess[str]:
    bin_dir = directory.parent / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "logger").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "logger").chmod(0o755)
    full_env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "PREDEPLOY_DUMP_DIR": str(directory),
        **env,
    }
    return subprocess.run(
        ["bash", str(PRUNE)], capture_output=True, text=True, env=full_env, timeout=60
    )


@requires_posix_shell
def test_old_dumps_beyond_the_newest_five_are_deleted(tmp_path: Path) -> None:
    folder = tmp_path / "dumps"
    folder.mkdir()
    paths = _dumps(folder, [1, 3, 20, 25, 30, 40, 50, 60])
    proc = _prune(folder)
    assert proc.returncode == 0, proc.stderr
    survivors = sorted(p.name for p in folder.iterdir())
    assert survivors == sorted(p.name for p in paths[:5])
    assert "deleted=3" in proc.stdout


@requires_posix_shell
def test_recent_dumps_are_kept_even_beyond_five(tmp_path: Path) -> None:
    folder = tmp_path / "dumps"
    folder.mkdir()
    _dumps(folder, [1, 2, 3, 4, 5, 6, 7, 8])
    proc = _prune(folder)
    assert proc.returncode == 0, proc.stderr
    assert len(list(folder.iterdir())) == 8


@requires_posix_shell
def test_a_quiet_fortnight_never_leaves_fewer_than_five(tmp_path: Path) -> None:
    folder = tmp_path / "dumps"
    folder.mkdir()
    _dumps(folder, [30, 31, 32, 33, 34, 35])
    proc = _prune(folder)
    assert proc.returncode == 0, proc.stderr
    assert len(list(folder.iterdir())) == 5


@requires_posix_shell
def test_only_dump_files_are_touched(tmp_path: Path) -> None:
    folder = tmp_path / "dumps"
    folder.mkdir()
    _dumps(folder, [40, 41, 42, 43, 44, 45, 46])
    keep = folder / "notes.txt"
    keep.write_text("keep me")
    os.utime(keep, (time.time() - 90 * DAY, time.time() - 90 * DAY))
    proc = _prune(folder)
    assert proc.returncode == 0, proc.stderr
    assert keep.exists()


@requires_posix_shell
def test_a_missing_directory_is_nothing_to_do(tmp_path: Path) -> None:
    proc = _prune(tmp_path / "absent")
    assert proc.returncode == 0, proc.stderr


@requires_posix_shell
def test_a_non_numeric_setting_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "dumps"
    folder.mkdir()
    _dumps(folder, [40, 41, 42, 43, 44, 45, 46])
    proc = _prune(folder, PREDEPLOY_DUMP_KEEP_LAST="five")
    assert proc.returncode == 2
    assert len(list(folder.iterdir())) == 7


@requires_posix_shell
def test_a_leading_zero_is_read_as_decimal_not_octal(tmp_path: Path) -> None:
    # `08` is not octal; read as such, the keep-newest guard errored and was skipped, and
    # every dump past the age cutoff went, the newest included.
    folder = tmp_path / "dumps"
    folder.mkdir()
    _dumps(folder, [30, 31, 32, 33, 34, 35, 36, 37, 38, 39])
    proc = _prune(folder, PREDEPLOY_DUMP_KEEP_LAST="08", PREDEPLOY_DUMP_KEEP_DAYS="09")
    assert proc.returncode == 0, proc.stderr
    assert "value too great" not in proc.stderr
    assert len(list(folder.iterdir())) == 8


@requires_posix_shell
def test_a_hand_made_dump_is_never_pruned(tmp_path: Path) -> None:
    folder = tmp_path / "dumps"
    folder.mkdir()
    own = _dumps(folder, [40, 41, 42, 43, 44, 45, 46])
    hand_made = [
        _aged(folder / "move.dump", 90),
        _aged(folder / "pre-abc1234-2026-09-01-1200.dump", 90),
        _aged(folder / "pre-deploy-before-move.dump", 90),
    ]
    proc = _prune(folder, PREDEPLOY_DUMP_KEEP_LAST="0", PREDEPLOY_DUMP_KEEP_DAYS="0")
    assert proc.returncode == 0, proc.stderr
    assert all(path.exists() for path in hand_made)
    assert not any(path.exists() for path in own)
    assert "deleted=7" in proc.stdout


def test_both_retention_rules_match_the_same_names() -> None:
    """The root script's own KEEP prune and the nightly prune select by one glob."""
    patterns = [_OWN_DUMP.findall(path.read_text()) for path in (PRUNE, PREDEPLOY_BACKUP)]
    assert patterns[0] == patterns[1]
    assert len(patterns[0]) == 1
    assert "$OWN_DUMP" in PREDEPLOY_BACKUP.read_text().split("mapfile -t old", 1)[1]


def test_the_glob_matches_the_name_the_backup_writes() -> None:
    from fnmatch import fnmatchcase

    (glob,) = _OWN_DUMP.findall(PREDEPLOY_BACKUP.read_text())
    assert 'pre-deploy-$(date -u +%Y%m%dT%H%M%SZ).dump"' in PREDEPLOY_BACKUP.read_text()
    assert fnmatchcase(_own_name(time.time()), glob)
    assert not fnmatchcase(_own_name(time.time()) + ".partial", glob)
    assert not fnmatchcase("move.dump", glob)
