"""Whole phone calls on Bolna, through the running stack.

    python scripts/walk_bolna.py                 start everything, walk every part, take it down
    python scripts/walk_bolna.py --only outbound one part of the walk (--list names them)
    python scripts/walk_bolna.py --keep          leave the stack up; run again with --again

What runs is ours and real: Postgres, Redis, the object store, the API, voice-runtime and both
workers, each in its own container. Bolna is `tests/engine_subjects/bolna_stand.py`, which
refuses anything Bolna's own reference does not describe and answers at Bolna's own host names,
behind a certificate only these containers trust. The stand-in's address is one Bolna sends its
call events from, so the receiver's address check is the production one. Neither network has a
way out, so nothing here can reach a real provider or cost anything.

The walk itself, and what it checks, is `tests/bolna_walk.py`. Needs Docker; the first run fills
a volume with the Python environment and takes a few minutes.
"""

from __future__ import annotations

import argparse
import base64
import re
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
#: Containers, networks and volume of one walk are named after this, and only those are removed.
NAME = "calevate-bolna-walk"
#: Our own machines, and the world. The front is on both, as on the server.
INSIDE, OUTSIDE = f"{NAME}-inside", f"{NAME}-outside"
#: A range holding an address Bolna's call events come from (the default of the setting
#: `bolna_webhook_source_ips`), and public, which a recording's address must be.
WORLD_RANGE, BOLNA_ADDRESS = "13.203.39.0/24", "13.203.39.153"
TLS = f"{NAME}-tls"
DOMAIN = "calevate-walk.test"


def _google_host() -> str:
    """Where our model is asked, from the one line allowed to name it
    (`scripts/check_model_residency.py`). Read as text: this script runs without our packages."""
    source = ROOT / "packages/shared/src/calevate_shared/engine.py"
    held = re.search(
        r'^_GOOGLE_OPENAI_COMPAT_SUFFIX: Final = "([^/"]+)/', source.read_text("utf-8"), re.M
    )
    assert held, "the shared package no longer names Google's host where this reads it"
    return held.group(1)


PROVIDERS = (
    "api.bolna.ai",
    "bolna-recordings-india.s3.ap-south-1.amazonaws.com",
    "api.sarvam.ai",
    "api.cartesia.ai",
    _google_host(),
)
OURS = (f"api.{DOMAIN}", f"hooks.{DOMAIN}")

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
cert = made(called("walk"), authority, leaf, root,
            (x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), False),
            (x509.AuthorityKeyIdentifier.from_issuer_public_key(root.public_key()), False))
pem = serialization.Encoding.PEM
open("/tls/ca.pem", "wb").write(ca.public_bytes(pem))
open("/tls/cert.pem", "wb").write(cert.public_bytes(pem))
open("/tls/key.pem", "wb").write(leaf.private_bytes(
    pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
# The guarded outbound client reads no SSL_CERT_FILE, only certifi's list.
open("/tls/sitecustomize.py", "w").write(
    'import certifi; certifi.where = lambda: "/tls/ca.pem"')
"""

_BUCKET = """
from apps.api.core.settings import get_settings
from apps.workers.storage import _client
_client().create_bucket(Bucket=get_settings().object_store_bucket)
"""

_PREPARE = "alembic upgrade head && python -m scripts.seed && python -c '{bucket}'"


def _nginx_conf() -> str:
    # The headers the server's own nginx sends, so a caller's address is proved the same way.
    proxied = (ROOT / "infra/nginx/snippets/calevate-proxy.conf").read_text(encoding="utf-8")
    proxied += "proxy_connect_timeout 5s; proxy_read_timeout 120s; client_max_body_size 64m;"

    def server(names: str, target: str) -> str:
        # A variable, so a container that is down or was restarted is looked up again.
        return (
            "server { listen 443 ssl; ssl_certificate /tls/cert.pem; "
            "ssl_certificate_key /tls/key.pem; resolver 127.0.0.11 valid=1s; "
            f"server_name {names}; location / {{ set $to {target}; "
            f"proxy_pass http://$to; {proxied} }} }}\n"
        )

    return (
        "events {}\nhttp { server_names_hash_bucket_size 128;\n"
        + server(" ".join(PROVIDERS), "bolna:9000")
        + server(OURS[0], "api:8000")
        + server(OURS[1], "voice-runtime:8100")
        + "}\n"
    )


def _stack_env() -> dict[str, str]:
    """A deployment with every key this engine needs, none of them real."""
    return {
        "APP_ENV": "local",
        "ENGINE": "bolna",
        "DATABASE_URL": "postgresql+psycopg://calevate_app:calevate_app@postgres:5432/calevate",
        "ALEMBIC_DATABASE_URL": "postgresql+psycopg://calevate:calevate@postgres:5432/calevate",
        "REDIS_URL": "redis://redis:6379/0",
        "OBJECT_STORE_ENDPOINT": "http://store:9000",
        "OBJECT_STORE_BUCKET": "calevate-walk",
        "AWS_ACCESS_KEY_ID": "calevate",
        "AWS_SECRET_ACCESS_KEY": "calevate123",
        "AWS_DEFAULT_REGION": "us-east-1",
        "SARVAM_API_KEY": "walk-sarvam",
        "WEBHOOK_BASE_URL": f"https://{OURS[1]}",
        "ENGINE_ACTIONS_BASE_URL": f"https://{OURS[0]}",
        # What the search and purchase of numbers ask for: a licensed operator's permission.
        "NUMBER_RESALE_AUTHORIZATION": "walk",
        "PYTHONPATH": "/app:/tls",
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


def _python(venv: str) -> list[str]:
    """What every container of ours shares: this checkout, its environment, the certificate."""
    env = {
        "PATH": "/opt/venv/bin:/usr/local/bin:/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        "SSL_CERT_FILE": "/tls/ca.pem",
        **_stack_env(),
    }
    return [
        *("-v", f"{venv}:/opt/venv:ro", "-v", f"{ROOT.as_posix()}:/app:ro"),
        *("-v", f"{TLS}:/tls:ro", "-w", "/app", *_flags(env)),
    ]


def start(name: str, *args: str, world: list[str] | None = None, inside: bool = True) -> None:
    """One container on our own network, on the world's, or on both."""
    home = ["--network", INSIDE, "--network-alias", name] if inside else []
    if not inside:
        home = ["--network", OUTSIDE, "--network-alias", name, *(world or [])]
    docker("create", "--name", f"{NAME}-{name}", *home, *args)
    if inside and world is not None:
        docker("network", "connect", *world, OUTSIDE, f"{NAME}-{name}")
    docker("start", f"{NAME}-{name}")


def until(what: str, *command: str, limit_s: int = 90) -> None:
    for _ in range(limit_s):
        if subprocess.run(["docker", *command], capture_output=True).returncode == 0:
            return
        time.sleep(1)
    sys.exit(f"{what} did not come up: docker logs {NAME}-{what}")


def environment(venv: str) -> None:
    """Fill the volume once. The walk's own networks have no way out, so this one does."""
    here = ["run", "--rm", "-v", f"{venv}:/opt/venv"]
    python = ["test", "-x", "/opt/venv/bin/python"]
    if subprocess.run(["docker", *here, UV, *python], capture_output=True).returncode == 0:
        return
    print(f"making the Python environment in the volume {venv}", flush=True)
    env = {"UV_PROJECT_ENVIRONMENT": "/opt/venv", "UV_LINK_MODE": "copy"}
    tree = ["-v", f"{ROOT.as_posix()}:/app", "-w", "/app"]
    docker(*here, *tree, *_flags(env), UV, "sh", "-c", "uv sync --frozen --all-packages")


def up(venv: str) -> None:
    environment(venv)
    if not docker("images", "-q", STORE):
        print("building the object store's image", flush=True)
        docker("compose", "-f", str(ROOT / "docker-compose.yml"), "build", "minio")
    docker("network", "create", "--internal", INSIDE)
    docker("network", "create", "--internal", "--subnet", WORLD_RANGE, OUTSIDE)
    docker("volume", "create", TLS)
    made = ["-v", f"{TLS}:/tls", "-v", f"{venv}:/opt/venv:ro", UV, "/opt/venv/bin/python"]
    docker("run", "--rm", *made, "-c", _CERTIFICATE, *OURS, *PROVIDERS)

    account = {"POSTGRES_USER": "calevate", "POSTGRES_PASSWORD": "calevate"}
    start("postgres", "--tmpfs", "/var/lib/postgresql/data", *_flags(account), POSTGRES)
    start("redis", REDIS, "redis-server", "--save", "")
    keys = {
        "MINIO_ROOT_USER": "calevate",
        "MINIO_ROOT_PASSWORD": "calevate123",
        # What we put is asked to be encrypted at rest, which this store refuses without a key.
        "MINIO_KMS_SECRET_KEY": "walk:" + base64.b64encode(b"w" * 32).decode(),
    }
    start("store", *_flags(keys), STORE, "server", "/data")
    until("postgres", "exec", f"{NAME}-postgres", "pg_isready", "-U", "calevate", "-h", "localhost")

    stack = _python(venv)
    print("migrating and seeding", flush=True)
    prepare = _PREPARE.format(bucket=_BUCKET)
    docker("run", "--rm", "--network", INSIDE, *stack, UV, "sh", "-ec", prepare)

    stand = [*stack, UV, "python", "-m", "tests.engine_subjects.bolna_stand"]
    start("bolna", *stand, world=["--ip", BOLNA_ADDRESS], inside=False)
    keep = ["run", "--rm", "-i", "-v", f"{TLS}:/tls", UV, "sh", "-c", "cat > /tls/front.conf"]
    docker(*keep, stdin=_nginx_conf())
    names = [part for name in (*OURS, *PROVIDERS) for part in ("--alias", name)]
    nginx = ["-v", f"{TLS}:/tls:ro", NGINX, "nginx", "-c", "/tls/front.conf"]
    start("front", *nginx, "-g", "daemon off;", world=names)

    # The API and the workers ask providers, so they are on the world's network too.
    api = "uvicorn apps.api.main:app --host 0.0.0.0 --port 8000"
    start("api", *stack, UV, *api.split(), world=[])
    runtime = "uvicorn main:app --app-dir=apps/voice-runtime --host 0.0.0.0 --port 8100"
    start("voice-runtime", *stack, UV, *runtime.split())
    for name, which in (("workers", "WorkerSettings"), ("workers-bulk", "BulkWorkerSettings")):
        start(name, *stack, UV, "arq", f"apps.workers.settings.{which}", world=[])
    for name, port in (("api", 8000), ("voice-runtime", 8100)):
        ask = f"import urllib.request as u; u.urlopen('http://127.0.0.1:{port}/healthz/live')"
        until(name, "exec", f"{NAME}-{name}", "python", "-c", ask)


def down() -> None:
    held = docker("ps", "-aq", "--filter", f"name=^{NAME}-").split()
    if held:
        docker("rm", "-f", "-v", *held)
    docker("network", "rm", INSIDE, OUTSIDE, check=False)
    docker("volume", "rm", TLS, check=False)


def walk(venv: str, parts: list[str]) -> int:
    """Run the walk, doing for it what only the host can: `@docker stop workers` on a line of
    its own is done, and answered on its input."""
    driver = f"{NAME}-driver"
    # Left behind by a walk that was interrupted.
    docker("rm", "-f", driver, check=False)
    made = ["create", "-i", "--rm", "--name", driver, "--network", INSIDE, *_python(venv)]
    docker(*made, UV, "python", "-m", "tests.bolna_walk", *parts)
    docker("network", "connect", OUTSIDE, driver)
    running = subprocess.Popen(
        ["docker", "start", "-a", "-i", driver],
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
    # A Windows console is not UTF-8, and what people say on these calls is in Telugu.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--only", default="", help="parts of the walk, comma separated")
    parser.add_argument("--list", action="store_true", help="name the parts and stop")
    parser.add_argument("--keep", action="store_true", help="leave the stack up afterwards")
    parser.add_argument("--again", action="store_true", help="walk on the stack left up")
    parser.add_argument("--down", action="store_true", help="take the stack down and stop")
    parser.add_argument("--venv", default="calevate-walk-api-venv", help="Docker volume")
    args = parser.parse_args()
    if args.down:
        down()
        return
    if args.list:
        environment(args.venv)
        made = ["-v", f"{args.venv}:/opt/venv:ro", "-v", f"{ROOT.as_posix()}:/app:ro"]
        ask = ["/opt/venv/bin/python", "-m", "tests.bolna_walk", "--list"]
        print(docker("run", "--rm", *made, "-w", "/app", *_flags(_stack_env()), UV, *ask))
        return
    if not args.again:
        down()
        up(args.venv)
    failed = 1
    try:
        failed = walk(args.venv, [part for part in args.only.split(",") if part])
    finally:
        if args.keep or args.again:
            print(f"left up: docker logs {NAME}-api and the rest; --down removes it")
        else:
            down()
    sys.exit(failed)


if __name__ == "__main__":
    main()
