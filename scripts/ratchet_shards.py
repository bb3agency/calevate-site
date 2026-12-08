"""`make coverage-ratchet-sharded`: the coverage ratchet's suite as N concurrent processes.

The serial gate (`make coverage-ratchet`) runs every test in one process under coverage,
which takes longer than some machines will let a job live. This runs the SAME gate in
shards and changes nothing about how it is scored:

1. **Plan.** `pytest --collect-only` over `testpaths`, with the ratchet's plugin, records
   how many tests each file holds. The checker later proves the shards add up to this.
2. **Split.** Whole test files (module-scoped fixtures stay together) into N shards,
   heaviest first onto the lightest shard, by collected test count. The repo records no
   per-test durations, and a count is what the plan already has.
3. **Isolate.** Each shard gets its own database, cloned from the one `DATABASE_URL`
   names (`CREATE DATABASE … TEMPLATE`, so it starts migrated and seeded, which is why
   `make db-reset` comes first), its own Redis db that must already be empty, and its own
   `COVERAGE_FILE` directory. Only that shard's process sees those variables.
4. **Run.** `coverage run --parallel-mode -m pytest -q -p scripts.check_coverage_ratchet
   <files>` per shard, concurrently.
5. **Score.** `coverage combine`, then `python -m scripts.check_coverage_ratchet` with no
   arguments, exactly as the serial target runs it. This script exits with the checker's
   own status. The checker refuses a shard set that is incomplete, overlapping, from two
   runs, or missing a measurement (`merge_shards` in that file), so nothing here is
   trusted to say the run was whole.

The shard databases are dropped and the shard Redis dbs flushed afterwards. Only names
this script makes (`<database>_ratchet_<i>`) are ever created or dropped, and a Redis db
that held anything before the run is refused rather than flushed: it is somebody's.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import cast
from urllib.parse import urlsplit, urlunsplit

import redis
from apps.api.core.settings import effective_env
from sqlalchemy import Engine, create_engine, text

from scripts import check_coverage_ratchet as ratchet
from scripts.db_reset import LOOPBACK_HOSTS

REPO_ROOT = ratchet.REPO_ROOT
DATA_FILE = ratchet.DATA_FILE
LOG_DIR_NAME = "logs"

#: Redis databases a shard may use when none are named: the top of the default 16,
#: never db 0 (the suite's own default) and never the one `REDIS_URL` names.
REDIS_DB_CEILING = 15

#: Exit status when the gate could not even be started (a busy template database, a
#: Redis db that is not empty). Matches the checker's REFUSED: no verdict, not a pass.
EXIT_NOT_RUN = ratchet.EXIT_REFUSED


@dataclass(frozen=True, slots=True)
class Shard:
    index: int
    files: tuple[str, ...]
    weight: int


def split(weights: Mapping[str, int], count: int) -> list[Shard]:
    """Longest-processing-time-first: heaviest file onto the currently lightest shard.

    Deterministic: files are taken by (weight descending, path), ties between shards go
    to the lower index, and each shard's files are returned sorted. Never more shards
    than files, so no shard is empty.
    """
    if count < 1:
        raise ValueError("at least one shard")
    count = min(count, len(weights))
    loads = [0] * count
    members: list[list[str]] = [[] for _ in range(count)]
    for name, weight in sorted(weights.items(), key=lambda item: (-item[1], item[0])):
        target = min(range(count), key=lambda index: (loads[index], index))
        loads[target] += weight
        members[target].append(name)
    return [
        Shard(index=index, files=tuple(sorted(members[index])), weight=loads[index])
        for index in range(count)
    ]


def with_database(url: str, database: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{database}"))


def database_of(url: str) -> str:
    return urlsplit(url).path.lstrip("/")


def with_redis_db(url: str, db: int) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{db}"))


def redis_db_of(url: str) -> int:
    path = urlsplit(url).path.lstrip("/")
    return int(path) if path else 0


def default_redis_dbs(redis_url: str, count: int) -> list[int]:
    taken = {0, redis_db_of(redis_url)}
    free = [db for db in range(REDIS_DB_CEILING, 0, -1) if db not in taken]
    if len(free) < count:
        raise SystemExit(f"only {len(free)} Redis db(s) are free for {count} shard(s)")
    return free[:count]


def shard_database(template: str, index: int) -> str:
    return f"{template}_ratchet_{index}"


def shard_command(files: Sequence[str]) -> list[str]:
    """The serial target's measuring command, in parallel mode, over one shard's files."""
    return [
        sys.executable,
        "-m",
        "coverage",
        "run",
        "--parallel-mode",
        "-m",
        "pytest",
        "-q",
        "-p",
        "scripts.check_coverage_ratchet",
        *files,
    ]


def plan_command(files: Sequence[str]) -> list[str]:
    return [
        sys.executable,
        "-m",
        "pytest",
        "--collect-only",
        "-q",
        "-p",
        "scripts.check_coverage_ratchet",
        *files,
    ]


def combine_command(data_file: Path, shard_count: int) -> list[str]:
    # `--keep` leaves each shard's data in place: the checker proves every shard saved one.
    return [
        sys.executable,
        "-m",
        "coverage",
        "combine",
        "--keep",
        f"--data-file={data_file}",
        *(str(ratchet.shard_data_file(data_file, index).parent) for index in range(shard_count)),
    ]


def checker_command() -> list[str]:
    """Exactly what `make coverage-ratchet` runs to score: no arguments."""
    return [sys.executable, "-m", "scripts.check_coverage_ratchet"]


# --- the stores --------------------------------------------------------------


def _refuse_unless_local(env: Mapping[str, str], owner_url: str, redis_url: str) -> None:
    """The same two facts `db-reset` and `redis-reset` require: this creates and drops
    databases and flushes Redis dbs."""
    if env.get("APP_ENV") != "local":
        raise SystemExit(f"ratchet_shards refuses: APP_ENV is {env.get('APP_ENV')!r}, not 'local'")
    for name, url in (("ALEMBIC_DATABASE_URL", owner_url), ("REDIS_URL", redis_url)):
        host = urlsplit(url).hostname or ""
        if host not in LOOPBACK_HOSTS:
            raise SystemExit(f"ratchet_shards refuses: {name} points at non-loopback {host!r}")


def _owner_engine(owner_url: str) -> Engine:
    maintenance = with_database(owner_url.replace("+asyncpg", "+psycopg"), "postgres")
    return create_engine(maintenance, isolation_level="AUTOCOMMIT")


def clone_databases(owner_url: str, template: str, names: Sequence[str]) -> list[str]:
    """Create each database from `template`; returns the ones actually created."""
    created: list[str] = []
    engine = _owner_engine(owner_url)
    try:
        with engine.connect() as connection:
            owner = connection.execute(
                text("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = :name"),
                {"name": template},
            ).scalar_one()
            for name in names:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
                connection.execute(
                    text(f'CREATE DATABASE "{name}" TEMPLATE "{template}" OWNER "{owner}"')
                )
                created.append(name)
    finally:
        engine.dispose()
    return created


def drop_databases(owner_url: str, names: Sequence[str]) -> None:
    engine = _owner_engine(owner_url)
    try:
        with engine.connect() as connection:
            for name in names:
                connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        engine.dispose()


def _redis(url: str) -> redis.Redis:
    return redis.Redis.from_url(url, socket_connect_timeout=2.0, socket_timeout=10.0)


def occupied_redis_dbs(redis_url: str, dbs: Sequence[int]) -> list[int]:
    occupied: list[int] = []
    for db in dbs:
        client = _redis(with_redis_db(redis_url, db))
        try:
            if int(cast(int, client.dbsize())):
                occupied.append(db)
        finally:
            client.close()
    return occupied


def flush_redis_dbs(redis_url: str, dbs: Sequence[int]) -> None:
    """Empty what the shards filled, and rewrite the snapshot (see `scripts/redis_reset`)."""
    for position, db in enumerate(dbs, start=1):
        client = _redis(with_redis_db(redis_url, db))
        try:
            client.flushdb()
            if position == len(dbs):
                client.save()
        finally:
            client.close()


# --- the run -----------------------------------------------------------------


def _clear_previous_run(data_file: Path) -> None:
    """Every artefact a previous run could leave for the checker to mistake for this one."""
    shutil.rmtree(ratchet.shards_dir(data_file), ignore_errors=True)
    for stale in (data_file, ratchet.manifest_path(data_file)):
        stale.unlink(missing_ok=True)
    for stale in data_file.parent.glob(data_file.name + ".*"):
        stale.unlink(missing_ok=True)


def _shard_env(
    base: Mapping[str, str], urls: Mapping[str, str], coverage_file: Path, tag: str
) -> dict[str, str]:
    return {**base, **urls, "COVERAGE_FILE": str(coverage_file), ratchet.SHARD_ENV: tag}


def _run_plan(files: Sequence[str], run_id: str, data_file: Path, log_dir: Path) -> None:
    plan_file = ratchet.plan_data_file(data_file)
    plan_file.parent.mkdir(parents=True, exist_ok=True)
    env = _shard_env(os.environ, {}, plan_file, f"{run_id} plan")
    with (log_dir / "plan.log").open("w", encoding="utf-8") as log:
        status = subprocess.run(
            plan_command(files), cwd=REPO_ROOT, env=env, stdout=log, stderr=subprocess.STDOUT
        ).returncode
    print(f"ratchet_shards: plan collected with exit {status} (log: {log_dir / 'plan.log'})")


def _plan_weights(data_file: Path) -> dict[str, int]:
    manifest = ratchet.read_manifest(ratchet.manifest_path(ratchet.plan_data_file(data_file)))
    return {} if isinstance(manifest, str) else dict(manifest.files)


def _run_shards(
    shards: Sequence[Shard],
    envs: Sequence[Mapping[str, str]],
    log_dir: Path,
) -> list[int]:
    processes: list[subprocess.Popen[bytes]] = []
    logs = []
    try:
        for shard, env in zip(shards, envs, strict=True):
            log = (log_dir / f"shard-{shard.index}.log").open("wb")
            logs.append(log)
            processes.append(
                subprocess.Popen(
                    shard_command(shard.files),
                    cwd=REPO_ROOT,
                    env=dict(env),
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
            )
            print(
                f"ratchet_shards: shard {shard.index + 1}/{len(shards)} started: "
                f"{len(shard.files)} file(s), {shard.weight} test(s)"
            )
        statuses = []
        for shard, process in zip(shards, processes, strict=True):
            statuses.append(process.wait())
            print(f"ratchet_shards: shard {shard.index + 1}/{len(shards)} exited {statuses[-1]}")
        return statuses
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
        for log in logs:
            log.close()


def _raise_on_term(signum: int, frame: FrameType | None) -> None:
    raise SystemExit(128 + signum)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--shards", type=int, default=4)
    parser.add_argument(
        "--redis-dbs",
        default="",
        help="comma-separated Redis db numbers, one per shard (default: from 15 down)",
    )
    parser.add_argument(
        "--files",
        nargs="+",
        default=[],
        help="run only these test files: the plumbing proof. The checker REFUSES the "
        "result as a filtered run, which is the correct outcome for a subset.",
    )
    args = parser.parse_args(argv)
    # A SIGTERM must still reach the `finally` below, or the shard databases outlive the run.
    signal.signal(signal.SIGTERM, _raise_on_term)

    env = effective_env()
    database_url = env.get("DATABASE_URL", "")
    owner_url = env.get("ALEMBIC_DATABASE_URL", "")
    redis_url = env.get("REDIS_URL", "")
    if not (database_url and owner_url and redis_url):
        print("ratchet_shards: DATABASE_URL, ALEMBIC_DATABASE_URL and REDIS_URL must be set")
        return EXIT_NOT_RUN
    _refuse_unless_local(env, owner_url, redis_url)
    template = database_of(database_url)

    data_file = DATA_FILE
    _clear_previous_run(data_file)
    log_dir = ratchet.shards_dir(data_file) / LOG_DIR_NAME
    log_dir.mkdir(parents=True)
    run_id = uuid.uuid4().hex[:12]
    started = time.monotonic()

    _run_plan(args.files, run_id, data_file, log_dir)
    weights = _plan_weights(data_file)
    if not weights:
        # Nothing to split. The checker reads the broken plan and says why.
        return subprocess.run(checker_command(), cwd=REPO_ROOT).returncode
    shards = split(weights, args.shards)

    if args.redis_dbs:
        redis_dbs = [int(db) for db in args.redis_dbs.split(",")]
    else:
        redis_dbs = default_redis_dbs(redis_url, len(shards))
    if len(redis_dbs) < len(shards) or 0 in redis_dbs or redis_db_of(redis_url) in redis_dbs:
        print(f"ratchet_shards: need {len(shards)} Redis db(s), none of them 0 or REDIS_URL's")
        return EXIT_NOT_RUN
    redis_dbs = redis_dbs[: len(shards)]
    occupied = occupied_redis_dbs(redis_url, redis_dbs)
    if occupied:
        print(
            f"ratchet_shards: Redis db(s) {occupied} already hold keys. A shard needs an "
            "empty one, and one that is not empty belongs to someone; pick others with "
            "--redis-dbs (REDIS_DBS= in make)."
        )
        return EXIT_NOT_RUN

    names = [shard_database(template, shard.index) for shard in shards]
    created: list[str] = []
    try:
        try:
            created = clone_databases(owner_url, template, names)
        except Exception as exc:
            print(
                f"ratchet_shards: could not clone {template!r} ({type(exc).__name__}: {exc}). "
                "A template must have no other connections; stop whatever is using it."
            )
            return EXIT_NOT_RUN
        envs = [
            _shard_env(
                os.environ,
                {
                    "DATABASE_URL": with_database(database_url, names[shard.index]),
                    "ALEMBIC_DATABASE_URL": with_database(owner_url, names[shard.index]),
                    "REDIS_URL": with_redis_db(redis_url, redis_dbs[shard.index]),
                },
                ratchet.shard_data_file(data_file, shard.index),
                f"{run_id} {shard.index}/{len(shards)}",
            )
            for shard in shards
        ]
        for shard in shards:
            ratchet.shard_data_file(data_file, shard.index).parent.mkdir(parents=True)
        _run_shards(shards, envs, log_dir)
    finally:
        drop_databases(owner_url, created)
        flush_redis_dbs(redis_url, redis_dbs)

    minutes = (time.monotonic() - started) / 60
    print(f"ratchet_shards: shards finished in {minutes:.1f} min; logs in {log_dir}")
    combined = subprocess.run(combine_command(data_file, len(shards)), cwd=REPO_ROOT).returncode
    if combined:
        print(f"ratchet_shards: coverage combine exited {combined}; the checker will say why")
    return subprocess.run(checker_command(), cwd=REPO_ROOT).returncode


if __name__ == "__main__":
    sys.exit(main())
