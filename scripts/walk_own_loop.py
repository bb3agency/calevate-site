"""Whole phone calls on our own call loop, through the running stack.

    python scripts/walk_own_loop.py                 start everything, walk every call, take it down
    python scripts/walk_own_loop.py --only inbound  one part of the walk (--list names them)
    python scripts/walk_own_loop.py --keep          leave the stack up; run again with --again

What runs is ours and real: Postgres, Redis, the object store, the API, voice-runtime, both
workers and two processes of `apps/voice-worker/serve.py`, each in its own container. What is a
stand-in is the world outside (`voice_worker_tests/outside.py`): Plivo, Exotel and the phones on
them, Sarvam, Gemini and Cartesia. They answer at their own host names behind a certificate only
these containers trust, on a network with no way out. So the code runs on its production
addresses, and nothing here can reach a real provider or cost anything.

The walk itself, and what it checks, is `tests/own_loop_walk.py`. Needs Docker; the first run
fills two volumes with the Python environments and takes a few minutes.
"""

from __future__ import annotations

import argparse
import base64
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UV = "ghcr.io/astral-sh/uv:python3.12-bookworm-slim"
NGINX = "nginx:mainline"
POSTGRES = "pgvector/pgvector:pg16"
REDIS = "redis:7-alpine"
STORE = "calevate-dev-minio"
#: Containers, network and volume of one walk are named after this, and only those are removed.
NAME = "calevate-walk"
TLS = f"{NAME}-tls"
DOMAIN = "calevate-walk.test"

_ENGINE = (ROOT / "packages/shared/src/calevate_shared/engine.py").read_text(encoding="utf-8")
#: Read from the one line allowed to spell it (`scripts/check_model_residency.py`).
GOOGLE = _ENGINE.split('_GOOGLE_OPENAI_COMPAT_SUFFIX: Final = "', 1)[1].split("/", 1)[0]
#: The providers' own names, answered by `outside.py`.
PROVIDERS = (
    "api.plivo.com",
    "api.in.exotel.com",
    "api.sarvam.ai",
    "api.cartesia.ai",
    GOOGLE,
)
OURS = {f"{name}.{DOMAIN}": name for name in ("api", "hooks", "voice")}

_CERTIFICATE = """
import datetime, sys
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
names, now = sys.argv[1:], datetime.datetime.now(datetime.UTC)
def made(subject, issuer, key, signer, *extensions):
    built = x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
    built = built.public_key(key.public_key()).serial_number(x509.random_serial_number())
    built = built.not_valid_before(now - datetime.timedelta(days=1))
    built = built.not_valid_after(now + datetime.timedelta(days=30))
    for extension, critical in extensions:
        built = built.add_extension(extension, critical)
    return built.sign(signer, hashes.SHA256())
def called(name):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
root, leaf = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
authority = called("calevate walk")
usage = x509.KeyUsage(True, False, False, False, False, True, True, False, False)
ca = made(authority, authority, root, root, (x509.BasicConstraints(True, 0), True), (usage, True),
          (x509.SubjectKeyIdentifier.from_public_key(root.public_key()), False))
cert = made(called(names[0]), authority, leaf, root,
            (x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), False),
            (x509.AuthorityKeyIdentifier.from_issuer_public_key(root.public_key()), False))
pem = serialization.Encoding.PEM
open("/tls/ca.pem", "wb").write(ca.public_bytes(pem))
open("/tls/cert.pem", "wb").write(cert.public_bytes(pem))
open("/tls/key.pem", "wb").write(leaf.private_bytes(
    pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
"""

_BUCKET = """
import boto3
from apps.api.core.settings import get_settings
cfg = get_settings()
from apps.workers.storage import _client
_client().create_bucket(Bucket=cfg.object_store_bucket)
"""

#: One database, migrated and seeded, then the world it is walked in.
_PREPARE = "alembic upgrade head && python -m scripts.seed && python -c '{bucket}'"


def _nginx_conf() -> str:
    """The way in, as on the server: TLS here, the loop's two processes behind one name and a call
    one of them refuses tried on the other (`infra/nginx/voice.conf.template`)."""
    proxied = (
        "proxy_http_version 1.1; proxy_set_header Host $host; "
        "proxy_set_header X-Forwarded-For $remote_addr; proxy_set_header X-Forwarded-Proto https; "
        "proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection $up; "
        "proxy_connect_timeout 2s; proxy_read_timeout 120s; proxy_buffering off; "
        "client_max_body_size 64m;"
    )
    tls = (
        "listen 443 ssl; ssl_certificate /tls/cert.pem; ssl_certificate_key /tls/key.pem; "
        "resolver 127.0.0.11 valid=1s;"
    )

    def server(names: str, target: str) -> str:
        # A variable, so a container that is down or was restarted is looked up again.
        return (
            f"server {{ {tls} server_name {names}; location / {{ set $to {target}; "
            f"proxy_pass http://$to; {proxied} }} }}\n"
        )

    return (
        "events {}\nhttp {\nmap $http_upgrade $up { default upgrade; '' close; }\n"
        "upstream loops { least_conn; zone loops 64k; resolver 127.0.0.11 valid=1s; "
        "server loop-a:8080 resolve max_fails=0; server loop-b:8080 resolve max_fails=0; }\n"
        + server(" ".join(PROVIDERS), "outside:9000")
        + server(f"api.{DOMAIN}", "api:8000")
        + server(f"hooks.{DOMAIN}", "voice-runtime:8100")
        + f"server {{ {tls} server_name voice.{DOMAIN}; location / {{ proxy_pass http://loops; "
        f"proxy_next_upstream error timeout http_403 http_503; {proxied} }} }}\n}}\n"
    )


def _stack_env() -> dict[str, str]:
    """A deployment with every key this engine needs, none of them real."""
    return {
        "APP_ENV": "local",
        "ENGINE": "pipecat",
        "DATABASE_URL": "postgresql+psycopg://calevate_app:calevate_app@postgres:5432/calevate",
        "ALEMBIC_DATABASE_URL": "postgresql+psycopg://calevate:calevate@postgres:5432/calevate",
        "REDIS_URL": "redis://redis:6379/0",
        "OBJECT_STORE_ENDPOINT": "http://store:9000",
        "OBJECT_STORE_BUCKET": "calevate-walk",
        "AWS_ACCESS_KEY_ID": "calevate",
        "AWS_SECRET_ACCESS_KEY": "calevate123",
        "AWS_DEFAULT_REGION": "us-east-1",
        "PLIVO_AUTH_ID": "MAWALK",
        "PLIVO_AUTH_TOKEN": "walk-plivo-token",
        "EXOTEL_ACCOUNT_SID": "walk1",
        "EXOTEL_API_KEY": "walk-exotel-key",
        "EXOTEL_API_TOKEN": "walk-exotel-token",
        "EXOTEL_FLOW_ID": "77",
        "SARVAM_VOICE_API_KEY": "walk-sarvam-voice",
        "SARVAM_API_KEY": "walk-sarvam",
        "VOICE_WORKER_API_TOKEN": "walk-loop-token-" + "w" * 24,
        "VOICE_WORKER_STREAM_URL": f"wss://voice.{DOMAIN}",
        "WEBHOOK_BASE_URL": f"https://hooks.{DOMAIN}",
        "ENGINE_ACTIONS_BASE_URL": f"https://api.{DOMAIN}",
        "PYTHONPATH": "/app",
    }


def _loop_env() -> dict[str, str]:
    return {
        "WORKER_API_BASE_URL": f"https://api.{DOMAIN}",
        "WORKER_API_TOKEN": _stack_env()["VOICE_WORKER_API_TOKEN"],
        "DRAIN_SECONDS": "60",
        # Few enough for the walk to fill one ("loop-full").
        "MAX_CALLS": "4",
        "PYTHONPATH": "/app/apps/voice-worker",
    }


def docker(*args: str, check: bool = True, stdin: str | None = None) -> str:
    done = subprocess.run(
        ["docker", *args], capture_output=True, text=True, encoding="utf-8", input=stdin
    )
    if check and done.returncode:
        sys.exit(f"docker {' '.join(args[:6])}\n{done.stdout}{done.stderr}")
    return done.stdout.strip()


def _flags(env: dict[str, str]) -> list[str]:
    return [part for key, value in env.items() for part in ("-e", f"{key}={value}")]


def _python(venv: str, env: dict[str, str], *, where: str = "/app") -> list[str]:
    """What every container of ours shares: this checkout, its environment, the certificate."""
    env = {
        "PATH": "/opt/venv/bin:/usr/local/bin:/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        "SSL_CERT_FILE": "/tls/ca.pem",
        **env,
    }
    return [
        *("--network", NAME, "-v", f"{venv}:/opt/venv:ro", "-v", f"{ROOT.as_posix()}:/app:ro"),
        *("-v", f"{TLS}:/tls:ro", "-w", where, *_flags(env)),
    ]


def start(name: str, *args: str) -> None:
    docker("run", "-d", "--name", f"{NAME}-{name}", "--network-alias", name, *args)


def until(what: str, *command: str, limit_s: int = 90) -> None:
    for _ in range(limit_s):
        if subprocess.run(["docker", *command], capture_output=True).returncode == 0:
            return
        time.sleep(1)
    sys.exit(f"{what} did not come up: docker logs {NAME}-{what}")


def environments(api: str, loop: str) -> None:
    """Fill the two volumes once. The walk's own network has no way out, so this one does."""
    for volume, where, command in (
        (api, "/app", "uv sync --frozen --all-packages"),
        (loop, "/app/apps/voice-worker", "uv sync --frozen"),
    ):
        here = ["run", "--rm", "-v", f"{volume}:/opt/venv"]
        python = ["test", "-x", "/opt/venv/bin/python"]
        if subprocess.run(["docker", *here, UV, *python], capture_output=True).returncode == 0:
            continue
        print(f"making the Python environment in the volume {volume}", flush=True)
        env = {"UV_PROJECT_ENVIRONMENT": "/opt/venv", "UV_LINK_MODE": "copy"}
        tree = ["-v", f"{ROOT.as_posix()}:/app", "-w", where]
        docker(*here, *tree, *_flags(env), UV, "sh", "-c", command)


def up(api_venv: str, loop_venv: str) -> None:
    environments(api_venv, loop_venv)
    if not docker("images", "-q", STORE):
        print("building the object store's image", flush=True)
        docker("compose", "-f", str(ROOT / "docker-compose.yml"), "build", "minio")
    docker("network", "create", "--internal", NAME)
    docker("volume", "create", TLS)
    names = [*OURS, *PROVIDERS]
    made = ["-v", f"{TLS}:/tls", "-v", f"{api_venv}:/opt/venv:ro", UV, "/opt/venv/bin/python"]
    docker("run", "--rm", *made, "-c", _CERTIFICATE, *names)

    account = {"POSTGRES_USER": "calevate", "POSTGRES_PASSWORD": "calevate"}
    data = ["--tmpfs", "/var/lib/postgresql/data", *_flags(account)]
    start("postgres", "--network", NAME, *data, POSTGRES)
    start("redis", "--network", NAME, REDIS, "redis-server", "--save", "")
    keys = {
        "MINIO_ROOT_USER": "calevate",
        "MINIO_ROOT_PASSWORD": "calevate123",
        # What we put is asked to be encrypted at rest, which this store refuses without a key.
        "MINIO_KMS_SECRET_KEY": "walk:" + base64.b64encode(b"w" * 32).decode(),
    }
    start("store", "--network", NAME, *_flags(keys), STORE, "server", "/data")
    until("postgres", "exec", f"{NAME}-postgres", "pg_isready", "-U", "calevate", "-h", "localhost")

    stack = _python(api_venv, _stack_env())
    print("migrating and seeding", flush=True)
    docker("run", "--rm", *stack, UV, "sh", "-ec", _PREPARE.format(bucket=_BUCKET))

    loop_code = "/app/apps/voice-worker"
    loop = _python(loop_venv, _loop_env(), where=loop_code)
    # Its Plivo signs the stream connections it opens with the account's token, as Plivo does.
    signs = ["-e", f"PLIVO_AUTH_TOKEN={_stack_env()['PLIVO_AUTH_TOKEN']}"]
    start("outside", *loop, *signs, UV, "python", "-m", "voice_worker_tests.outside", "9000")
    for name in ("loop-a", "loop-b"):
        start(name, "--stop-timeout", "120", *loop, UV, "python", "serve.py")
    start(
        "api", *stack, UV, *["uvicorn", "apps.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
    )
    runtime = "uvicorn main:app --app-dir=apps/voice-runtime --host 0.0.0.0 --port 8100"
    start("voice-runtime", *stack, UV, *runtime.split())
    start("workers", *stack, UV, "arq", "apps.workers.settings.WorkerSettings")
    start("workers-bulk", *stack, UV, "arq", "apps.workers.settings.BulkWorkerSettings")

    aliases = [part for name in names for part in ("--network-alias", name)]
    keep = ["run", "--rm", "-i", "-v", f"{TLS}:/tls", UV, "sh", "-c", "cat > /tls/front.conf"]
    docker(*keep, stdin=_nginx_conf())
    front = ["--network", NAME, *aliases, "-v", f"{TLS}:/tls:ro", NGINX]
    start("front", *front, "nginx", "-c", "/tls/front.conf", "-g", "daemon off;")
    for name, port, path in (
        ("api", 8000, "/healthz/live"),
        ("voice-runtime", 8100, "/healthz/live"),
        ("loop-a", 8080, "/healthz"),
        ("loop-b", 8080, "/healthz"),
    ):
        ask = f"import urllib.request as u; u.urlopen('http://127.0.0.1:{port}{path}', timeout=3)"
        until(name, "exec", f"{NAME}-{name}", "python", "-c", ask)
    # Plivo's requests are refused until the workers have kept its token for voice-runtime
    # (`reliability/carrier_signing.KEY`; this script runs on the host, without the app).
    kept = '[ "$(redis-cli exists calevate:carrier:plivo_signing)" = 1 ]'
    until("workers", "exec", f"{NAME}-redis", "sh", "-c", kept)


def down() -> None:
    held = docker("ps", "-aq", "--filter", f"name=^{NAME}-").split()
    if held:
        docker("rm", "-f", "-v", *held)
    docker("network", "rm", NAME, check=False)
    docker("volume", "rm", TLS, check=False)


def walk(api_venv: str, parts: list[str]) -> int:
    """Run the walk, doing for it what only the host can: `@docker stop api` on a line of its
    own is done, and answered on its input."""
    env = {**_stack_env(), "OUTSIDE": "http://outside:9000", "API": f"https://api.{DOMAIN}"}
    driver = [UV, "python", "-m", "tests.own_loop_walk", *parts]
    running = subprocess.Popen(
        ["docker", "run", "--rm", "-i", *_python(api_venv, env), *driver],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    assert running.stdin is not None and running.stdout is not None
    for line in running.stdout:
        if line.startswith("@docker "):
            *act, name = line.split()[1:]
            docker(*act, f"{NAME}-{name}")
            running.stdin.write("done\n")
            running.stdin.flush()
        else:
            print(line, end="", flush=True)
    return running.wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--only", default="", help="parts of the walk, comma separated")
    parser.add_argument("--list", action="store_true", help="name the parts and stop")
    parser.add_argument("--keep", action="store_true", help="leave the stack up afterwards")
    parser.add_argument("--again", action="store_true", help="walk on the stack left up")
    parser.add_argument("--down", action="store_true", help="take the stack down and stop")
    parser.add_argument("--api-venv", default=f"{NAME}-api-venv", help="Docker volume")
    parser.add_argument("--loop-venv", default=f"{NAME}-loop-venv", help="Docker volume")
    args = parser.parse_args()
    if args.down:
        down()
        return
    if args.list:
        environments(args.api_venv, args.loop_venv)
        made = ["-v", f"{args.api_venv}:/opt/venv:ro", "-v", f"{ROOT.as_posix()}:/app:ro"]
        env = _flags({**_stack_env(), "OUTSIDE": "", "API": ""})
        ask = ["/opt/venv/bin/python", "-m", "tests.own_loop_walk", "--list"]
        print(docker("run", "--rm", *made, "-w", "/app", *env, UV, *ask))
        return
    if not args.again:
        down()
        up(args.api_venv, args.loop_venv)
    failed = 1
    try:
        failed = walk(args.api_venv, [part for part in args.only.split(",") if part])
    finally:
        if args.keep or args.again:
            print(f"left up: docker logs {NAME}-api and the rest; --down removes it")
        else:
            down()
    sys.exit(failed)


if __name__ == "__main__":
    main()
