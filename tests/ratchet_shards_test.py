"""`make coverage-ratchet-sharded`: the splitter, and the checker's merge of a shard set.

The merge controls follow `coverage_ratchet_guard_test.py`'s doctrine: start from a shard
set the checker accepts, move ONE thing that makes it not the whole suite, and assert the
run refuses to score. A sharded run that scores a partial suite would be the serial
gate's FILTERED hole reopened through a side door.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from scripts import check_coverage_ratchet as ratchet
from scripts import ratchet_shards

_NOW = 1_780_000_000.0
_PLAN = {
    "tests/a_test.py": 40,
    "tests/b_test.py": 25,
    "tests/c_test.py": 20,
    "tests/d_test.py": 10,
    "apps/api/x_test.py": 5,
}
_SERVICES = {
    "postgres": {"env": "DATABASE_URL", "url": "postgresql://localhost/x", "reachable": True},
    "redis": {"env": "REDIS_URL", "url": "redis://localhost:6380/15", "reachable": True},
}
_FRESH = {
    "postgres": {"probed": True, "held": {}},
    "redis": {"probed": True, "held": {}},
}


class TestSplit:
    def test_every_file_lands_in_exactly_one_shard(self) -> None:
        shards = ratchet_shards.split(_PLAN, 3)
        placed = [name for shard in shards for name in shard.files]
        assert sorted(placed) == sorted(_PLAN)

    def test_is_deterministic_whatever_order_the_plan_arrives_in(self) -> None:
        reordered = dict(reversed(list(_PLAN.items())))
        assert ratchet_shards.split(_PLAN, 3) == ratchet_shards.split(reordered, 3)

    def test_is_balanced(self) -> None:
        weights = {f"tests/m{index:03}_test.py": (index * 37) % 50 + 1 for index in range(300)}
        shards = ratchet_shards.split(weights, 4)
        loads = [shard.weight for shard in shards]
        assert sum(loads) == sum(weights.values())
        # LPT puts no shard more than one (largest) file above the lightest.
        assert max(loads) - min(loads) <= max(weights.values())

    def test_never_makes_an_empty_shard(self) -> None:
        shards = ratchet_shards.split({"tests/only_test.py": 3}, 4)
        assert [shard.files for shard in shards] == [("tests/only_test.py",)]

    def test_refuses_zero_shards(self) -> None:
        with pytest.raises(ValueError):
            ratchet_shards.split(_PLAN, 0)


class TestShardEnvironment:
    def test_swaps_only_the_database_name(self) -> None:
        url = "postgresql+psycopg://calevate_app:pw@localhost:5432/calevate_g1"
        moved = ratchet_shards.with_database(url, "calevate_g1_ratchet_2")
        assert moved == "postgresql+psycopg://calevate_app:pw@localhost:5432/calevate_g1_ratchet_2"
        assert ratchet_shards.database_of(url) == "calevate_g1"

    def test_swaps_only_the_redis_db(self) -> None:
        assert ratchet_shards.with_redis_db("redis://localhost:6380/11", 4) == (
            "redis://localhost:6380/4"
        )

    def test_default_redis_dbs_never_take_db_zero_or_the_suites_own(self) -> None:
        dbs = ratchet_shards.default_redis_dbs("redis://localhost:6380/15", 14)
        assert 0 not in dbs and 15 not in dbs
        assert len(set(dbs)) == len(dbs) == 14
        with pytest.raises(SystemExit):
            ratchet_shards.default_redis_dbs("redis://localhost:6380/15", 15)


class TestTheShardsRunTheSameGate:
    """The commands ARE the serial target's, so the scoring is identical by construction."""

    def test_each_shard_measures_and_records(self) -> None:
        command = ratchet_shards.shard_command(["tests/a_test.py"])
        assert command[1:] == [
            "-m",
            "coverage",
            "run",
            "--parallel-mode",
            "-m",
            "pytest",
            "-q",
            "-p",
            "scripts.check_coverage_ratchet",
            "tests/a_test.py",
        ]

    def test_the_score_is_the_serial_targets_command_with_no_arguments(self) -> None:
        assert ratchet_shards.checker_command()[1:] == ["-m", "scripts.check_coverage_ratchet"]

    def test_combine_keeps_each_shards_data_for_the_checker(self) -> None:
        command = ratchet_shards.combine_command(ratchet.DATA_FILE, 2)
        assert "--keep" in command
        assert command[-2:] == [
            str(ratchet.shard_data_file(ratchet.DATA_FILE, 0).parent),
            str(ratchet.shard_data_file(ratchet.DATA_FILE, 1).parent),
        ]


# ============================================================================
# The merge: a shard set scores only when it is provably the whole suite
# ============================================================================


def _manifest(**overrides: Any) -> dict[str, Any]:
    return {
        "schema": ratchet.MANIFEST_SCHEMA,
        "finished_at": _NOW,
        "coverage_active": True,
        "exit_status": 0,
        "collected": 0,
        "collection_errors": 0,
        "collection_skips": 0,
        "deselected": 0,
        "outcomes": {"passed": 0, "failed": 0, "errors": 0, "skipped": 0, "xfailed": 0},
        "selection": {
            "args": [],
            "args_source": "ARGS",
            "keyword": "",
            "markexpr": "",
            "last_failed": False,
        },
        "skip_reasons": {},
        "services": _SERVICES,
        "pre_suite_state": _FRESH,
        "files": {},
        "shard": None,
    } | overrides


def _write(where: Path, raw: dict[str, Any]) -> None:
    where.parent.mkdir(parents=True, exist_ok=True)
    where.write_text(json.dumps(raw), encoding="utf-8")


def _stamp(path: Path, at: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    os.utime(path, (at, at))


def _shard_set(tmp_path: Path, count: int = 2, run: str = "run1") -> Path:
    """A sharded run the checker accepts, laid out exactly as `ratchet_shards` lays it."""
    data = tmp_path / ".coverage"
    plan = _manifest(
        coverage_active=False,
        collected=sum(_PLAN.values()),
        files=dict(_PLAN),
        shard=f"{run} plan",
        selection=_manifest()["selection"] | {"args_source": "TESTPATHS"},
    )
    _write(ratchet.manifest_path(ratchet.plan_data_file(data)), plan)
    for shard in ratchet_shards.split(_PLAN, count):
        files = {name: _PLAN[name] for name in shard.files}
        raw = _manifest(
            collected=shard.weight,
            outcomes={"passed": shard.weight, "failed": 0, "errors": 0, "skipped": 0, "xfailed": 0},
            files=files,
            shard=f"{run} {shard.index}/{count}",
            selection=_manifest()["selection"] | {"args": list(shard.files)},
        )
        shard_file = ratchet.shard_data_file(data, shard.index)
        _write(ratchet.manifest_path(shard_file), raw)
        _stamp(shard_file.with_name(shard_file.name + ".host.pid1.Xabcdefx"), _NOW + 1.0)
    _stamp(data, _NOW + 5.0)
    return data


def _rewrite_shard(data: Path, index: int, **overrides: Any) -> None:
    where = ratchet.manifest_path(ratchet.shard_data_file(data, index))
    raw = json.loads(where.read_text(encoding="utf-8"))
    where.write_text(json.dumps(raw | overrides), encoding="utf-8")


class TestMergingShards:
    def test_a_whole_green_shard_set_is_vouched_for_as_one_run(self, tmp_path: Path) -> None:
        """The does-not-cry-wolf control the rest are measured against."""
        data = _shard_set(tmp_path)
        assert ratchet.unvouched_run(data) == []
        manifest, _ = ratchet.load_run(data)
        assert manifest is not None
        assert manifest.passed == manifest.collected == sum(_PLAN.values())
        assert set(manifest.services) == {
            "postgres (shard 1/2)",
            "redis (shard 1/2)",
            "postgres (shard 2/2)",
            "redis (shard 2/2)",
        }

    def test_a_serial_manifest_beside_the_data_file_wins(self, tmp_path: Path) -> None:
        data = _shard_set(tmp_path)
        _write(ratchet.manifest_path(data), _manifest(coverage_active=False))
        assert any("NOT instrumented" in f for f in ratchet.unvouched_run(data))

    def test_refuses_a_failing_shard(self, tmp_path: Path) -> None:
        data = _shard_set(tmp_path)
        _rewrite_shard(
            data,
            1,
            exit_status=1,
            outcomes={"passed": 0, "failed": 1, "errors": 0, "skipped": 0, "xfailed": 0},
        )
        assert any("did not pass" in f for f in ratchet.unvouched_run(data))

    def test_refuses_a_shard_that_left_no_manifest(self, tmp_path: Path) -> None:
        """Crashed, killed, or never started: its share of the suite was not measured."""
        data = _shard_set(tmp_path, count=3)
        ratchet.manifest_path(ratchet.shard_data_file(data, 2)).unlink()
        failures = ratchet.unvouched_run(data)
        assert any("shard 3/3 left no manifest" in f for f in failures)
        assert any("ran in no shard" in f for f in failures)

    def test_refuses_when_the_last_shard_is_missing_and_none_says_how_many(
        self, tmp_path: Path
    ) -> None:
        """Losing the highest index cannot shrink the set: every shard states its count."""
        data = _shard_set(tmp_path, count=2)
        ratchet.manifest_path(ratchet.shard_data_file(data, 1)).unlink()
        assert any("shard 2/2 left no manifest" in f for f in ratchet.unvouched_run(data))

    def test_refuses_when_every_shard_is_missing(self, tmp_path: Path) -> None:
        data = _shard_set(tmp_path)
        for index in range(2):
            ratchet.manifest_path(ratchet.shard_data_file(data, index)).unlink()
        assert any("nothing was measured" in f for f in ratchet.unvouched_run(data))

    def test_refuses_a_shard_that_collected_nothing(self, tmp_path: Path) -> None:
        data = _shard_set(tmp_path)
        _rewrite_shard(data, 0, files={}, collected=0, exit_status=5)
        failures = ratchet.unvouched_run(data)
        assert any("ran in no shard" in f for f in failures)
        assert any("did not pass" in f for f in failures)

    def test_refuses_a_shard_that_collected_fewer_tests_than_the_suite(
        self, tmp_path: Path
    ) -> None:
        data = _shard_set(tmp_path)
        raw = json.loads(
            ratchet.manifest_path(ratchet.shard_data_file(data, 0)).read_text(encoding="utf-8")
        )
        first = sorted(raw["files"])[0]
        _rewrite_shard(data, 0, files=raw["files"] | {first: raw["files"][first] - 1})
        assert any(f"from {first}" in f for f in ratchet.unvouched_run(data))

    def test_refuses_a_shard_that_was_killed_before_saving_its_data(self, tmp_path: Path) -> None:
        data = _shard_set(tmp_path)
        directory = ratchet.shard_data_file(data, 1).parent
        for saved in directory.glob(".coverage.*"):
            saved.unlink()
        assert any("saved no coverage data" in f for f in ratchet.unvouched_run(data))

    def test_refuses_a_shard_rerun_on_its_own(self, tmp_path: Path) -> None:
        """Re-running the shard that failed until it passes is not the gate passing."""
        data = _shard_set(tmp_path)
        _rewrite_shard(data, 1, shard="run2 1/2")
        failures = ratchet.unvouched_run(data)
        assert any("belongs to another run" in f for f in failures)
        assert any("left no manifest" in f for f in failures)

    def test_refuses_a_shard_in_the_wrong_directory(self, tmp_path: Path) -> None:
        data = _shard_set(tmp_path)
        _rewrite_shard(data, 1, shard="run1 0/2")
        assert any("does not fit its directory" in f for f in ratchet.unvouched_run(data))

    def test_refuses_a_file_run_in_two_shards(self, tmp_path: Path) -> None:
        data = _shard_set(tmp_path)
        other = json.loads(
            ratchet.manifest_path(ratchet.shard_data_file(data, 1)).read_text(encoding="utf-8")
        )
        stolen = sorted(other["files"])[0]
        raw = json.loads(
            ratchet.manifest_path(ratchet.shard_data_file(data, 0)).read_text(encoding="utf-8")
        )
        files = raw["files"] | {stolen: other["files"][stolen]}
        _rewrite_shard(data, 0, files=files, selection=raw["selection"] | {"args": list(files)})
        assert any(f"{stolen} ran in shard" in f for f in ratchet.unvouched_run(data))

    def test_refuses_a_shard_started_with_a_keyword_filter(self, tmp_path: Path) -> None:
        data = _shard_set(tmp_path)
        _rewrite_shard(data, 0, selection=_manifest()["selection"] | {"keyword": "rls"})
        assert any("FILTERED" in f and "-k 'rls'" in f for f in ratchet.unvouched_run(data))

    def test_refuses_a_shard_started_on_something_other_than_its_files(
        self, tmp_path: Path
    ) -> None:
        data = _shard_set(tmp_path)
        _rewrite_shard(data, 0, selection=_manifest()["selection"] | {"args": ["tests"]})
        assert any("not started on exactly the files" in f for f in ratchet.unvouched_run(data))

    def test_refuses_a_plan_that_was_itself_a_subset(self, tmp_path: Path) -> None:
        """`--files`: the plumbing proof. Everything merges, and it still cannot score."""
        data = _shard_set(tmp_path)
        where = ratchet.manifest_path(ratchet.plan_data_file(data))
        raw = json.loads(where.read_text(encoding="utf-8"))
        raw["selection"]["args_source"] = "ARGS"
        where.write_text(json.dumps(raw), encoding="utf-8")
        assert any("FILTERED" in f for f in ratchet.unvouched_run(data))

    def test_refuses_when_the_plan_is_missing(self, tmp_path: Path) -> None:
        data = _shard_set(tmp_path)
        ratchet.manifest_path(ratchet.plan_data_file(data)).unlink()
        assert any("its plan" in f and "missing" in f for f in ratchet.unvouched_run(data))

    def test_refuses_a_plan_whose_collection_failed(self, tmp_path: Path) -> None:
        data = _shard_set(tmp_path)
        where = ratchet.manifest_path(ratchet.plan_data_file(data))
        raw = json.loads(where.read_text(encoding="utf-8"))
        where.write_text(json.dumps(raw | {"collection_errors": 1}), encoding="utf-8")
        assert any("collecting the whole suite" in f for f in ratchet.unvouched_run(data))

    def test_refuses_a_combined_file_older_than_a_shards_data(self, tmp_path: Path) -> None:
        data = _shard_set(tmp_path)
        os.utime(data, (_NOW + 0.5, _NOW + 0.5))
        assert any("combined before" in f for f in ratchet.unvouched_run(data))

    def test_refuses_a_shard_whose_store_was_not_fresh(self, tmp_path: Path) -> None:
        data = _shard_set(tmp_path)
        stale = {
            "probed": True,
            "held": {"keys": 3},
            "summary": "3 key(s)",
            "why": "w",
            "remedy": "r",
        }
        _rewrite_shard(data, 1, pre_suite_state=_FRESH | {"redis": stale})
        assert any(
            "redis (shard 2/2) was NOT in the state" in f for f in ratchet.unvouched_run(data)
        )
