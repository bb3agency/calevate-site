"""How many calls one process of the call loop carries, measured in a container with a CPU limit.

    python scripts/load_voice_worker.py --cpus 1 --calls 10,20,40
    python scripts/load_voice_worker.py --calls 5,10,20 --core 3 --neighbours 2 --shares 4096

The second form is a small server: the loop on one core that other programs keep busy, with the
weight `compose.voice.yml` gives it.

Three containers on a network of their own: the real server under the limit, the local doubles
of Sarvam, Gemini and our API, and phones that stream and listen in real time. Every phone
talks for the whole run, about a turn every six seconds, which is busier than a real call. No
provider is called and nothing is paid for.

What decides the figure is the caller's ear, not the CPU graph: how late the agent's answer is
(`first_audio_ms` of the call's own report, against the same thing with one call), and how often
its sound arrived later than the carrier could hide. The figures of record are in
`docs/VOICE-WORKER.md`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import statistics
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from itertools import pairwise
from pathlib import Path
from typing import Any

IMAGE = "ghcr.io/astral-sh/uv:python3.12-bookworm-slim"
_NAME = "voice-load-"
#: Named for the run, so two runs on one machine do not remove each other's containers. The phones'
#: container is given the name as its host name.
_HOST = socket.gethostname()
RUN = _HOST if _HOST.startswith(_NAME) else f"{_NAME}{os.getpid()}"
NETWORK, WORKER, DOUBLES, NEIGHBOUR = RUN, f"{RUN}-worker", f"{RUN}-doubles", f"{RUN}-neighbour"
ROOT = Path(__file__).resolve().parents[1]
#: Phones to one process: more and the phones, not the server, would be what is late.
PHONES_PER_PROCESS = 10
#: Sound later than this behind the piece before it is a gap the caller can hear: a carrier
#: holds a few pieces in hand and no more.
GAP_MS = 80.0


# -- inside the phones' container -------------------------------------------------------------


async def _one_phone(key: str, seconds: float) -> dict[str, float]:
    from voice_worker_tests.fake_carrier import FakePhone

    phone = FakePhone(f"ws://{WORKER}:8080", key)
    arrivals: list[float] = []

    class Watched(bytearray):
        def extend(self, sound: Any) -> None:  # type: ignore[override]
            arrivals.append(time.monotonic())
            super().extend(sound)

    phone.received = Watched()
    await phone.connect()
    until = time.monotonic() + seconds
    await phone.until_agent_stops(limit_s=60)
    while time.monotonic() < until:
        phone.say(1.2)
        try:
            await phone.until_agent_stops(quiet_s=0.8, limit_s=20)
        except AssertionError:
            break
        await asyncio.sleep(0.7)
    await phone.hang_up()
    spans = [(b - a) * 1000 for a, b in pairwise(arrivals)]
    inside = [s for s in spans if s < 600]
    return {"sound_s": phone.heard_seconds, "gaps": sum(s > GAP_MS for s in inside)}


def _phones(keys: list[str], seconds: float) -> list[dict[str, float]]:
    async def run() -> list[dict[str, float]]:
        async def later(index: int, key: str) -> dict[str, float]:
            # Calls do not all begin in one instant.
            await asyncio.sleep(index * 0.25)
            return await _one_phone(key, seconds)

        return await asyncio.gather(*(later(i, k) for i, k in enumerate(keys)))

    return asyncio.run(run())


def _post(url: str, body: Any) -> Any:
    request = urllib.request.Request(
        url, json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=20) as answered:
        return json.load(answered)


def drive(calls: int, seconds: float, run: str) -> dict[str, Any]:
    from voice_worker_tests.conftest import session_for

    doubles = f"http://{DOUBLES}:9000"
    keys = [f"{run}-{i}" for i in range(calls)]
    _post(
        f"{doubles}/control/calls",
        {
            "words": "what time do you close today",
            "reply": {
                "pieces": ["We close at six in the evening, ", "and at two on a Sunday. ", "Okay?"],
                "wait_s": 0.25,
            },
            # One model key for every call, as the platform has: its client is shared.
            "sessions": {
                k: session_for(k, doubles, keys={"google": "key-shared"}) for k in [*keys, "shared"]
            },
        },
    )
    shares = [keys[i : i + PHONES_PER_PROCESS] for i in range(0, calls, PHONES_PER_PROCESS)]
    with ProcessPoolExecutor(len(shares)) as pool:
        heard = [row for rows in pool.map(_phones, shares, [seconds] * len(shares)) for row in rows]
    time.sleep(3)
    with urllib.request.urlopen(f"{doubles}/control/calls", timeout=20) as answered:
        held = json.load(answered)
    reports = [report for key in keys for report in held[key]["reports"]]
    waits = [t["first_audio_ms"] for r in reports for t in r["timings"] if t["first_audio_ms"]]
    sound_min = sum(row["sound_s"] for row in heard) / 60
    return {
        "reported": len(reports),
        "failed": sum(bool(r["failed_provider"]) for r in reports),
        "turns": len(waits),
        "answer_ms_p50": round(statistics.median(waits)) if waits else None,
        "answer_ms_p95": round(statistics.quantiles(waits, n=20)[18]) if len(waits) > 20 else None,
        "gaps_per_sound_minute": round(sum(row["gaps"] for row in heard) / sound_min, 2),
    }


# -- on the host ---------------------------------------------------------------------------------


def _docker(*args: str, check: bool = True) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, check=False)
    if check and done.returncode:
        sys.exit(f"docker {' '.join(args[:4])}: {done.stderr.strip()}")
    return done.stdout.strip()


def _start(name: str, venv: str, command: str, *extra: str) -> None:
    _docker(
        *("run", "-d", "--name", name, "--network", NETWORK),
        *("-v", f"{venv}:/opt/venv:ro", "-v", f"{ROOT.as_posix()}:/app:ro"),
        *("-w", "/app/apps/voice-worker", "-e", "PYTHONDONTWRITEBYTECODE=1"),
        *extra,
        *(IMAGE, "sh", "-c", f"exec /opt/venv/bin/{command}"),
    )


def _clear(neighbours: int) -> None:
    names = [WORKER, DOUBLES, *(f"{NEIGHBOUR}-{number}" for number in range(neighbours))]
    _docker("rm", "-f", *names, check=False)


def _read(path: str) -> str:
    return _docker("exec", WORKER, "cat", path)


def _cpu_us() -> int:
    stat = _read("/sys/fs/cgroup/cpu.stat").splitlines()
    return int(next(line.split()[1] for line in stat if line.startswith("usage_usec")))


def _neighbours(count: int, core: str) -> None:
    """Programs that never rest, on the loop's core and at Docker's ordinary weight."""
    for number in range(count):
        _docker(
            *("run", "-d", "--name", f"{NEIGHBOUR}-{number}", "--cpuset-cpus", core),
            *(IMAGE, "python3", "-c", "while True: pass"),
        )


def measure(
    venv: str, cpus: float, calls: int, seconds: int, *, core: str, neighbours: int, shares: int
) -> dict[str, Any]:
    ws, http = f"ws://{DOUBLES}:9000", f"http://{DOUBLES}:9000"
    env = {
        "WORKER_API_BASE_URL": http,
        "WORKER_API_TOKEN": "t" * 32,
        "MAX_CALLS": "1000",
        "HEARING_URL": f"{ws}/hearing",
        "SARVAM_SPEECH_URL": f"{ws}/sarvam-speech",
        "THINKING_URL": http,
    }
    _clear(neighbours)
    _start(DOUBLES, venv, "python -m voice_worker_tests.doubles 9000")
    flags = [part for key, value in env.items() for part in ("-e", f"{key}={value}")]
    if core:
        flags += ["--cpuset-cpus", core]
    _start(
        *(WORKER, venv, "python serve.py"),
        *("--cpus", str(cpus), "--cpu-shares", str(shares), *flags),
    )
    time.sleep(12)
    idle_mb = int(_read("/sys/fs/cgroup/memory.current")) / 1e6
    _neighbours(neighbours, core)
    run = f"r{int(time.time())}"
    phones = subprocess.Popen(
        [
            *("docker", "run", "--rm", "--network", NETWORK),
            *("-v", f"{venv}:/opt/venv:ro", "-v", f"{ROOT.as_posix()}:/app:ro"),
            *("-w", "/app/apps/voice-worker", "-e", "PYTHONDONTWRITEBYTECODE=1"),
            *("-e", "PYTHONPATH=/app/apps/voice-worker", "--hostname", RUN),
            *(IMAGE, "/opt/venv/bin/python", "/app/scripts/load_voice_worker.py", "--inside"),
            *("--calls", str(calls), "--seconds", str(seconds), "--run", run),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    # The middle of the run, with every call up and none hung up yet.
    time.sleep(15)
    began, used = time.monotonic(), _cpu_us()
    time.sleep(seconds - 20)
    cpu = (_cpu_us() - used) / 1e6 / (time.monotonic() - began)
    busy_mb = int(_read("/sys/fs/cgroup/memory.current")) / 1e6
    out, _ = phones.communicate()
    if phones.returncode:
        sys.exit("the phones failed")
    return {
        "cpus": cpus,
        "neighbours": neighbours,
        "shares": shares,
        "calls": calls,
        "cpu_used": round(cpu, 2),
        "memory_mb": round(busy_mb),
        "mb_per_call": round((busy_mb - idle_mb) / calls, 1),
        **json.loads(out.splitlines()[-1]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--cpus", default="1", help="CPU limits to try, comma separated")
    parser.add_argument("--calls", default="1,10,20,40", help="calls at once, comma separated")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--venv", default="calevate-ol-a-venv", help="docker volume with the loop")
    parser.add_argument("--core", default="", help="pin the loop to this CPU number")
    parser.add_argument("--neighbours", type=int, default=0, help="busy programs on that CPU")
    parser.add_argument("--shares", type=int, default=1024, help="the loop's CPU weight")
    parser.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--run", default="", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.inside:
        print(json.dumps(drive(int(args.calls), args.seconds, args.run)))
        return
    if args.neighbours and not args.core:
        parser.error("--neighbours needs --core")
    _docker("network", "create", NETWORK, check=False)
    try:
        for cpus in args.cpus.split(","):
            for calls in args.calls.split(","):
                row = measure(
                    *(args.venv, float(cpus), int(calls), args.seconds),
                    core=args.core,
                    neighbours=args.neighbours,
                    shares=args.shares,
                )
                print(json.dumps(row), flush=True)
    finally:
        _clear(args.neighbours)
        _docker("network", "rm", NETWORK, check=False)


if __name__ == "__main__":
    main()
