# WHYB Voice — VPS Deployment & CI/CD Blueprint

Version 1.0 · July 2026. Adapted from the battle-tested raghava-organics playbook
(`D:\Agency\Clients\raghava-organics\raghava-organics-site\backend\docs\` — canonical:
CLIENT_VPS_SETUP_GUIDE, CLOUDFLARE_SHARED_VPS_DEPLOYMENT_GUIDE, MASTER_DEPLOYMENT_PLAYBOOK,
HARDENING_HISTORY). **Names on the production host:** this document uses the WHYB Voice names
(`/var/www/whyb`, the `whyb` account, `whyb-*` units), which the host carries since
`runbooks/whyb-cutover.md` was run on 18 Dec 2026 (D-1127); that runbook's last section records
what the run left and where it differed. Where this doc says "raghava-proven" it means: running in production,
with the failure modes already found and fixed there. Decisions D-25…D-27 in ROADMAP §6.

## 0. Hosting decision (D-25 for the scope, D-180 for the provider and region)

The whybvoice.com site is NOT in the live-call path — when this was decided the rented
engine (Bolna, D-31) hosted the entire voice pipeline. Production calls now run on our own call
loop with Plivo (D-1125), and placed on a server that loop IS the call path: where it belongs is §4e
(D-1097), on this host or on Pipecat Cloud, and either way in India, because Plivo refuses a call whose
audio ends elsewhere (`runbooks/carriers.md`). Bolna, the backup engine, hosts its calls off this host.
So the site stack (web, api, workers, webhook receiver) needs only a **general-purpose VPS; India
co-location is NOT REQUIRED for it.**

**The host is nevertheless an Indian one: a Hostinger India VPS (D-180).** Read the two
sentences together, because they are not in tension and the difference matters when
somebody quotes one of them: co-location is not a *requirement* of this stack, and the
founder bought it anyway. What that buys is one leg of the residency question and not the
question — the R2 buckets are hinted `apac`, i.e. deliberately placed in Asia-Pacific and
deliberately NOT in India, because R2 has no India jurisdiction to place them in (D-450;
`AWS_REGION=auto` is the signature scope and says nothing about placement). Bolna, when it
hosts a call as the backup engine, runs it on servers in the United States once any key of ours is connected
(`bolna-findings/snapshots/2026-12-02/pages/docs/enterprise/indian-server-configuration.md`;
whether an Indian number may be carried that way is OPERATIONS §2 gate E-8), and the language
legs are not India-resident either: the dashboard and in-call model is our Gemini key (D-899),
Sarvam permits processing outside India, and Resend and Sentry are operated outside India. So **an Indian host does not make the data plane India-resident and nothing
here may claim it does** (D-180, LEGAL-SURFACE F-1).

Everything below that reasons from a EUROPEAN VPS — chiefly the ~150 ms worked example in
the amendment — was an argument about the host D-25 assumed, not about the one being
rented. The in-call carve-out it reaches survives on its own merits; the latency figure
does not, and is left in place struck rather than silently re-numbered, because a number
nobody re-measured is worth less than the record that it went stale.

The India-latency requirement survives in one place: **any in-call-path service**.
With D-28 (RAG/memory = managed API service), the likely M3 shape is the engine calling
the provider directly — putting NOTHING of ours in the call path.

> ⚠ **AMENDED (Aug 2026, after D-38 + SURFACES §2b).** "Nothing to co-locate" no longer
> holds unconditionally. **In-call actions put our endpoint in the audio path**: when the
> agent books a slot, sends a WhatsApp mid-call, or hits a custom API, the *engine* calls
> *us* while the caller waits. ~~A Hetzner-class European VPS answering a Bolna-India call
> adds ~150ms each way — enough to blow an in-call tool budget on its own, before our
> handler does any work.~~ **Struck by D-180**: the host is in India, so this particular
> figure is measuring a machine nobody is renting. The CONCLUSION below survives without
> it, on a different and weaker argument — an in-call endpoint's budget is 100ms total
> (CLAUDE.md), so it wants to be near the engine whatever the baseline is, and "near" is
> now a question to answer by measurement rather than one this paragraph already answered.
>
> Consequence, decided here so it is not discovered late: **the moment we ship the first
> in-call action, that endpoint (and only that endpoint) moves to an India-region host** —
> the same carve-out already reserved for the M3 RAG endpoint. It is a `voice-runtime`
> concern, which is why `hooks.whybvoice.com` already has its own subdomain and its own
> relocation story (§1). The site stack does not move.
>
> **In-call actions have shipped**, on the api (`/v1/worker/engine-actions/**`), and the host is in
> India, so nothing had to move. **Measure before relocating** (D-39: measure
> latency before optimising it) — but budget for the move rather than assuming it away.

Db: **host PostgreSQL 16 on the VPS** (D-26, raghava-proven; managed PG rejected for now).
Edge: **Cloudflare proxied (orange), Full (strict)** (D-27).

## 1. Target topology

One dedicated VPS (do not share with client production sites — isolation), **Ubuntu 24.04
LTS** (D-472). Sizing is §2b — the STARTER is 1 vCPU / 4 GB and scales up in place.

> **Production is Ubuntu 26.04.1 LTS** (Hostinger srv1929611, upgraded in place from 24.04
> before 7 Oct 2026; confirmed by `lsb_release -ds` on 29 Oct 2026). Two consequences of the
> upgrade the reasons below do not cover: 26.04 ships **no `python3.12`**, so the backup
> relay's venv runs a uv-installed 3.12 in `/opt/whyb-python` (§2, D-188 note); and on
> 7 Oct 2026 the host PostgreSQL 16 was the 24.04 package with no 26.04 candidate, so it
> received **no security updates** — moving it to the PGDG apt repository is a planned
> maintenance (not re-checked since).
> A new host should still be built on 24.04 for the reasons below.

> **Why 24.04 and not 22.04**, which this line used to say. Three reasons, in the order
> they would cost. **(1) Python.** `requires-python = ">=3.12,<3.13"`; 24.04 ships 3.12,
> 22.04 ships 3.10. §2's "Python is NOT needed on the host" is false — D-188 found
> `scripts/backup/app-python.sh` and `scripts/bootstrap_admin.py` both need it, and the
> backup script DELIBERATELY refuses to fall back to a system interpreter without the
> app's venv. On 22.04 that venv needs a non-default interpreter before backups can alarm.
> **(2) The restore drill only ever ran on 24.04.** Every `docs/evidence/restore-drill-*`
> preflight records `postgres 16.13 (Ubuntu 16.13-0ubuntu0.24.04.1)` — the disaster-recovery
> path, the one thing that must work on the worst day, has been exercised on that archive
> and no other. **(3) nginx is NOT a reason either way**, and it is worth saying so: the
> config needs `http2 on;` (1.25.1+), 22.04 ships 1.18 and 24.04 ships 1.24, so BOTH are
> below the floor and the nginx.org repository is required on either — `preflight_plan`
> refuses below `NGINX_MIN_VERSION` before anything is built.


```
Cloudflare (proxied, Full strict, origin locked)
   │
nginx (host) ── admin.whybvoice.com ─┐
   │            app.whybvoice.com  ──┼──▶ web (Next.js, pm2, :3000)
   │            api.whybvoice.com ───▶ api container (:8000)
   │            hooks.whybvoice.com ─▶ voice-runtime container (:8100)
   │
Docker Compose (project: whyb): api · voice-runtime · workers · workers-bulk · redis
Host: PostgreSQL 16 · pm2 (web) · certbot · GitHub Actions runner
           (with the pgvector EXTENSION — required since D-502, not contingency: two
            migrations refuse without it. `apt install postgresql-16-pgvector`, then
            `CREATE EXTENSION vector` as a superuser in the app database.)
Object storage: Cloudflare R2 (recordings, raw payloads, exports) — location hint `apac`;
                main bucket `calevate-call-recordings` (in use, read off the VPS 28 Oct 2026)
```

- Python services (api, voice-runtime, workers, workers-bulk) run in Compose — one image, four
  services. Redis in Compose with **no published host ports** (raghava rule).
- Postgres on the host; containers reach it via `host.docker.internal`
  (`extra_hosts: host.docker.internal:host-gateway`); Redis by service name.
- web runs under pm2 (`whyb-web`), not Docker (raghava-proven; `next build` peaks
  >2GB — the VPS needs ≥4GB RAM + 2GB swap or the runner gets OOM-killed mid-build).
- `hooks.whybvoice.com` is voice-runtime's public face for engine webhooks +
  (later) in-call tool endpoints. Separate subdomain so its nginx location policy
  (never maintenance-gated, always reachable) and its M3 relocation are clean.

## 2. VPS baseline (once per VPS — raghava §2 verbatim)

Packages: Docker Engine + Compose plugin (v2.24+ for `!reset`), **nginx ≥1.25.1**, certbot,
PostgreSQL 16 **with pgvector, which is no longer optional** — migration `dc1aaeeeff02` does
`CREATE EXTENSION vector` and REFUSES with the statement to run if the role may not (the extension
is not `trusted`, so it needs a superuser once per database). Node 22 **plus pnpm via corepack**
(for web builds + pm2; see §7a — prefer building in CI), ~~Python is NOT needed on the
host (api/workers run containerized; builds happen in Docker)~~ — **struck by D-188, see
below**, jq, `systemd-timesyncd`
(webhook ±5-min skew checks depend on it).

> **pm2's log directory is a host prerequisite and nothing creates it.**
> `apps/web/ecosystem.config.cjs` writes `/var/log/whyb/web-out.log` and
> `web-error.log`; that path needs root, the deploy account has none, and pm2's own
> "Creating folder" attempt fails. It cost a full deploy — the web step is the LAST one,
> so migrations had run and all three containers had been swapped before it failed. Once,
> as root:
>
> ```sh
> sudo install -d -o whyb -g whyb -m 0755 /var/log/whyb
> ```
>
> `preflight_plan` now checks it when `web` is in the plan, by reading the path out of the
> ecosystem file and attempting an actual write — so the refusal comes before the build
> rather than after the swap.

> **NODE ITSELF IS NOT ON THIS LIST BY ACCIDENT — IT WAS NEVER INSTALLED, AND THE FIRST
> DEPLOY FOUND OUT.** `scripts/vps-deploy.sh --all` aborted at `preflight (plan-scoped)`
> with "pnpm is not installed", and the real cause was one level down: no `node`, so no
> `corepack`, so no `pnpm`. Install it from nodejs.org's own tarball and CHECK THE
> CHECKSUM — not `apt install nodejs` (Ubuntu 24.04 ships a Node too old for this repo),
> and not a `curl | bash` from a third-party apt repo:
>
> ```sh
> V=v22.23.2   # LTS "Jod", released 2026-07-28
> cd /tmp && curl -fLO "https://nodejs.org/dist/$V/node-$V-linux-x64.tar.xz"
> curl -fsSL "https://nodejs.org/dist/$V/SHASUMS256.txt" | grep "node-$V-linux-x64.tar.xz" | sha256sum -c -
> sudo tar -xJf "node-$V-linux-x64.tar.xz" -C /opt && sudo ln -sfn "/opt/node-$V-linux-x64" /opt/node22
> for b in node npm npx corepack; do sudo ln -sfn "/opt/node22/bin/$b" "/usr/local/bin/$b"; done
> ```
>
> The `sha256sum -c` is what makes this different from `curl | bash`: it proves the bytes
> match what nodejs.org publishes alongside the release. It does NOT prove nodejs.org was
> not itself compromised — for that, verify `SHASUMS256.txt.asc` against a Node release
> key. Worth doing; not a substitute for the line above, which catches the far likelier
> case of a truncated or MITM'd download.
>
> **pm2 is pinned too, and NOT to `latest`.** `npm i -g pm2` on the day this was written
> would have installed 7.0.4, published **one day** earlier — the exact window
> `minimumReleaseAge` quarantines every other dependency in this tree for. A global
> install sits outside that policy, so the discipline has to be manual:
> `sudo npm i -g pm2@7.0.3` (released 2026-06-29). Then
> `sudo env PATH=$PATH:/usr/local/bin pm2 startup systemd -u whyb --hp /home/whyb`
> so a reboot resurrects the saved list.

> **pnpm is installed with corepack, never `npm i -g pnpm`.** Node 22 ships corepack, and
> the root `package.json` pins `packageManager` to an exact version WITH its sha512 — so
> `corepack enable && corepack prepare --activate` in the checkout installs that exact
> tarball and verifies it. A global `npm i -g pnpm` pulls whatever the registry serves
> that minute, which makes the tool that resolves every other dependency the one unpinned
> dependency in the tree (hard rule 9). `.github/workflows/ci.yml` deliberately passes NO
> `version:` to `pnpm/action-setup` for the same reason: it reads the same pin, so the
> VPS and CI build with the same bytes.

> **"Python is NOT needed on the host" is false, and believing it costs backup alerting
> (D-188).** It is true of the three SERVICES — api, voice-runtime and workers all run
> from the image, and migrations run from it too (`compose --profile migrate`), which is
> the property §4a wants and which nothing here weakens. It is false of the host-side
> tooling this repository also ships, and there are two kinds:
>
> * **`scripts/backup/app-python.sh`**, sourced by `alert-to-app.sh` and `heartbeat.sh`.
>   It resolves `${WHYB_PYTHON:-$ROOT/.venv/bin/python}` and, finding nothing,
>   exits `78` with `app-python: no interpreter at …`. `notify.sh` DEFAULTS its sink to
>   `alert-to-app.sh`, so on a host built to the struck sentence **every backup alarm —
>   a failed base backup, a stalled WAL archive, the 15-minute health check — reaches
>   journald and nobody else.** The mechanism is not broken; it is uninstalled, and it
>   fails loudly into a log no one is tailing at 4am.
> * **`scripts/bootstrap_admin.py`**, whose §7a invocation is written as
>   `uv run python -m scripts.bootstrap_admin`. There is no `uv` and no venv on a host
>   built to §2, so as written it cannot run — **and it is the only way to create the
>   first administrator**. Prefer the container form, which needs nothing on the host and
>   is the same shape the deploy already uses for `scripts.seed`:
>
>   ```sh
>   docker compose -p whyb -f compose.prod.yml run --rm --no-deps \
>     --entrypoint python api -m scripts.bootstrap_admin --email you@example.com --role superadmin
>   ```
>
> So: **the host needs Python 3.12 and `uv sync --all-packages` in the deploy root IF the
> backup alert relay is to reach anybody** — which OPERATIONS §8's "backups verified"
> requires — and otherwise does not. `runbooks/first-deploy.md` states it as a step rather
> than leaving it to be discovered. **The interpreter lives in `/opt/whyb-python`**
> (`UV_PYTHON_INSTALL_DIR` in the `whyb` profile, then `uv python install 3.12` and
> `uv sync --frozen --all-packages`): the host's Ubuntu 26.04 ships no `python3.12`, and uv's
> default location under `/home/whyb/.local` is one `postgres` cannot enter, so the relay
> exits 78 (found on production, 29 Oct 2026; `runbooks/backup-setup-vps.md` Phase 2). The alternative (a container-based relay) is rejected
> for now and named rather than assumed away: `alert-to-app.sh` runs on the DATABASE host
> as the `postgres` user, deliberately outside the compose project, and giving that user
> docker socket access to send an email would be a privilege trade far worse than the
> problem.

> **The nginx floor is 1.25.1 and it is not a preference — it was ≥1.24 here and both
> documented baselines were versions this config cannot load (D-188).**
> `infra/nginx/whyb.conf.template` uses the standalone `http2 on;` directive in all
> four TLS server blocks. That directive **appeared in nginx 1.25.1**, replacing the
> `listen ... http2` parameter deprecated in the same release. An older binary does not
> warn and does not ignore it: `nginx -t` answers `unknown directive "http2"` and **no
> server block loads at all** — the whole edge, not one vhost. Measured, not read:
> nginx/1.24.0 fails at that line, and the identical rendered set is `test is successful`
> on nginx/1.27. **Ubuntu 22.04 ships 1.18 and 24.04 ships 1.24**, so §1's "Ubuntu 22.04"
> plus a stock `apt install nginx` produced a host that could never serve the site. A
> stock VPS therefore needs the nginx.org mainline/stable repository, and that is now the
> first thing §9 step 5 checks. `scripts/vps-deploy.sh::preflight_plan` refuses below
> `NGINX_MIN_VERSION` before anything is built, migrated or swapped. **The template is
> right and must not be "fixed" backwards** to `listen 443 ssl http2` — that spelling is
> deprecated and warns on every reload, including the ones logrotate and certbot trigger.

Hardening (all raghava-proven): non-root deploy user in `docker` group; SSH
`PermitRootLogin no` + `PasswordAuthentication no`; ufw inbound 22/80/443 only;
fail2ban; unattended-upgrades; 2GB swap in `/etc/fstab`; `pm2 startup` once;
`systemctl disable --now redis-server` (Redis lives in Compose only); remove stock
nginx `sites-enabled/default` and install the `000-default.conf` pattern (§5); **the
sudoers policy and the root-owned scripts it names** (`infra/privileged/`, §11) — the deploy
account gets exactly one grant and it takes no arguments; **the daily hygiene timer**
(`infra/hygiene/`, §7) and the journald cap that goes with it.

> **ufw does not contain Docker, and the list above reads as though it does.** Docker
> writes its published-port rules into `nat`/`FORWARD`, which is upstream of the `INPUT`
> chain ufw filters, so **any container `ports:` mapping is reachable from the internet
> regardless of "inbound 22/80/443 only"**. That is why `compose.prod.yml` publishes redis
> nowhere and binds api/voice-runtime to `127.0.0.1:` explicitly rather than relying on the
> firewall, and why the dev `docker-compose.yml` — which publishes Postgres, redis and
> MinIO on all interfaces with committed passwords — declares its own compose project name
> (`whyb-dev`) and is refused by `preflight()` if that name goes missing. Treat every
> `ports:` line as a hole in the firewall, because it is one.

Directory layout: `/var/www/whyb/` = monorepo git root (our apps/ layout inside),
`/var/www/whyb/storage/` for any local artifacts. Ports: web 3000, api 8000,
voice-runtime 8100 (container-internal = host, single-tenant VPS so no slot offsets).

## 2a. Process count and connection budget (D-55 — the ack budget is a SIZING rule)

Hard rule 3's `ack < 500ms` is not a property of the handler alone. The handler's cost
is pinned and small (3 database statements + 2 Redis ops per delivery,
`tests/voice_runtime_ack_budget_test.py`); what breaches the budget is **how many
deliveries share one event loop**. Measured, not assumed (methodology and full numbers
in D-55):

> A voice-runtime process is CPU-saturated on ONE core from about 8 concurrent
> deliveries upward — ~3.5ms of CPU per delivery, spread across psycopg, SQLAlchemy,
> Starlette, redis-py and asyncio with no single hotspot. So it behaves as a single
> server queue and latency follows Little's Law:
>
>     ack_p50  ≈  in-flight deliveries  ÷  acks-per-second per process

On the measurement host (4 vCPU, Postgres on the same box, uvicorn + uvloop, one
worker) that rate was **≈250 acks/s per process**, and the measured latencies fit:

| in flight | 25 | 50 | 100 | 150 |
|---|---|---|---|---|
| measured ack p50 | 63–85ms | 168–186ms | 275–422ms | 531–589ms |

**The rule.** Let `T` = acks/s for ONE process on the target host. Then

    max in-flight per process for a 500ms ack  =  0.5 x T        (≈125 at T=250)
    processes needed                           =  peak in-flight ÷ (0.5 x T)
    plan at half that ceiling                  →  processes = peak ÷ (0.25 x T)

D-32 records Bolna at **100 concurrent on Pilots and 250+ in production** — one
campaign's calls hanging up together is exactly a burst of in-flight deliveries. (The 100
is a plan claim from their marketing pricing page; their documentation publishes 2
concurrent on free and "Starts at 10" on paid, `bolna-findings/mirror/pages/pricing/outbound-calling-concurrency.md:15,19`,
and the account's real number is on `GET /user/me`. The sizing below stands on the 250+
production datapoints, which are the conservative half.) So:

| environment | peak in flight | processes | why |
|---|---|---|---|
| staging / pilot | 100 | **2** | one process meets 500ms only at p50 with no headroom |
| production | 250 | **4** | 62 in flight each → ~250ms p50, half the budget spent |

Run it as `uvicorn main:app --app-dir apps/voice-runtime --workers N`. **Never more
workers than vCPU** — each one saturates a core, so oversubscribing trades throughput
for context switching. 4 workers therefore implies a ≥4 vCPU host; on a smaller box the
honest answer is fewer workers and a lower supported concurrency, not more workers.
Confirmed rather than assumed: at 100 in flight, one worker gave p50 275–422ms / max
640ms, two workers gave **p50 33ms / p95 ~200ms / max 318ms**.

**Re-measure on the target host before quoting T.** The shape generalises, the number
does not — it is a CPU rate and it moves with the CPU. The reproducible procedure is in
D-55; `X-Ack-Ms` on every response and the `webhook_ack_ms` metric are the instrument,
so this can be measured in staging with real traffic and no extra tooling.

**Connection budget.** Every process builds its own pool, so the cluster total is
`(DB_POOL_SIZE + 1) x processes` and it must fit under Postgres `max_connections`. The
overflow is exactly one connection per process, a deadlock valve for a task that holds two
(`apps/api/db/session.py`, D-182) — overflow connections are single-use and cost ~6ms of
CPU each to re-authenticate under `scram-sha-256`, which is latency taken straight out of
the ack budget, so the pool carries the load. Size each pool by Little's Law again: measured connection HOLD time
per delivery is ~10ms uncontended and ~35ms with the loop busy, so a process running at
250 acks/s keeps `250 x 0.035 ≈ 9` connections busy. 12 is that with headroom; going far
beyond it buys nothing but Postgres backends.

The PRODUCTION profile (set these in `.env`; `compose.prod.yml`'s defaults are §2b's
starter):

| service | processes | `DB_POOL_SIZE` | connections (pool + 1) |
|---|---|---|---|
| voice-runtime | 4 | 12 | 52 |
| api | 2 | 16 | 34 |
| workers (ARQ) | 1 | 16 | 17 |
| workers-bulk (ARQ, D-929) | 1 | 3 | 4 |
| migrations, psql, ops | — | — | ~11 |
| **total** | | | **~118** |

PostgreSQL's default `max_connections = 100` (minus 3 superuser-reserved) cannot hold
that, so **set `max_connections = 200` on the VPS** alongside the §2 baseline — or cut
the pools, but do the arithmetic first and re-check it whenever a worker count changes.
A pool exhausted at the receiver is not a slow ack: it is a 503 at the durable deadline
and a call that waits for the 10-minute poller.

## 2b. Host profiles (D-472) — the box we START on, and the trigger to leave it

§2a sizes the box for PRODUCTION concurrency and is unchanged. This section names the
smaller box the product LAUNCHES on, because "4 vCPU" was the only number written down and
that is not what the first months need. **Scaling up is a resize, not a migration** —
Hostinger resizes a KVM plan in place, the topology below is identical on every profile,
and nothing in this repo pins a core count. Move when the trigger fires, not before.

| | **STARTER (KVM1)** | KVM2 | PRODUCTION |
|---|---|---|---|
| vCPU / RAM | **1 / 4 GB** | 2 / 8 GB | ≥4 / ≥8 GB |
| Disk | 50 GB NVMe | 100 GB | 100 GB+ |
| `voice-runtime --workers` (`VOICE_RUNTIME_WORKERS` in `.env`) | **1** | 2 | 4 |
| `api --workers` (`API_WORKERS`) | **1** | 1 | 2 |
| Supported peak in-flight | ~1–20 (test + first client) | ~100 (pilot) | 250+ (§2a) |
| Pools (`API_`/`VOICE_RUNTIME_`/`WORKERS_DB_POOL_SIZE`) | **6 / 6 / 6** | 12 / 12 / 12 | 16 / 12 / 16 (§2a table) |
| ARQ jobs at once (`WORKERS_MAX_JOBS`) | **5** | 10 | 10 |
| Slow jobs at once, `workers-bulk` (`WORKERS_BULK_MAX_JOBS` / `WORKERS_BULK_DB_POOL_SIZE`, D-929) | **1 / 2** | 2 / 3 | 2 / 3 |
| Redis `maxmemory` (`REDIS_MAXMEMORY`), policy `noeviction` | **256mb** | raise with RAM | raise with RAM |
| Postgres `max_connections` | **100** | 200 | 200 |
| Postgres `shared_buffers` | **768 MB** | 2 GB | 2 GB |
| Swap (`/etc/fstab`) | **4 GB** | 2 GB | 2 GB |
| GitHub Actions runner on-box | **NO** | no | no |

**Why the starter is honest and not a corner cut.** §2a's 500 ms breach is a CONCURRENCY
failure, not a baseline one: its own measured table gives one worker **63–85 ms at 25
in-flight** and only reaches 531–589 ms at 150. Bringing the site online, onboarding and
testing never approach that. What the starter cannot do is absorb a campaign whose calls
hang up together — which is the trigger below, and is a resize away.

**Four settings on the starter, none of them about traffic. The first is the operator's; the other three are `compose.prod.yml`'s defaults.**

1. **4 GB of swap, not 2.** `next build` peaks over 2 GB (§1) and the image is built ON
   the box, beside a resident Postgres, Redis and three containers. On 4 GB of RAM the
   build is what OOMs, on the first deploy, before a single call exists. NVMe is cheap and
   there are 50 GB.
2. **Pools of 6 and one process per service.** §2a's pools are sized for 7 processes on
   4 cores; the starter runs 3 on one, where about 2-3 ACTIVE Postgres connections give
   the best throughput (`core_count x 2 + spindles`,
   https://wiki.postgresql.org/wiki/Number_Of_Database_Connections). Larger pools are
   idle backends costing RAM the build spike needs. **`compose.prod.yml`'s defaults ARE
   the starter**, so a starter `.env` sets none of these; a bigger box sets them.

   **The knobs are `API_DB_POOL_SIZE`, `VOICE_RUNTIME_DB_POOL_SIZE` and
   `WORKERS_DB_POOL_SIZE`, never `DB_POOL_SIZE`.** `compose.prod.yml` sets `DB_POOL_SIZE`
   in each service's `environment:` block from those three, and a compose `environment:`
   entry overrides `env_file:`, so a `DB_POOL_SIZE` line in `.env` is read and discarded.
   The `migrate` one-shot is fixed at 5 and is not tunable — correctly, it runs alone
   between the build and the swap. `workers-bulk` has its own knob,
   `WORKERS_BULK_DB_POOL_SIZE` (2). Starter budget:
   `3 x (6 + 1) + (2 + 1) + (5 + 1) + ~5 ops = 35` of `max_connections = 100`
   (`tests/starter_sizing_test.py` does the sum).
3. **ARQ runs 5 jobs at once (`WORKERS_MAX_JOBS`, arq's default is 10).** A job holds a
   pooled connection, so more jobs than the worker's 6 connections only queue on the
   pool's 5-second timeout and fail; 5 leaves one for a nested read.
4. **Redis is capped (`REDIS_MAXMEMORY`, 256mb) with `maxmemory-policy noeviction`.**
   Redis's 64-bit default is no limit. ARQ keeps each queued job's payload as a key with a
   TTL (`psetex` in arq 0.28's `connections.py`), so an evicting policy could drop a
   queued job and leave its queue entry pointing at nothing; under `noeviction` a full
   Redis refuses writes loudly instead
   (https://redis.io/docs/latest/develop/reference/eviction/). arq's own docs say nothing
   about eviction.

**The starter's memory budget (D-929).** Production stays on Hostinger srv1929611 —
1 vCPU, 3.8 GB RAM, 4 GB swap, Postgres 16 on the host, Redis, api, voice-runtime,
workers, workers-bulk and the Next.js web under pm2, all on one box — until there are
five clients (founder, 29 Oct 2026). Only the two workers carry a `mem_limit`
(`WORKERS_MEM_LIMIT` 1536m, `WORKERS_BULK_MEM_LIMIT` 1024m, together at most 2.5 GB), so a
ballooning job kills its own container rather than tempting the host's OOM killer toward
Postgres. One document parse is bounded by `document_ingest.MAX_OOXML_PART_BYTES`: measured
in Docker on 10 Nov 2026, a 382 kB Word file whose body was 250 MB of empty paragraphs was
OOM-killed at 3 GB before that ceiling existed, and at the 32 MB ceiling the worst body peaks
at 582 MB. The budget is the sum of what each line can hold:

| line | MiB | source |
|---|---|---|
| Postgres `shared_buffers` | 768 | the table above |
| Redis `maxmemory` | 256 | `compose.prod.yml` `REDIS_MAXMEMORY` default |
| Next.js under pm2 | 1024 | `apps/web/ecosystem.config.cjs` `max_memory_restart: "1G"` |
| api, idle | 236 | measured, see below |
| voice-runtime, idle | 83 | measured |
| workers, idle | 186 | measured |
| workers-bulk, idle | 186 | measured (same module) |
| **resident** | **2739** | |
| **left of 3800** | **1061** | for the OS, Postgres backends, each python service's `/tmp` (tmpfs, `size=256m`, RAM while used) and every running job |

"Measured" is the peak RSS of a fresh `python -c "import <entrypoint>"`, highest of three
runs, in the python:3.12 test container on 29 Oct 2026. It is each process's FLOOR: what a
running job adds on top is not measured, and the OS's own share is not measured either.
`tests/starter_sizing_test.py` repeats the sum, reading the three ceilings from the files
that set them. **That is why `workers-bulk` runs ONE job at a time here** (its default,
`WORKERS_BULK_MAX_JOBS=1`): its jobs read documents of up to 20 MiB
(`kb/uploads.MAX_UPLOAD_BYTES`) and make long model calls, a second slot's peak is
unmeasured, and ~1 GB of shared room on one core is no place to find out. One slot is
enough for the purpose — keeping slow jobs off the main worker — at the cost of slow jobs
queueing behind each other. The 4 GB of swap is the margin, not the budget; the
`next build` that runs during a deploy (`WEB_BUILD_HEAP_MB`, 2048) lives in it.

**Better still: stop building on the box.** Build the image in GitHub-hosted CI,
push it to a registry, and have the VPS pull. Then `docker build` and `next build` never
run beside a live call and 4 GB stops being tight — which also removes the reason §1 wants
the Actions runner co-located. This is the recommended starter shape; the swap and pool
figures above are what makes on-box building survivable if you keep it.

**THE TRIGGER TO SCALE UP — read it off the instrument, do not guess.** `X-Ack-Ms` is on
every voice-runtime response and `webhook_ack_ms` is the metric (§2a). Resize when EITHER:

- `webhook_ack_ms` p95 goes above **250 ms** — half the hard-rule-3 budget, spent; or
- a client starts running outbound CAMPAIGNS rather than taking inbound calls, because a
  campaign is the burst §2a sizes for.

Then: resize the plan, raise `--workers` to match the new vCPU (**never more workers than
vCPU**), and re-measure `T` on the new host before quoting any concurrency number. §2a's
`T ≈ 250 acks/s` was measured on 4 vCPU and does not transfer down — it is a CPU rate.

## 2c. When to upgrade (D-929)

**Trigger.** Five clients (founder, 29 Oct 2026), or earlier on any of these signals,
each of which exists today:

- `webhook_ack_ms` p95 above 250 ms, or a client starting outbound campaigns (§2b's
  trigger, unchanged);
- `/healthz/ready` answering `queue_stale` (the default queue's oldest job waiting over
  120 s, or the bulk queue's over 420 s: `core/health.WATCHED_QUEUES`), or its `queue`
  detail showing depth that does not drain between checks;
- `postcall_pipeline_stalled` paging (`runbooks/alarm-index.md`), or the
  `WORKER_TERMINAL` alerts `job_killed_at_timeout` / `job_retries_exhausted`
  (`apps/workers/settings.ARQ_TERMINAL_MESSAGES`) recurring;
- memory and swap. **No alarm watches these**; read them on the host with `free -m` and
  `docker stats --no-stream`. Swap in steady use outside a deploy's `next build` means the
  budget in §2b no longer fits.

**What to raise.** Every value below is the KVM2 or PRODUCTION column of §2b's table and
§2a; a knob those columns do not size says so. Set them in `/var/www/whyb/.env`, then
deploy every python service.

| knob | 2 vCPU / 8 GB (§2b KVM2) | 4 vCPU / 16 GB (§2b PRODUCTION, sized for ≥4 / ≥8 GB) |
|---|---|---|
| `VOICE_RUNTIME_WORKERS` | 2 | 4 |
| `API_WORKERS` | 1 | 2 |
| `API_DB_POOL_SIZE` | 12 | 16 |
| `VOICE_RUNTIME_DB_POOL_SIZE` | 12 | 12 |
| `WORKERS_DB_POOL_SIZE` | 12 | 16 |
| `WORKERS_MAX_JOBS` | 10 | 10 |
| `WORKERS_BULK_MAX_JOBS` / `WORKERS_BULK_DB_POOL_SIZE` | 2 / 3 | 2 / 3 |
| `REDIS_MAXMEMORY` | "raise with RAM": no figure is sized | "raise with RAM": no figure is sized |
| Postgres `max_connections` (host) | 200 | 200 |
| Postgres `shared_buffers` (host) | 2 GB | 2 GB (no figure is sized for 16 GB) |
| Swap (`/etc/fstab`) | 2 GB | 2 GB |

Then re-measure `T` (§2a) on the new host before quoting any concurrency, and re-run the
connection sum in `tests/starter_sizing_test.py` against the new values.


## 3. CI/CD (raghava model, adapted)

**CI workflow** (`.github/workflows/ci.yml`, ubuntu-latest): services postgres:16
(pgvector image) + redis:7 with healthchecks → `uv sync --all-packages --group errors` →
`make check` (ruff, mypy strict, pytest incl. RLS zero-rows + engine conformance,
web typecheck) → alembic upgrade head against the service DB → smoke test.

**Deploy workflow** (`.github/workflows/deploy.yml` — BUILT, and disabled until a repo
Variable says otherwise): a push to `production` + `workflow_dispatch` (D-991).
Runs on the **self-hosted runner installed on the VPS** (label `whyb-vps`) — the
runner polls GitHub via outbound HTTPS; **no inbound SSH ever**. Paths in Secrets
(`VPS_CLIENT_PATH=/var/www/whyb`), booleans/labels in Variables (raghava rule:
paths are Secrets, flags are Variables). Concurrency group `deploy-production` prevents
overlapping deploys, with `cancel-in-progress: false` — cancelling a deploy between the
migration and the swap would manufacture the half-deployed state §4 exists to prevent.

**A push to `production` is the release, and it does not wait for CI** (D-991, founder
15 Nov 2026). CI runs on `main` and reports, but cannot hold a deploy back, so push a
commit to `production` once it is green on `main`. Three gates remain: repo Variable
`VPS_DEPLOY_ENABLED` must be the string `true` (unset or `false` = every job skipped);
`github.ref` must be `refs/heads/production`, for a push and a dispatch alike, so a pull
request or a push to any other branch never deploys; and `environment: production` gives a
required-reviewer rule somewhere to attach without editing the workflow. **No credential is wired** — the runner is on the box, so
there is no SSH key, and application secrets are read from `.env` on the host.

**The jobs on the host use no third-party action — not even `actions/checkout`** (hard
rule 9). They do not need one: the deploy target is the runner's own host and the checkout
already lives at `VPS_CLIENT_PATH`. Every action in a deploy workflow runs with production
permissions on the production host; the cost of avoiding that entirely is two lines of bash.

**The web is built on a GitHub runner, not on the host** (founder, 16 Nov 2026: deploys in
one to two minutes). `next build` on the host took 4-5 minutes at the lowest priority beside
live traffic. Three jobs now run: `web-env` (on the host) reads the `NEXT_PUBLIC_*` lines of
`apps/web/.env.local`, which are inlined into every visitor's JavaScript and so are not
secret, and passes nothing if the file holds any other key; `web-build` (GitHub runner,
actions pinned to commits as in CI) builds this commit with lint and type checks skipped
(CI's frontend job runs them) and uploads it; `deploy` (on the host) fetches it through the
REST API and runs `vps-deploy.sh --web-build <tgz>`, which uses it only if it names this
exact commit. Any failure in the first two, or a rollback, leaves the host building the web
itself as before. Either way the build is made in `apps/web/.next-build` and swapped in for
`.next` by two renames, keeping the last build's static files for two days, so the live
site never serves a half-written build (the blank pages of 15-16 Nov 2026).

**One deploy job doing the release, not the three this section originally sketched.** The property those three
bought — a docs-only change must not rebuild Docker — is kept, but it is enforced inside
`scripts/vps-deploy.sh`, which diffs the last deployed SHA against HEAD through an
explicit path→component map and exits before building when nothing maps. Three jobs would
need three `paths:` filters here, i.e. a second copy of that map in a different language,
drifting the first time a directory moves. The hard-rule-3 property (an `api` change never
restarts voice-runtime) comes from the same map plus `--no-deps`, not from job separation;
a single component is still deployable alone via `workflow_dispatch` with
`components: voice-runtime`.

**Rollback is reachable from the workflow, which is what makes the kill switch a last
resort rather than the first move.** `workflow_dispatch` takes an optional `commit_sha`;
when it is set the job runs `scripts/vps-deploy.sh --checkout <sha>` instead of
`--expected-sha <ci-sha>`, and the two are mutually exclusive by construction (§3b).

### 3a. The self-hosted runner — the exact steps

The runner is installed and has deployed `production` since 15 Nov 2026 (D-990). This
is the checklist for a human with a shell on the box, written out because the raghava
teardown (`docs/evidence/raghava-deploy-teardown.md`) shows every one of these choices
being made badly somewhere, and because a runner is the one component here that holds a
credential to this GitHub repository.

**As which user.** The `whyb` deploy user from §2 — the one that owns
`/var/www/whyb` and is in the `docker` group. NOT root: the runner executes whatever a
workflow file says, so a root runner turns every merge into root on the production host.
NOT a second service account either, because the deploy has to be able to write the
checkout and talk to the Docker socket, and a runner that needs `sudo` for the ordinary
path is a runner whose sudoers entry grows until it is root with extra steps. The only
privileged thing the deploy does is install nginx config, and that goes through
`infra/privileged/` — one command, empty argument list (§11).

**This is what production uses (D-990, founder 15 Nov 2026)**, in place of the §3c pull
timer. Do not install `whyb-autodeploy.timer` beside it: two automatic deployers would
each build on a one-vCPU host. The deploy follows `production` (D-991), so the checkout at
`/var/www/whyb` must be on `production` (`git -C /var/www/whyb branch --show-current`).

0. **Install the pre-deploy backup grant**, as the sudo-capable login. The workflow takes
   a verified database backup before every deploy and its preflight fails without this:

   ```sh
   sudo -iu whyb git -C /var/www/whyb pull --ff-only        # brings these files
   cd /var/www/whyb
   sudo install -o root -g root -m 0755 infra/privileged/sbin/whyb-predeploy-backup /usr/local/sbin/
   sudo install -o root -g root -m 0440 infra/privileged/sudoers.d/whyb-deploy /etc/sudoers.d/whyb-deploy
   sudo visudo -c -f /etc/sudoers.d/whyb-deploy                  # must print "parsed OK"
   sudo -u whyb sudo -n /usr/local/sbin/whyb-predeploy-backup   # must print BACKUP OK
   ```

1. **Get a registration token.** GitHub → repo → Settings → Actions → Runners → *New
   self-hosted runner* → Linux x64. The page shows the current release URL and a token
   that **expires in one hour**. Do not reuse a token from an older set of instructions.

2. **Install it, as the deploy user**, in a directory named for this project — one runner
   directory per repository, never a `cp -r` of a configured one (a copied runner carries
   the other repo's credentials in `.credentials` and will service its jobs):

   ```sh
   sudo -iu whyb
   mkdir -p ~/actions-runner-whyb && cd ~/actions-runner-whyb
   # URL and version exactly as the GitHub page shows them
   curl -o runner.tar.gz -L https://github.com/actions/runner/releases/download/v<X.Y.Z>/actions-runner-linux-x64-<X.Y.Z>.tar.gz
   tar xzf runner.tar.gz && rm runner.tar.gz
   ./config.sh --url https://github.com/<org>/whyb-site \
               --token <REGISTRATION_TOKEN> \
               --name whyb-vps \
               --labels self-hosted,whyb-vps \
               --unattended --replace
   ```

   **The label is not optional and is not a variable.** `.github/workflows/deploy.yml`
   targets `[self-hosted, whyb-vps]` literally. The reference implementation reads it
   from a repo Variable with a fallback to bare `self-hosted`, which is right for a
   template synced across many client repos and wrong here: the fallback is a misroute
   waiting for the day a second runner registers anywhere in the org, and this repo has
   exactly one VPS. A label typo therefore shows up as a job that queues forever, which is
   loud, rather than as a deploy landing on somebody else's host, which is not.

3. **Survive reboot.** The runner is a systemd unit, installed by its own script — this is
   the one place `sudo` is used, and it is used as the deploy user's shell:

   ```sh
   sudo ./svc.sh install whyb     # unit runs AS whyb, not as root
   sudo ./svc.sh start
   sudo ./svc.sh status               # must say "active (running)"
   systemctl is-enabled actions.runner.*.service   # must say "enabled"
   ```

   `svc.sh install <user>` writes `/etc/systemd/system/actions.runner.<org>-<repo>.<name>.service`
   with `User=whyb` and `WantedBy=multi-user.target`. Verify both in the unit file
   before believing it; `enabled` is what makes it come back after a reboot, and `active`
   alone does not.

4. **Confirm it is Online** in Settings → Actions → Runners, with the label
   `whyb-vps` shown beside it. Only now is it safe to restrict SSH (§2): deploys stop
   needing port 22 entirely, because the runner dials OUT to GitHub over 443 and GitHub
   never opens a connection to the VPS. There is no deploy key, no `VPS_SSH_PRIVATE_KEY`,
   and nothing in GitHub that can reach this host if the runner is stopped.

5. **Set the repo Secrets and Variables** (Settings → Secrets and variables → Actions).
   The split is raghava's convention and worth keeping: **paths are Secrets, flags and
   hostnames are Variables**, because a Variable is readable by anyone with repo read
   access and a path names our directory layout on a live host.

   | Type | Name | Value | Read by |
   |---|---|---|---|
   | Secret | `VPS_CLIENT_PATH` | `/var/www/whyb` | every step |
   | Variable | `VPS_DEPLOY_ENABLED` | `true` — **set this LAST** | the job `if` |
   | Variable | `NGINX_AUTO_RELOAD` | `1` only if you want CD to reload the edge; unset = render and print | `render_nginx` |
   | Variable | `ROOT_DOMAIN` | `whybvoice.com` | `render_nginx` |
   | Variable | `TLS_LIVE_DIR` | `/etc/ssl/whyb/live` (D-1037) | `render_nginx` |
   | Variable | `ORIGIN_CERT_PATH` | `/etc/ssl/whyb/origin.pem` | `render_nginx` |
   | Variable | `ORIGIN_KEY_PATH` | `/etc/ssl/whyb/origin.key` | `render_nginx` |
   | Variable | `VOICE_SERVER_ENABLED` | `true` once the call loop has a server of its own and its runner is online (§4e); unset until then | `deploy-voice.yml`'s job `if` |
   | Variable | `CF_ORIGIN_PULL` | `optional`, then `on`, only as `infra/nginx/snippets/whyb-origin-pull-on.conf` says; unset keeps what is installed, `off` on a new server | `render_nginx` |

   That is the whole list, and `scripts/check_deploy_workflow.py` fails CI if the workflow
   ever reads a name this table does not carry. **No application secret is here and none
   ever will be**: those live in `/var/www/whyb/.env`, placed by a human from the
   secrets manager (§6), and no workflow writes that file.

6. **Prove it before trusting it.** With `VPS_DEPLOY_ENABLED` still unset, run the
   workflow by hand from the Actions tab with `dry_run: true`. It must reach *Deploy* and
   print a plan. Then set `VPS_DEPLOY_ENABLED=true` and push a no-op commit; §9 step 8 is
   green when CI passes, the deploy job starts by itself, and the summary banner names the
   commit you pushed.

**Turning it off in an incident.** Settings → Variables → `VPS_DEPLOY_ENABLED` → `false`
(or delete it). Every job is skipped from the next event onwards; a run already in flight
is NOT cancelled, and that is deliberate — cancelling between the migration and the swap
manufactures the half-deployed state §4a exists to prevent. To stop a run in flight, stop
it at the box (`sudo ./svc.sh stop` in the runner directory) and finish the deploy by hand.
Prefer a rollback (`commit_sha` dispatch, §3b) over the kill switch when the problem is the
release rather than the pipeline.

**Revoking the runner** — do this if the VPS is rebuilt, sold, or suspected:

```sh
sudo ./svc.sh stop && sudo ./svc.sh uninstall
./config.sh remove --token <REMOVAL_TOKEN>    # Settings -> Runners -> the runner -> Remove
```

If the box is gone and you cannot run `config.sh remove`, delete the runner from
Settings → Actions → Runners; the registration is server-side and removing it there is
what actually revokes the credential. The `.credentials` file left on a disposed disk is a
long-lived token to this repository, so a wipe is not a substitute for the removal.

**Ongoing cost.** GitHub deprecates old runner versions once or twice a year and emails
about it. Re-registering is steps 1–3 again in the same directory (`--replace` makes it
idempotent), about five minutes.

### 3c. Automatic deploys by pull — chosen 11 Nov 2026, replaced by the §3a runner (D-990)

**Not installed in production.** The founder chose the §3a runner on 15 Nov 2026 (D-990).
This section stays as the alternative; installing it as well would deploy every release twice.

Pushing to `production` deploys it. The host pulls: `whyb-autodeploy.timer` runs
`scripts/deploy/auto-deploy.sh` as `whyb` every 2 minutes; it fetches `production`
over the host's read-only deploy key and, when the tip is not the live commit
(`.deploy-state/deployed-sha`), takes a verified database backup
(`/usr/local/sbin/whyb-predeploy-backup`, granted with no arguments) and runs
`scripts/vps-deploy.sh --expected-sha <tip>`. **No backup, no deploy.**

Chosen over the §3a runner because the runner holds a token to this repository on the
production host and runs whatever a workflow file says; the pull needs only the deploy key
the host already has, and GitHub holds nothing that reaches the box. The build still runs on
the box, exactly as a hand deploy does, so a big release is still best pushed outside
calling hours.

A failed commit is not retried (`.deploy-state/autodeploy-failed-sha`); the next push is.
Pause with `touch /var/www/whyb/.deploy-state/autodeploy.paused`. A rollback
(`vps-deploy.sh --checkout <sha>`) leaves the checkout detached, and the timer then does
nothing until `git -C /var/www/whyb checkout production`.

**Install, once, as the sudo-capable login:**

```sh
sudo -iu whyb git -C /var/www/whyb pull --ff-only        # brings these files
cd /var/www/whyb
sudo install -o root -g root -m 0755 infra/privileged/sbin/whyb-predeploy-backup /usr/local/sbin/
sudo install -o root -g root -m 0440 infra/privileged/sudoers.d/whyb-deploy /etc/sudoers.d/whyb-deploy
sudo visudo -c -f /etc/sudoers.d/whyb-deploy                  # must print "parsed OK"
sudo -u whyb sudo -n /usr/local/sbin/whyb-predeploy-backup   # must print BACKUP OK
sudo install -o root -g root -m 0644 infra/autodeploy/systemd/whyb-autodeploy.service infra/autodeploy/systemd/whyb-autodeploy.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now whyb-autodeploy.timer
```

Watch it: `journalctl -u whyb-autodeploy.service -f`.

### 3b. Rolling back without an SSH session

A deploy path with no reachable rollback is a deploy path whose only incident control is
the kill switch, and the kill switch does not undeploy anything. So `workflow_dispatch`
takes an optional **`commit_sha`**: Actions → Deploy → *Run workflow*, paste the previous
good sha, run it. `.deploy-state/history` on the box is where that sha comes from, and the
failure banner of the run that broke prints the same advice.

The workflow does no git work of its own. It passes `--checkout <sha>` to
`scripts/vps-deploy.sh`, which fetches, moves the checkout to exactly that commit, and
deploys it — **one flag, in the one file that already knows how to move a deploy
checkout**. It was two commands (`git checkout` then `--all --no-pull`) until the workflow
needed to reach it, and a workflow doing its own `git checkout` would be a second copy of
that knowledge in a file nobody runs by hand; `scripts/check_deploy_workflow.py` now
refuses one. `--expected-sha` is deliberately not passed alongside it: the flag that
chooses the commit and the flag that verifies it would be one value checking itself.

Three things follow from that, all of them deliberate:

- **The image is usually already there.** Each deploy tags `whyb/app:<12-char sha>`
  and the newest five are kept, so a rollback is a swap and not a serial `docker build` on
  a host that is by definition having a bad day.
- **The schema does not roll back with the code**, and by hard rule 8 it does not need to.
  The migrate step recognises a database that is ahead of the artefact, prints
  **MIGRATIONS SKIPPED**, and carries on to the swap (§4a). Saved call settings do need a
  copy first when going back to 0.11.0: `runbooks/deploy-failed.md` §4b has the command.
- **The checkout is left detached, and the next automatic deploy REFUSES.** Otherwise the
  first push after a rollback pulls back to the branch tip and redeploys the release
  you just rolled away from, unattended, with nobody deciding it. The refusal names both
  ways out: another `commit_sha` dispatch to roll forward onto a fix, or
  `git -C /var/www/whyb checkout production` to resume automatic deploys.
  `tests/deploy_checkout_flag_test.py` drives both halves against a real git tree.

`commit_sha` accepts 7–40 hex characters and refuses a branch or tag name, because a ref
names whatever it points at when the line runs and this flag exists to deploy one specific
artefact.

**Unrun.** No rollback has ever been executed on a host — the flag's git behaviour is
tested, the deploy it triggers is not (§4d, `docs/evidence/push-to-deploy.md`).

## 4. vps-deploy.sh — BUILT (`scripts/vps-deploy.sh`)

The artefact this section used to specify now exists, together with the two things it had
no way to work without: a **`Dockerfile`** (one image, three services — see its header for
why one) and **`compose.prod.yml`** (api · voice-runtime · workers · redis; Postgres stays
on the host per D-26, web stays under pm2 per §1).

```
scripts/vps-deploy.sh                       # deploy whatever changed since the last deploy
scripts/vps-deploy.sh --all                 # everything
scripts/vps-deploy.sh voice-runtime         # exactly one component
scripts/vps-deploy.sh --dry-run --all       # resolve and print the plan, change nothing
scripts/vps-deploy.sh --expected-sha <sha>  # abort unless HEAD is that commit
```

Sequence, with the WHYB Voice substitutions (uv/alembic for npm/prisma):

1. **Preflight, all refusals**: `.env` present (deploy scripts NEVER write secrets; abort
   if missing, warn if not mode 600), the two object-store credentials **and `PLATFORM_KEK`**
   present in it — by name, never by value; the KEK is not in `BOOTSTRAP_REQUIRED`, so without this a
   deployment that never had the key boots clean and answers `/healthz`;
   `runtime_config_missing_keys` does name it, so `/healthz/ready` goes 503
   `config_missing` — but only once the container is already swapped in, which is why the
   refusal belongs here and not only there — compose file and Dockerfile present, docker compose v2 present, the dev
   `docker-compose.yml` carrying a project name that is not the production one (§2's ufw
   caveat is why that matters), **checkout clean** (a deploy from an edited tree ships code
   CI never saw), and the Cloudflare IP list not older than 180 days (§5.3). Free disk is
   REPORTED here and DECIDED at step 5, because a refusal that runs before `git pull` is a
   refusal that cannot reclaim.
2. `git pull --ff-only`; **abort if HEAD ≠ `--expected-sha`**. CI validates one commit and
   `main` can move before the runner starts; without this gate that race ships silently.
   The image for this deploy is tagged here: `whyb/app:<12-char sha>`, exported as
   `WHYB_IMAGE_TAG` so every `build`, `run` and `up` in the deploy resolves the same
   artefact. It used to be one mutable `:local` tag that nothing set, which made a rollback
   a full rebuild on a degraded host and let an api-only build replace the image
   `voice-runtime` would use at its next recreate.
3. **Resolve the component plan** from `git diff <last deployed SHA> HEAD` through the
   path map in `components_for_paths`. This is where hard rule 3 is enforced — see §4c.
   **Then `preflight_plan`, a SECOND refusal step, and a separate one on purpose**: with
   `web` in the plan, `apps/web/.env.local` and `pnpm`/`pm2` on PATH; with `nginx` in it,
   the four exported variables `render_nginx` needs (`ACME_WEBROOT`, the fifth, has a real
   default). These cannot be asked in step 1 — the plan does not exist yet — and when they
   were written there anyway, guarded by `in_plan`, they read an unset array: under
   `set -u`, bash expands an unset array to nothing rather than erroring, so `in_plan`
   answered "no" to every question and **every check inside those two blocks silently never
   ran**. They still run before anything is built, migrated or swapped, which is the
   property that matters: each was previously discovered at the web step, after migrations
   and after all three container swaps. `--dry-run` runs them too, so §9 step 4's dry run
   is a real preflight rather than a plan printout.
   Two host facts are checked here as well, both stated as rules by this document and
   neither previously verified anywhere: **`VOICE_RUNTIME_WORKERS ≤ nproc`** (§2a — a
   refusal; oversubscribing cores is paid out of the 500ms ack budget), resolved the same
   way compose resolves it — shell first, then the project `.env`, then the default 1, so
   the number the check judges is the number the container gets and **2GB of swap
   when `web` is in the plan** (§2 — a warning, since a large-RAM box legitimately needs
   none, and because the OOM killer takes `next build` with no error at all). With
   `NGINX_AUTO_RELOAD=1`, also: nginx installed, both target directories present, the
   staging directory writable, and `sudo -n -l /usr/local/sbin/whyb-nginx-apply`
   answering yes. **That last one is the exact command and not `sudo -n true`**, which the
   sudoers policy in `infra/privileged/` correctly REFUSES — probing with `true` would have
   failed a deploy for holding the right policy. Under CD a sudo that PROMPTS does not fail,
   it holds the deploy open until the job times out, with the containers already swapped.
4. **Dead-container check**: Docker `Dead`-state ghosts break compose's rename-on-recreate
   (§10). The script **detects and refuses with the exact command** rather than running
   the playbook's `sudo rm -rf /var/lib/docker/containers/<id>` unattended — an automated
   `rm -rf` under the daemon's state directory is a bigger hazard than the fault it fixes.
5. **Pre-build disk reclaim, an escalation and not a floor.** `docs/evidence/raghava-deploy-teardown.md`
   §9 row 3 is the finding: their post-build prune only runs after a SUCCESSFUL build, so a
   near-full disk kills the build and the cleanup that would have prevented it never runs —
   every later deploy is then wedged. Ours used to walk into the same trap from the other
   side, refusing at 3GB with two commands printed for a human. The ladder
   (`scripts/deploy/docker-reclaim.sh`, shared with the daily hygiene job) is:
   **tier 0** always — stopped containers *of our compose project*, dangling images, build
   cache capped at 3GB; then, only below **`RECLAIM_PURGE_FLOOR_GB` = 8**, in order,
   stopping at the first rung that clears the floor — **tier 1** the whole build cache
   (costs a slow build), **tier 2** every per-commit image but the newest (costs the cheap
   rollback of step 6), **tier 3** every unreferenced image (costs a cold build). Below
   **`RECLAIM_REFUSE_FLOOR_GB` = 3** after all of that, it refuses, before anything is
   built, migrated or swapped. The order is the design: the cheapest thing to lose goes
   first, and the artefact an incident needs is given up second-to-last. It runs after the
   dead-container sweep (a Dead container holds an image) and whether or not an image will
   be built, because `next build` needs the same disk.
6. **Serial builds** — parallel builds OOM small hosts, and the OOM kills the runner, so
   it reads as a CI flake rather than as a memory ceiling. **Skipped entirely when
   `whyb/app:<sha>` already exists**: preflight has proved the checkout clean, so the
   commit determines the artefact, and the case where it is already there is the case that
   matters — a rollback, on a host that is by definition having a bad day. Force one with
   `docker image rm whyb/app:<sha>`.
7. **Bootstrap-env preflight, run IN the new image** (`validate_bootstrap_env` +
   `Settings()`), before any swap. In the image rather than on the host because what
   matters is what the process about to serve traffic can read. It also refuses a `.env`
   still carrying a key whose field a decision deleted (`retired_env_key`; the list is
   `whyb_shared.config.RETIRED_ENV_KEYS`: D-639's `BOLNA_*` keys, D-642's and D-763's,
   D-952's `AZURE_OPENAI_EMBEDDING_DEPLOYMENT` — embeddings run on `GEMINI_API_KEY` — and
   D-1124's four `THINNEST_*` keys), naming each key and the decision — so no hand `grep` for
   leftovers is needed before a deploy. Delete the named lines and re-run. `Settings()` itself
   refuses the same keys at boot, from `.env` or the process environment, so a container
   started by hand fails with the same sentence rather than a generic "Extra inputs are not
   permitted". `ENGINE=thinnest` is refused as `engine_retired` (§12a).
8. **Migrations** (`compose --profile migrate run --rm migrate`), before the swap — §4a. The
   service first runs `scripts/check_engine_retired.py`, which reads the database for anything of
   ThinnestAI's not yet moved, closed or settled and migrates nothing while there is (§12a) —
   **then the seed** in the same profile. `scripts/seed.py` writes the reserved-slug list,
   the vertical templates and the retention defaults, and until this step existed it ran
   nowhere but `make db-reset`: production had none of them, so the first tenant could
   claim `admin` as a slug and every tenant was created with no retention policy at all.
   Idempotent by construction, so it runs on every deploy rather than only the first.
   **Both are skipped, loudly, when the database is at a revision this image has no script
   for** — i.e. on a rollback, where `alembic upgrade head` cannot resolve the stored
   `alembic_version` at all and used to abort the rollback before it swapped anything.
   §4a has the argument and `scripts/deploy_revision_check` is the mechanism.
9. **Redis, explicitly, before the swap loop and deliberately WITHOUT `--no-deps`.** Every
   swap below passes that flag — correctly, so an api deploy cannot restart the queue
   under a live call — but it was also the only way this stack was ever brought up, and
   `--no-deps` is exactly the flag that tells compose not to walk `depends_on`. So the
   redis container all three services declare a healthy dependency on was created by
   nothing: the first `--all` run started workers against no queue, then swapped api,
   whose `/healthz` pings redis and answers 503, and the deploy died **after** migrations
   had run. `up -d` on a healthy container is a no-op, so this costs a correct deploy
   nothing.
10. **Container swap**, one service at a time, `compose up -d --no-deps <service>`, in the
   order workers-bulk → workers → api → voice-runtime (§4b), each followed by a health wait of
   **90×2s** on `/healthz` (§10's lesson: 60s was shorter than a migrate-on-boot, which
   trains operators to ignore red deploys). The workers have no HTTP listener, so each swap
   is gated by watching the new container instead: it must stay `running` with
   `RestartCount` 0 for `SETTLE_S` (30s). Before that gate existed a worker that died on
   import passed its swap, because `restart: unless-stopped` kept it cycling behind a green
   deploy.
11. **web**: `pnpm install --frozen-lockfile` + `pnpm -C apps/web build` + `pm2 reload
    whyb-web --update-env`, or `pm2 start apps/web/ecosystem.config.cjs && pm2 save`
    when pm2 has never heard of the app — `reload` exits non-zero on an unregistered
    process, and nothing in this repository had ever run `start`, so a first deploy on a
    fresh host aborted here with the database already migrated and all three containers
    already swapped. Then a health poll on :3000.
12. **nginx**: envsubst render → placeholder check → stage into
    `/var/lib/whyb/nginx-staging` → `sudo -n /usr/local/sbin/whyb-nginx-apply`,
    gated on `NGINX_AUTO_RELOAD=1`. Unset, it renders, COMPARES every rendered file
    against what is installed, and FAILS the step naming the exact `install` commands
    for the ones that differ — per file, never a glob. It used to print and return 0,
    which let `record_deploy` file nginx as deployed at HEAD while the config on disk
    was two commits behind; a deploy record that can be wrong is worse than none,
    because the next operator reads it instead of the disk. So the first run of a
    changed config fails with instructions and the second records something true.
    **The privileged half is a root-owned script the deploy account invokes with NO
    arguments** (§11) — it, and not the deploy, backs up the set on disk, installs, runs
    `nginx -t`, restores the previous files if the test fails (removing the ones this
    deploy introduced), re-tests, and only then reloads. The backup is not decoration:
    `nginx -t` can only test what is already in `/etc/nginx`, so a rejected render used to
    be left installed — the running edge was fine and the **next** reload was not, and
    reloads come from logrotate and from certbot's renewal deploy hook (§9.5a step 5) days
    later. The staging directory is emptied before each render, so a file a previous deploy
    produced and this one does not stops being installed instead of surviving forever.
13. Post-deploy prune — **tier 0 of the same ladder** plus app-image tags beyond the
    newest five (per-commit tags are not dangling, so nothing else would ever reclaim them;
    a tag referenced by any container is never a candidate, and a refusal warns rather than
    failing a deploy that has already succeeded). Tiers 1-3 are deliberately unreachable
    here: the deploy has succeeded, there is nothing to make room for, and tier 2 would
    throw away the rollback artefact this deploy just created. Then record SHA, image ref,
    migration verdict and plan to `.deploy-state/history`, and print the summary.
    `.deploy-state/deployed-sha` is the baseline the next `--changed` run diffs from, so it
    means "every component runs this commit": a deploy of named components advances it
    only when they cover everything that changed since it, and otherwise says which
    components are still pending.

**The whole sequence runs under one host lock** (`scripts/deploy/host-lock.sh`), taken
before step 1 and released by the kernel when the process exits, however it exits. The
other holder is the daily hygiene timer (§7): its prunes are host-global, and a prune
racing a `docker build` removes the layer the build is about to reference, which fails with
a message naming neither the prune nor the timer. `flock` rather than a pid file, because
the pid file's cleanup is exactly what does not happen when an OOM takes `next build`.

A failed step prints a banner naming the step, the exit code and the alembic revision,
and stops — nothing after it runs, there is no automatic rollback, and
**`runbooks/deploy-failed.md`** is ordered by which step failed, because the recovery for
a failed build and a failed swap are not the same procedure.

### 4a. Migration ordering, and why it is this way round

**Migrations run BEFORE the container swap. Never after, and never automatically undone.**

Hard rule 8 forbids dropping a column in the same release that stops writing it. That
rule is exactly the statement *the OLD code can always run against the NEW schema* — an
expand-only migration adds things the old code ignores and removes nothing it still uses.
It says nothing about the reverse: **new code against the old schema is protected by
nothing**, and a release that reads a column added this release fails on every request
until the migration lands.

So the window between migrate and swap is safe by construction and the window between
swap and migrate is not. That asymmetry is the whole argument, and it is worth stating
because "deploy then migrate" is a defensible ordering in codebases that do *not* have
rule 8 — here it would throw away the property rule 8 buys.

On failure: PostgreSQL has transactional DDL and alembic runs each revision in its own
transaction — because `alembic/env.py` passes `transaction_per_migration=True`, which is
what makes this sentence true; alembic's default is one transaction for the WHOLE run, and
until that line was added a failure at revision 40 discarded the 39 before it. So a
failure leaves the database at the last revision that fully applied — a
valid intermediate state which, by the same argument, the still-running old containers can
serve on. **No automatic downgrade.** A downgrade can drop a column a partially deployed
system has already written to, turning a failed deploy into data loss; it is a judgement,
not a step, and `runbooks/deploy-failed.md` §3 is where that judgement is written down.
The revision is recorded before *and* after precisely so that a manual downgrade has a
target rather than a guess.

**On a ROLLBACK the migrate step is skipped, and that is the same rule read backwards.**
The documented rollback (`--checkout <previous-sha> --all`, §3b) puts the
python services in the plan, which runs migrations — from the older image. If the deploy
being rolled back carried a migration, the database is at a revision that image has no
script for, and alembic resolves `alembic_version` against its script directory before it
computes a path: `Can't locate revision identified by '<rev>'`, exit 255, **the rollback
dead before a single container was swapped, with production still on the broken release**.
Nothing about that was recoverable by trying harder — the older artefact genuinely cannot
migrate to a revision it does not contain, and it does not need to, because rule 8 is
exactly the statement that it can serve on the newer schema. So `run_migrations` asks
`scripts/deploy_revision_check`, inside the image, whether its own chain contains the
revision the database is at; on "no" it prints a MIGRATIONS SKIPPED banner naming the
revision, leaves the schema and the seed alone, records `migrations=skipped-rollback` in
`.deploy-state/history`, and proceeds to the swap. The checker answers with an exit code
rather than a message so that "the database is ahead" and "the check broke" cannot be
confused: only a clean `3` skips, and anything else stops the deploy, because guessing
"rollback" on a forward deploy would swap new code onto an old schema — the one direction
rule 8 does not protect.

### 4b. The swap is low-downtime, not zero-downtime — and what absorbs the gap

`compose up -d --no-deps <service>` **recreates** the container: the old one stops, the new
one starts. That is a gap of a few seconds per service, and the honest thing is to name it
rather than to claim a rollout mechanism this repo does not have.

What is done about it:

- **Order.** workers-bulk, then workers (no reader waits on them; a job landing in their
  gap sits in Redis, and the bulk queue has a reader before a new api routes jobs onto it),
  then api, then **voice-runtime last** — its gap is the only one that costs a call, so it
  is the shortest-lived and the last thing to happen. The bulk worker goes FIRST because the
  new main worker's outbox dispatcher publishes at startup, and an old bulk worker fails a
  job it lacks as "function not found" with no retry (L5-01, 5 Nov 2026); the dispatcher
  also holds a bulk job until every live bulk worker advertises it
  (`core/queue.bulk_jobs_served`). The bulk worker drains for a whole job timeout (330 s
  grace) so a deploy does not cancel a long document read or walk.
- **Work a migration queues** carries the migration's revision (`outbox_messages.
  min_revision`): the old release still running between migrate and swap leaves it for the
  new workers (L5-04).
- **Graceful stop.** `stop_grace_period` is 30s for api and voice-runtime (each longer
  than its uvicorn `--timeout-graceful-shutdown`, 25s and 20s, so the drain finishes and
  the lifespan's shutdown hooks still get to run) and 60s for both workers, so in-flight work
  finishes instead of being killed. The api's was ABSENT until D-182, which meant Docker's
  10-second default against a 25-second drain: every api deploy ended in SIGKILL.
  `tests/worker_reliability_test.py` pins drain < grace for all three services.
- **The safety net already exists.** A delivery arriving in voice-runtime's gap gets no
  ack; whether Bolna retries it is UNSETTLED and we assume not (D-352 — the OSS deliverer
  is a different program from the hosted one and their hosted webhook page states no
  guarantee either way); the reconciliation poller recovers it on a 10-minute
  tick regardless, which is why the gap is survivable under either reading. Leads appear late, not never. This is the same net OPERATIONS §5 leans on.

**Rejected: a blue/green rollout plugin** (`docker rollout` and friends — scale to two,
wait for healthy, drop the old). It is the right shape and it would close the gap, but it
is a third-party CLI plugin installed on the production host, which is a supply-chain
surface (hard rule 9) and a new deployable-shaped dependency. Adopting one needs a
decision-log entry, not a line in a script. Until then the gap is measured at the first
attended deploy and recorded here.

### 4c. How voice-runtime stays decoupled from api (hard rule 3)

Not a caveat — a mechanism, in one reviewable table (`components_for_paths`):

| A change under… | deploys |
|---|---|
| `apps/api/` (crm, billing, admin, …) | api, workers, workers-bulk |
| `apps/api/core/` | api, workers, workers-bulk, **voice-runtime** |
| `apps/voice-runtime/` | voice-runtime |
| `apps/workers/` | workers, workers-bulk |
| `packages/shared/` | every python service, and the call loop where it runs (§4e) |
| `uv.lock`, `pyproject.toml`, `Dockerfile`, `compose.prod.yml`, `alembic/` | every python service |
| `apps/voice-worker/`, `compose.voice.yml` | voice-worker, where it runs (§4e) |
| `apps/web/`, `pnpm-lock.yaml` | web |
| `infra/nginx/` | nginx |

An `apps/api/crm/**` edit therefore does not rebuild, restart or touch the container
answering live calls, and `--no-deps` means the swap cannot walk `depends_on` into it
either. The map is deliberately conservative in the other direction: voice-runtime
*imports* `apps/api/core` and `packages/shared`, so a change to either does deploy it.
That is not coupling — it is the truth about what its process contains, and stating it in
one table is what makes it reviewable. A shared image does not change this; the header of
`Dockerfile` argues why one image is right anyway.

### 4d. What a human must do before automatic deploys

Stated here with pass conditions, the way §7 does for the backup drill. Steps 1–4 and 6 are done:
a push to `production` deploys itself. Steps 5 and 7 have not been run.

1. **Pin the images by digest.** ✅ Done: the uv `COPY --from=` line and both
   `python:3.12-slim-bookworm` `FROM` lines name a `sha256:` (`Dockerfile`), and the
   weekly `docker` block in `.github/dependabot.yml` brings base-image fixes as pull
   requests. *Pass condition*: no image reference in `Dockerfile` is a bare tag.
2. **Build the image once, by hand, and time it.** ✅ Done by the hand deploys on the
   VPS; the web build can starve the API on this starter host, so
   `vps-deploy.sh` builds it niced and `runbooks/first-deploy.md` "Deploying an update" has
   the out-of-memory recovery. *Pass condition*: `docker compose -f compose.prod.yml build
   api` succeeds on the target host without an OOM.
3. **First deploy attended, with `--dry-run` first.** ✅ Done (22 Sep 2026 at `fc2987e0`,
   then 7 Oct 2026 at `e341b634` and every hand deploy since). *Pass condition*: the dry
   run's plan matches what you expected from the diff; the real run reaches the summary
   banner.
4. **`nginx -t` the rendered config.** ✅ Done on the VPS: the script aborts with the
   `sudo install` lines when `infra/nginx/` changed, and a sudo-capable login installs
   them, runs `nginx -t` and reloads (`whyb` has no sudo, §11). *Pass condition*:
   `nginx -t` passes and the four hostnames answer through Cloudflare.
5. **Measure the swap gap** (§4b) for api and voice-runtime, and write the numbers into
   §4b. *Pass condition*: a number replaces "a few seconds".
6. **Enable CD last.** Register the runner and set the Secrets/Variables per §3a, then
   set `VPS_DEPLOY_ENABLED=true` — only after steps 1–5, and only after one full manual
   deploy has succeeded. *Pass condition*: §9 step 8's full CD cycle verified green.
7. **Drill the rollback once, deliberately, before you need it** (§3b). Deploy a trivial
   commit, then dispatch the workflow with `commit_sha` set to the one before it. *Pass
   condition*: the run reaches the summary banner, `.deploy-state/history` shows the older
   sha, the image was reused rather than rebuilt, and the NEXT automatic deploy refuses
   with the detached-checkout message until `git checkout production` is run on the box. Nothing
   about this has been executed and the script's own tests cannot execute it.

> **Since 15 Nov 2026 (D-990, D-991) a push to `production` deploys itself through the §3a
> runner** (backup first, then this same script, without waiting for CI). The hand deploy below stays the
> fallback.
>
> Production runs on the Hostinger VPS, repository at `/var/www/whyb`, deploy account
> `whyb`, from the `production` branch (kept equal to `main`). By hand a deploy is:
>
> ```
> # only when the release ships a migration, as a sudo-capable login, first (must print BACKUP OK):
> sudo /usr/local/sbin/whyb-predeploy-backup
> cd /var/www/whyb && sudo -u whyb scripts/vps-deploy.sh --expected-sha <full sha> api voice-runtime workers web
> ```
>
> `workers` in that list deploys both worker services, `workers` and `workers-bulk` (D-929),
> so the command is unchanged by the second worker.
>
> `--expected-sha` refuses any commit but the one named. The full step-by-step, including the
> four nginx exports (§9.4a) and the nginx install that needs a sudo-capable login, is in
> `runbooks/first-deploy.md` "Deploying an update".

Step 7 is the one people skip; the first rollback should not be the first time anybody has seen
one.

### 4e. Our own call loop (`voice-worker`)

Used when `ENGINE=pipecat`, the production engine (D-1125), and the loop runs on a server of ours.
**Nothing uses this section yet**: the loop runs on Pipecat Cloud (D-1133, §4f) until the calls are moved to
a server of the loop's own before going live (founder, 19 Dec 2026; D-1140). That server is set up by
`scripts/deploy/voice-server-setup.sh`, and `/etc/whyb/server-role` on it says `voice`: there
`vps-deploy.sh` plans only `voice-worker` and `nginx`, asks for no `.env` of the application and takes its
nginx values from the set-up, not from GitHub. This host was prepared for the loop too, on 18 Dec 2026, and
is not to run it. Steps for all three: `runbooks/voice-worker.md`.

- **Releases reach the loop's own server by `.github/workflows/deploy-voice.yml`**, on a runner of its own
  (label `whyb-voice`), once the repository Variable `VOICE_SERVER_ENABLED` is `true`; unset, the workflow
  does nothing. It is a file apart from `deploy.yml` because a job waiting for a runner that is off would
  hold that file's `concurrency` group, and the application's next release behind it.

- **A server runs it when `.env.voice` is in the checkout.** Only a human places that file; it holds
  `WORKER_API_BASE_URL` and `WORKER_API_TOKEN`. Without it every deploy is as it was: the component is
  in no plan, holds no pointer back, and its public name is not rendered. When the loop's code changed,
  one line says to deploy it on Pipecat Cloud if calls use it there.
- **It is a Compose project of its own** (`compose.voice.yml`, `whyb-voice`), with its own image,
  `whyb/voice-worker:<12-char sha>`, built from its own lock.
- **A deploy drops no call.** `swap_service` recreates a container in place, which would end the calls
  on it. Here the second of two services is started, must answer `/healthz`, and only then is the first
  told to finish its calls and leave. The deploy does not wait for that.
- **Its public name is `voice.<domain>`** (`infra/nginx/voice.conf.template`), behind Cloudflare and
  the origin lock like the others. It needs a DNS record and a place on the certificate, and
  `render_nginx` refuses a certificate it can read that does not hold the name. The record must
  stay proxied: the origin certificate is one only Cloudflare trusts.
- **The path of a call's audio**: Plivo opens `wss://voice.<domain>/ws/plivo?body=<claim>`;
  Cloudflare passes the upgrade (WebSockets on, Bot Fight Mode off, which no rule can skip on the
  Free plan); nginx upgrades it to `voice-a` (127.0.0.1:8200) or `voice-b` (:8201), `least_conn`,
  retrying only the opening on the other when one refuses it (403 full or draining, 503).
  `proxy_read_timeout` and `proxy_send_timeout` are 60 s of silence on the socket, not a call's
  length; the loop ends a silent stream itself at 20 s. Cloudflare may restart its servers on a
  release, which ends WebSockets (developers.cloudflare.com/network/websockets, modified 14 Aug
  2026). The address carries the call's signed claim, so its access log is off.
- **What it needs**: `scripts/voice-loop-check.sh` says what is missing on this server, a line each.
- **CPU and memory**: about 145 MB at ten calls, and two processes during a deploy; §2b's 1061 MiB
  holds them. `VOICE_MEM_LIMIT` (512m) is the ceiling. It takes ten calls (`VOICE_MAX_CALLS`) and is
  ahead of the other containers for the CPU (`cpu_shares`), because a loop short of CPU breaks up the
  speech of every call on it. Measured on a laptop, not on the box (`docs/VOICE-WORKER.md`, "How many
  calls"): after the first busy day look at the answer times, and move the loop to a server of its own
  or to Pipecat Cloud if they grow. Both are a change of address in the console.

### 4f. The call loop on Pipecat Cloud

The same loop, one call per instance, in Pipecat Cloud's Mumbai region (`ap-south`, arm64). Chosen
by the console setting "Where the call loop runs" (`VOICE_WORKER_RUNS_ON`): `own_server` (default)
sends nothing to Pipecat Cloud; `pipecat_cloud` uses everything below. Steps:
`runbooks/voice-worker.md`, "Start it on Pipecat Cloud"; gates P-1..P-11 in `docs/OPERATIONS.md`.

- **Image**: the `cloud` stage of `apps/voice-worker/Dockerfile`, on
  `dailyco/pipecat-base:0.4.5-py3.12` pinned by digest. It sets `PCC_WITHHOLD_CONTENT=true` and
  `PIPECAT_LOG_LEVEL=INFO`, so no transcript, tool argument or error text is published to Pipecat
  Cloud. Built and deployed by `pipecat cloud deploy --config-file apps/voice-worker/pcc-deploy.toml`;
  `scripts/vps-deploy.sh` does not deploy it.
- **Calls**: Plivo streams to the generic endpoint
  `wss://ap-south.api.pipecat.daily.co/ws/generic/<agent>.<organization>?body=<base64 JSON>` with our
  signed claim in `body`; the loop reads Plivo's messages itself. Exotel uses
  `/ws/exotel?serviceHost=` as Pipecat Cloud's guide gives it.
- **What our API does there** (`apps/api/engine/pipecat_cloud.py`, private API key
  `PIPECAT_CLOUD_PRIVATE_KEY`, held in Secrets like every vendor key): reads the agent and its active
  sessions for the dial gate every ten seconds; the ops page (Ops > Pipecat Cloud) shows the agent,
  calls, secret set and logs, and sets instances, stops a session, makes `ap-south` the default
  region, creates the agent from a cloud build and syncs the loop's secret. Every write is
  step-up confirmed and audited.
- **Secret**: the set `whyb-voice-worker-secrets` (`PIPECAT_CLOUD_ENV_SET`) holds
  `WORKER_API_BASE_URL` (from `ENGINE_ACTIONS_BASE_URL`) and `WORKER_API_TOKEN`. A new
  `voice_worker_api_token` is written there and the loop redeployed (`push_pipecat_cloud_secrets`).
- **Cost**: a minute with a call on it and a warm minute, each attested in Per-minute rates
  (`pipecat_cloud_session_usd_min`, `pipecat_cloud_warm_usd_min`); their docs publish no figure.
  Each warm instance is 1,440 warm minutes a day.

## 5. nginx + TLS + Cloudflare (raghava config, four adaptations)

Reuse: `client.conf.template` structure (envsubst placeholders), per-route
`limit_req_zone` snippet installed once at `/etc/nginx/snippets/`, security headers
block, TLS settings, maintenance-page machinery (single-hop `error_page 401 =503`,
inline fallback — do NOT re-derive; their HARDENING_HISTORY documents why the obvious
patterns fail), `certbot certonly --webroot` (NEVER `certbot --nginx` — it rewrites
templated config), `000-default.conf` with Cloudflare Origin CA cert on
`default_server` (the 525 fix), `cloudflare-only.conf` origin IP allowlist.

> **STATUS: the config lives in `infra/nginx/` and is live on the VPS**, installed by a
> sudo-capable login from the `sudo install` lines `scripts/vps-deploy.sh` prints (§4d
> step 4). Read `infra/nginx/README.md` before this section — it is the authority on what
> is there and where each file installs. Two items of the
> inheritance above are deliberately NOT built and are named as gaps rather than
> approximated: the **maintenance gate** (its single-hop `error_page 401 =503` shape is
> hard-won and a half-remembered version fails exactly when it is needed — §10 keeps the
> lesson) and **`auth_request`**, which nothing here needs.

WHYB Voice adaptations:
1. **Four server names**: admin./app. → :3000; api. → :8000; hooks. → :8100. A server that runs our
   own call loop has a fifth, `voice.` → :8200 and :8201, in a file of its own (§4e).
2. **hooks.whybvoice.com policy**: never maintenance-gated, never behind auth_request,
   generous webhook rate zone, `client_max_body_size` sized for transcript payloads.
   Same doctrine as their payments-webhook location: provider callbacks must land
   during maintenance windows.
3. **real_ip restoration — fix their documented gap**: `set_real_ip_from` for the
   Cloudflare ranges + `real_ip_header CF-Connecting-IP`, so rate zones and audit
   logs see real caller IPs, not CF edge IPs. (Their config lacks this; the survey
   flagged it.)
4. **Rate zones** (ours): `auth` 20r/m · `admin_api` 360r/m · `client_api` 300r/m (both burst 120, above the app's own limits so the app, which answers with CORS and Retry-After, is the one that refuses) ·
   `webhooks` 600r/m (engine events burst on campaign completion) · `worker` 1200r/m (the api
   vhost's `/v1/worker/` location: Bolna's in-call actions and caller lookups, which
   arrive from a handful of published sending addresses) · `health` 60r/m · `browser`
   600r/m. App-layer limits stay authoritative; nginx is edge defense.

   `browser` was `default` at 90r/m, and it was refusing honest traffic: the origin's
   error log shows one operator loading one console screen filling the burst and queueing
   30 deep, on hashed `_next/static` chunks and on the `?_rsc=` prefetch every sidebar
   `<Link>` fires. A Next App Router console is dozens of requests per screen; 1.5r/s
   could not serve one.

   `browser` was renamed as well as retuned because it is applied in exactly four
   places — the `location /` of the marketing, client and admin vhosts, and the api
   vhost's `location ^~ /v1/public/` (D-545: the public rate card, whose one caller is
   the marketing server and whose body has no database behind it) — and never was the
   catch-all the old name claimed. `_next/static/` now has its own location with no
   limiter at all: immutable, content-addressed, Cloudflare-cached, no database behind it.

5. **Where the files install, and the correction this forced.** `limit_req_zone` is an
   `http`-context directive, so the zone file goes in `/etc/nginx/conf.d/` (Debian
   auto-includes that inside `http {}`) and NOT in `/etc/nginx/snippets/`, which is
   auto-included by nothing — that path, inherited above, would have needed an `include`
   nobody would remember to add. `snippets/` is still right for the server/location
   fragments (`whyb-tls`, `whyb-origin`, `whyb-headers`, `whyb-proxy`),
   which is where they go. Full map: `infra/nginx/README.md` §1.
6. **The Cloudflare range list is one list, dated, and expiring.** `set_real_ip_from` and
   the origin `allow` lines are the same set of addresses stated twice, so they live as
   paired lines in one file; keeping two lists is how one gets refreshed and the other
   does not. It carries a `CLOUDFLARE_IPS_UPDATED` stamp and **the deploy fails when it is
   older than 180 days** — a stale allowlist does not degrade gracefully, it either blocks
   live traffic or trusts an address Cloudflare has released.

7. **The live change streams need no nginx change (D-774).** `GET /v1/live` and
   `GET /v1/admin/live` are long-lived `text/event-stream` responses through the api
   vhost's existing locations (`location /` on `client_api`, `^~ /v1/admin/` on
   `admin_api`), exactly as the copilot stream is. They fit the config as it is because
   (a) FastAPI's SSE response sets `X-Accel-Buffering: no`, which nginx honours, so nothing
   is buffered; (b) it writes a keep-alive comment on every 15 s of silence and the stream
   re-checks its caller every 20 s, both well inside the vhost's `proxy_read_timeout 60s`
   and Cloudflare's default Proxy Read Timeout of 125 s (VERIFIED-VENDOR-DOCS,
   developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-5xx-errors/error-524/,
   read 14 Oct 2026; the page does not say whether it applies between chunks of a stream,
   so that is UNKNOWN, and a 15 s keep-alive is far inside it either way); (c) each stream
   is ONE request, so the per-IP rate
   zones see one request per tab per 30 minutes (the stream's own lifetime) plus
   reconnects, which back off with jitter. No `limit_conn` is set anywhere, and the app
   caps one person at eight streams per process. There is therefore no deploy step for
   nginx and no `sudo install` line to run. **What a deploy does change:** the api
   process holds one extra Redis connection (the pub/sub subscription, `live/hub.py`)
   and one open HTTP connection per console tab; on SIGTERM the streams end at once
   (`closed: shutting_down`, `core.bootstrap.on_exit_signal`) so uvicorn's 25 s graceful
   drain is not spent waiting on them, and browsers reconnect to the new container with
   backoff. If a future change does add a dedicated location, it must keep both
   properties: no buffering and a read timeout above 20 s.

Cloudflare per zone: A records → VPS IP, proxied (orange); **Full (strict)** only
(Flexible = redirect loop with our port-80 301); no stray AAAA; origin locked to CF
ranges so the raw IP serves nothing; MX/TXT/DKIM independent of proxy status.

## 6. Secrets (three tiers, raghava model mapped to our stack)

1. **VPS `.env`** — **the bootstrap eight, plus the object-store credentials botocore
   reads for itself** (D-95, PLATFORM-CONFIG §4). It used to say "and nothing else", and
   an operator who followed that literally got a platform that boots, passes every
   container's fail-fast check, and cannot write one recording. Provisioning a VPS means
   writing these and only these:

   ```
   APP_ENV=prod
   DATABASE_URL=…            # host.docker.internal, the app role
   ALEMBIC_DATABASE_URL=…    # host.docker.internal, the owner role
   REDIS_URL=redis://redis:6379/0
   PLATFORM_KEK=…            # base64 of 32 random bytes — generate ONCE, back it up
   PLATFORM_KEK_RETIRED=     # empty until the first rotation
   OBJECT_STORE_ENDPOINT=…
   OBJECT_STORE_BUCKET=…
   AWS_ACCESS_KEY_ID=…        # the R2 token for the RECORDINGS bucket, not the backup one
   AWS_SECRET_ACCESS_KEY=…
   AWS_REGION=auto            # optional; `auto` is what R2 documents, and is the default
   ```

   **The three `AWS_*` lines are env-only for a THIRD reason, and it is neither of the two
   below**: nothing in this repository passes credentials to boto3 — botocore resolves
   them itself, from exactly these variable names (`workers/storage._client`,
   `infra/object-lifecycle/apply_lifecycle._client`). A value in `platform_secrets` would
   be a value the SDK never looks at, and the second consumer is a standalone script that
   runs with no database and could not read one anyway. They are not in `.env.example`
   because that file is the set a process needs to BOOT and these are not — a
   credential-less process starts perfectly well and then cannot copy a recording. What
   catches that is `/healthz/ready`, which reports both by name outside `local`, so a host
   missing them never goes green. `AWS_REGION` is genuinely optional: it defaults to
   `auto`, which is what Cloudflare R2 documents for its S3 API; set it only for a store
   that wants its own datacenter slug (a DO Spaces endpoint wants `blr1`, matching the
   host in `OBJECT_STORE_ENDPOINT`).

   **`AWS_REGION` IS THE SIGNATURE SCOPE AND HAS NOTHING TO DO WITH WHERE THE BYTES SIT**
   (D-450). R2 places a bucket permanently at its FIRST creation, from a location hint we
   have decided is **`apac`**, and there is no undo: deleting and recreating the same
   bucket NAME reuses the original placement, so a wrongly-placed bucket costs a full
   object copy to a differently-named one plus a re-apply of the lifecycle policy. Nothing
   in this repository creates a bucket, so the hint lives in a human checklist —
   `infra/README.md` §5 item 2 for the recordings bucket, `infra/backup/README.md` §8 step
   1 for the wal-g backup bucket, which is a **separate** one-shot decision on a separate
   day. Setting `AWS_REGION=apac` moves nothing and breaks everything with
   `SignatureDoesNotMatch`. And the hint is placement, not residency: R2's guaranteed
   residency feature is Jurisdictional Restrictions, whose only values are `eu`, `fedramp`
   and `us` — **no India** — which is why the legal pages say this data is stored outside
   India and must go on saying so.

   `RESEND_API_KEY` is the third env-only key and the ONLY credential that is (see the
   email block below for why). Everything else — the engine's vendor key, the Sarvam stack, the
   four `AZURE_OPENAI_*` values (D-410), the Google OAuth app and Picker settings (D-703),
   `EMAIL_PROVIDER`, Razorpay, the GST
   invoice identity, `ENGINE`, calling windows, `USD_INR_RATE`, `ALERTS_EMAIL`, all 55 of
   them — is set afterwards from `admin.whybvoice.com/ops`, live, without an SSH session
   and without a restart. *(**There are no authentication keys in that list any more.**
   This sentence led with "Clerk keys" until 20 Aug 2026; D-177 deleted the vendor and
   authentication is configured by nothing — not in the environment, not in the console,
   not in the browser. See `apps/web/.env.example`, which says the same about the two
   publishable keys that used to be build-time inputs.)* **That screen is now part of go-live** (§9): a freshly
   provisioned VPS boots into a running platform with unconfigured integrations, each of
   which refuses by name rather than pretending to work, and an operator finishes the
   configuration from a browser.

   **EMAIL IS THREE SETTINGS AND ONE EXTERNAL STEP.** Both channels that leave the
   platform by mail — hot-lead notifications to clients and operator alerts to Sri — go
   through one transport (`apps/api/core/transport.py`), and it is selected by
   `EMAIL_PROVIDER` alone. Nothing is inferred from the presence of a credential, so a
   leftover `SMTP_HOST` does not quietly keep sending:

   - `EMAIL_PROVIDER=resend` — the platform's choice. `smtp` is still selectable and is
     the escape hatch for a suspended account or a provider outage; any other name
     refuses by name (`provider_not_implemented:<name>`) rather than looking configured.
   - `RESEND_API_KEY` — **ENVIRONMENT ONLY, on every host, and the one vendor credential
     that is not console-managed.** Create it in Resend with **Sending access** scoped to
     the sender domain, not Full access: this platform only ever sends.

     The reason is not encryption, it is reach. `scripts/host_alert.py` runs on the
     DATABASE host (§2 puts Postgres on its own box), opens no database connection, and
     is what pages a human when a backup fails or a disk fills — it can only read this
     from its own environment. Given that the key is required in an environment file
     anyway, ALSO offering it in the console would be two homes for one credential, and
     the environment wins silently (`apply_platform_overrides`): an operator would rotate
     the key on a screen, see it accepted, and watch mail keep going out under the old
     one. So the console shows it, names the variable and says whether this host declares
     it — and refuses to store it. `POST /v1/ops/secrets/resend_api_key/test` still works
     on a CANDIDATE value, which is the chance to catch a wrong key before the deploy.

     `EMAIL_PROVIDER` is deliberately NOT env-only: it is a selection, not a secret, and
     switching to `smtp` during a Resend outage must not need a deploy. The api/worker
     hosts read it from the store; the database host reads it from its own
     `EnvironmentFile` alongside the key.
   - `NOTIFICATIONS_REPLY_TO` — defaults to `support@whybvoice.com`, the mailbox the
     published legal documents name. The platform cannot SEND from it (the provider
     refuses an unverified sender domain, and a public webmail domain can never be
     verified), so this is the header that gets a client's reply to a mailbox somebody
     reads. Change it and `apps/web/src/lib/legal/placeholders.ts` together — D-518.
   - `NOTIFICATIONS_FROM` — defaults to `support@whybvoice.com`, and is the sender of
     every email whose purpose has no sender of its own.
   - `SENDER_SECURITY`, `SENDER_BILLING`, `SENDER_ALERTS`, `SENDER_OPERATOR` (D-933) — the
     From address for sign-in and security mail, billing mail, lead and team alerts, and
     operator alarms. Leave them unset: one mailbox serves every purpose, each under its
     own display name (`docs/EMAILS.md` §2). Any address on the verified domain works with no
     extra DNS if a purpose is ever given its own.

   The external step is **domain verification**, and it is the one thing no setting can
   stand in for: Resend refuses a send from an unverified domain outright (403), so the
   DNS records it issues for `whybvoice.com` — a DKIM `TXT`, an SPF/`MX` pair on the
   sending subdomain, and the DMARC record if one is not already published — must be live
   and showing verified in the Resend dashboard BEFORE the first hot lead. A refusal is
   loud rather than silent: the transport logs `email_sender_rejected` at ERROR with the
   sender domain and both possible causes. `POST /v1/ops/secrets/resend_api_key/test`
   checks the key at the screen; it cannot check the domain, because it reads a status
   code and never a response body.

   **The bootstrap ordering problem, stated plainly: the console cannot configure the
   thing the console needs in order to start.** Resolution order is `os.environ` →
   `platform_settings`/`platform_secrets` → code default → refuse, so a key is only
   readable from the store by a process that already reached the store. `APP_ENV` decides
   the security posture (D-49), the two DSNs *are* the store, `REDIS_URL` carries the
   config sentinel, and `PLATFORM_KEK` decrypts every stored secret — a KEK inside the
   database it unlocks is theatre. The two `OBJECT_STORE_*` keys are here for a
   mechanical reason and are why the floor is 8 rather than §4's 6: they are REQUIRED
   `Settings` fields with no default, so `Settings()` cannot construct without them and
   the process cannot boot far enough to look them up. The console does manage them; set
   here, they display as source `env` and read-only.

   **Losing `PLATFORM_KEK` loses every stored secret.** It is not in the database, not in
   any backup of the database, and cannot be recovered from one — it belongs in the same
   offline custody as the `age` backup identity (§7, `infra/backup/README.md`). Restoring
   a database onto a host with a different KEK gives you a platform whose credentials all
   fail to decrypt. Back it up when you generate it, not later.

   **Env still wins over the store, deliberately** (§4): pasting a key into this file and
   restarting is the escape hatch for the night the console itself is what is broken.

   **voice-runtime does not receive `PLATFORM_KEK`.** All three services read this one
   file through `env_file`, but voice-runtime's `environment:` block in `compose.prod.yml`
   sets `PLATFORM_KEK` and `PLATFORM_KEK_RETIRED` to empty, and Compose ranks
   `environment` above `env_file`. It never unwraps a DEK (its config poll runs
   `with_secrets=False`), and it is the service the internet reaches. Nothing changes for
   the operator: the key is still written here once and api, workers and the `migrate`
   one-shot still read it. To check a running stack:
   `docker compose -p whyb -f compose.prod.yml exec voice-runtime sh -c 'printenv PLATFORM_KEK | wc -c'`
   prints `1` (the newline alone), and the same command against `api` prints more — a
   length, so the key itself never reaches a terminal or a scrollback.

   Never in git, never written by scripts; `vps-deploy.sh` aborts if absent, warns if it
   is not mode 600, and never prints a value. Pydantic Settings fails fast on missing
   keys, and §4 step 7 runs that check in the new image before any container is swapped.
   **Write the DSNs as the CONTAINERS see them**: `DATABASE_URL` and
   `ALEMBIC_DATABASE_URL` point at `host.docker.internal` (the host Postgres, D-26),
   `REDIS_URL` at `redis` by service name. Every Python process — including migrations —
   now runs in a container, so there is no second form of the URL and nothing rewrites
   one at deploy time. `.dockerignore` excludes `.env` so it cannot reach an image layer.
2. **DB-stored, encrypted** — console-managed vendor keys (the engine's and our speech,
   model and voice keys) go through the secrets-manager references per SEC-COMP §5. (Raghava's AES-256-GCM
   `OpsConfigSecret` pattern is the reference implementation if we self-host this.)
3. **GitHub repo Secrets/Variables** — only paths + flags for CD (no app secrets in
   GitHub; the runner reads `.env` locally).

## 7. Backups / DR (host-PG consequence — this closes the RPO gap)

D-26 (host PG) breaks OPERATIONS §5's RPO (30 min since D-928) if we only do nightly dumps.

> **STATUS: continuous backups run on the VPS; a restore has never been drilled.** The
> mechanism lives in **`infra/backup/`** — read `infra/backup/README.md` before this section.
> wal-g archives WAL to the R2 bucket `calevate-db-backups` and a verified base backup runs
> nightly, since 29 Oct 2026 (one chain on R2, no offsite copy, D-927; the state of each phase
> is at the top of `runbooks/backup-setup-vps.md`). The 18 Dec 2026 move to the WHYB Voice names
> reinstalled the units as `whyb-basebackup` and `whyb-backup-health`, and both ran green
> (`runbooks/whyb-cutover.md`, record, step 10). The restore drill
> (`runbooks/backup-restore-drill.md`) has not been run, so the RPO below is configured but
> not proven, and OPERATIONS §8 "backups verified" stays open until §9 step 9's drill passes.

What is in the repo, and where:

- **Chain A — continuous WAL archiving, wal-g → R2.** `infra/backup/postgresql-archiving.conf`
  (the `archive_command`, and the `archive_timeout` — 1800 s, D-928 — that is what actually
  bounds the RPO, 30 min, on a quiet night), `infra/backup/walg.json.template` (every secret a
  reference), `scripts/backup/basebackup.sh` (nightly base + `delete retain FULL 35`).
  REQUIRED, not optional, per D-26.
- **Chain B — nightly logical dump offsite.** `scripts/backup/dump-offsite.sh`:
  `pg_dump -Fc` + `age` encryption + `rclone` to a **non-Cloudflare** provider, plus the
  Redis RDB and a sha256 evidence JSON — raghava's `dr-backup-offsite.sh` pattern with the
  schedule actually installed (`infra/backup/systemd/*.timer`), which is the gap their
  script documents and does not close.
- **Failure visibility.** `scripts/backup/backup-health.sh` every 15 minutes: four checks
  chosen so each covers the previous one's blind spot, including the PostgreSQL behaviour
  that an archiver killed by a signal or exiting above 125 is *not* recorded in
  `pg_stat_archiver`. Plus `OnFailure=` on every unit and `Persistent=true` on the nightly
  timers. `scripts/backup/notify.sh` is the single seam to a real alert sink.
- **Restore and drill.** `runbooks/database-restore.md` (PITR to a chosen instant, with the
  verification that proves it worked and the erasure re-application that a restore makes
  necessary) and `runbooks/backup-restore-drill.md` (quarterly, alternating chains,
  recordable — OPERATIONS §6, evidence committed to `docs/evidence/`).
- **Pre-deploy dumps — the one statement of their retention.** `whyb-predeploy-backup`
  writes `/var/backups/whyb/pre-deploy-<UTC %Y%m%dT%H%M%SZ>.dump` before every deploy and
  two rules prune them: that script keeps its newest 10 each time it writes one (the disk
  ceiling, so a burst of deploys holds at most 10 even when all are under 14 days old), and
  `scripts/backup/prune-predeploy-dumps.sh`, run by `basebackup.sh` after a successful push,
  deletes any outside the newest 5 that is older than 14 days. A dump is therefore kept while
  it is among the newest 10 AND (among the newest 5 OR under 14 days old); where the nightly
  base backup is not installed only the first rule runs. Both select by that exact name and
  nothing else, so a dump made by hand under any other name (`move.dump`, the older hand
  deploy's `pre-<sha>-<date>.dump`) is never deleted by either: it holds every client's data,
  so whoever made it deletes it once it has served its purpose.
- **Retention: 35 days on both chains**, and that number is a data-protection commitment
  rather than a storage knob — see `infra/backup/README.md` §6–§7 for why, and for the DPDP
  consequence that erasure cannot reach into a backup. **It needs a decision-log entry.**
- **Daily host hygiene — BUILT, and it is a systemd timer.** `infra/hygiene/` (units, the
  journald cap) plus `scripts/deploy/host-hygiene.sh` (the job). Read
  `infra/hygiene/README.md` before this line; it is the authority on what the job does and
  on what has never been run. It prunes our compose project's stopped containers, dangling
  images and the build cache, flushes `whyb-web`'s pm2 logs, prunes the pnpm store and
  trims the runner's `_diag`, then reports disk and alerts through the same
  `scripts/backup/notify.sh` seam as the backup chain. Three corrections to the pattern it
  is adapted from, all named in the teardown (§8.6): **it never touches the runner's
  `_work`** — that is a CI job's staging area and deleting it from a timer deletes it under
  a running job; **it takes the deploy's lock**, and skips the day rather than racing a
  build; and **its prunes are scoped to our compose project**, so an operator's dev
  containers survive. The journal is bounded by a `SystemMaxUse=` drop-in rather than
  vacuumed daily, which is both a property instead of a repair and the reason this unit
  needs no privilege at all (§11).

**Systemd timers, not cron** — a deliberate departure from the raghava playbook. cron's
failure mode is mail to a mailbox nobody reads; `OnFailure=` gives a failed run somewhere
to go, `Persistent=true` catches up a night missed to a reboot instead of skipping it in
silence, and `systemd-analyze verify` checks the unit in CI-like fashion. For a mechanism
whose entire purpose is that silence is never mistaken for success, that is the difference
that matters.

**Tool choice re-validated (Aug 2026), and §7's open question now answered.** wal-g remains
the right pick for object-storage PITR — it pushes straight from the DB host to
S3-compatible storage with no backup server or local staging, which suits a single-VPS
topology. On the pgBackRest claim this section previously flagged as unverified: it was
**true and is no longer current**. pgBackRest was archived on 27 April 2026 after Crunchy
Data's sale ended its sponsorship, and was then rescued in May 2026 by a coalition of
sponsors (AWS, Supabase, Percona, pgEdge, Tiger Data, Eon). Still secondary sources
(percona.community, 28 Apr 2026), so still not first-party — but the conclusion is
unchanged and the *reason* recorded here was wrong: stay on wal-g because it fits the
topology, not because the alternative is dying.

**⚠ Vendor concentration — the mechanism now implements the fix, it is not applied.** The
edge (Cloudflare) and the WAL archive destination (Cloudflare R2) are the same vendor and
the same account. A credential compromise or account suspension takes out the front door
and the backups together, which is exactly the scenario backups exist for. Therefore:
- wal-g → R2 stays, but in **its own bucket with its own scoped token**, not the recordings
  bucket — a token that can write backups must not be able to read recordings, and the
  recordings lifecycle policy (`infra/object-lifecycle/policy.json`) must not be able to
  expire a backup.
- ~~The nightly `pg_dump` + Redis RDB offsite copy on a different provider~~ — **not
  installed: the founder chose one chain on R2 (D-927, 29 Oct 2026) and accepted that a
  Cloudflare-account event loses every backup.** `dump-offsite.sh` stays in the tree,
  uninstalled.
- Additionally: **an R2 bucket lock on the backup prefix (30 days)** so a stolen write token
  cannot destroy the archive it can write to. Bucket locks take precedence over lifecycle
  rules and indefinite locks cannot be removed — never use `--retention-indefinite`.
- Restore drills prove the R2 PITR path every quarter (the only chain, D-927). A backup
  nobody has restored from is a hypothesis, not a backup.

**The largest unverified assumption**, called out here because it can invalidate chain A:
**wal-g has never been run against R2 by us.** R2's multipart implementation has a
documented history of rejecting uploads other S3 clients accept (Barman, s3fs, rclone and
the Docker registry all carry open issues), and wal-g #1639 records `backup-push` hanging at
full CPU after an S3 409. If the first hand-run `backup-push` (§9 step 9) hangs or fails,
chain A moves to the offsite provider and the vendor-concentration problem inverts. Find
this out on day one, not during a restore.

## 7a. Self-serve exposure (D-34 — this doc predates it)

Until D-34 the platform had **no public write surface**: every account was created by us,
so the internet could only reach a login page. Self-serve signup changes that, and the
single-VPS topology means one abusive account contends for the same CPU, Postgres and
Redis as client #1. The infra half of R-11 lives here; the product half is in
SECURITY-COMPLIANCE.

**Newly public, therefore newly attackable:** signup, org-create, credit top-up
(Razorpay callback), and the **lead-intake endpoint** — which by design accepts an
unauthenticated POST from a customer's website or ad platform, so it is internet-facing
with a per-agent token and nothing else.

Required before self-serve opens. This list used to say "all at the Cloudflare edge,
which we already run", and that is no longer where most of it lives: D-131 built the
app-level half in `apps/api/core/ratelimit.py` and D-144 finished it. What is still
external is marked **[edge]** and is a Cloudflare dashboard change, not a code change.

- **Rate limits** on `signup`, `org-create`, and per-token limits on lead intake — **in
  the repo now.** `PROFILES["auth"]` bounds `POST /v1/auth/signup` per minute and
  `tenancy/signup.py`'s hourly quota bounds it per identity and per real caller address
  (`SIGNUPS_PER_USER_PER_HOUR`, `SIGNUPS_PER_IP_PER_HOUR`), failing CLOSED when Redis is
  gone because nothing else bounds an unattended tenant factory. Lead intake is
  `PROFILES["webhook_ingest"]`, keyed on the `webhook_id` in the path — which is the
  per-*source* dimension this bullet asked for, since the caller is a customer's server
  and its address is not a tenant. **[edge]** zones stay as the outer bound (§5).
- **Bot protection (Turnstile) on signup only.** Never on lead intake: it is a
  machine-to-machine endpoint and a challenge there silently breaks a client's funnel.
  **[edge]** — nothing in the repo can turn this on.
- **WAF + DDoS** stays on for `app.` and `api.`. `hooks.whybvoice.com` keeps its
  never-gated policy (§5) — engine webhooks must not meet a challenge page. **[edge]**.
- **Per-tenant resource ceilings enforced in-app, not just at the edge.** Three of them
  exist: the per-tenant REQUEST ceiling (`LimitProfile.per_tenant`, charged in
  `core/auth.charge_tenant_quota` at the first instant the tenant is a verified fact
  rather than a header a stranger typed), the spend cap checked pre-dispatch
  (`spend_state`, fail-closed) and the concurrency cap. Edge limits protect the box; only
  app-level caps protect *client #1 from tenant #47*, and the edge structurally cannot do
  per-tenant at all because it keys on `$binary_remote_addr` and one SMB behind one NAT
  is the ordinary case.
- **A noisy-neighbour budget**: workers already run in Compose, so cap the ARQ worker
  concurrency rather than letting a bulk campaign saturate the host and starve the
  webhook receiver's <500ms ack.

**Sizing.** §2's "≥4GB RAM + 2GB swap" was derived from `next build` peaking >2GB on a
single-tenant box. With Postgres, Redis, three Python services, and self-serve traffic on
one VPS, treat **8GB as the practical floor** once self-serve opens, and move `next build`
off the production host (build in CI, ship the artifact) rather than buying RAM to survive
a build. Revisit when real concurrency numbers exist (pilot gate 13).

## 8. Observability on the VPS

Sentry is hosted (TRD §2) — nothing to run on the VPS for it, and the Langfuse/PostHog
configuration that used to sit beside it was removed rather than wired (D-49).

> **"Nothing to run" is true and used to read as "configured" when it could not be.**
> `sentry-sdk` appeared in `pyproject.toml` only as a mypy override and not once in
> `uv.lock`, while `core/observability.py` guarded its import with
> `except ImportError: log.warning("sentry_dsn_set_but_sdk_missing")`, `sentry_dsn` was a
> real `Settings` field, and the ops console offered `sentry_` as a managed prefix. So an
> operator set the DSN on the go-live screen, the screen accepted it, and error reporting
> stayed off with one warning in a log nobody was reading yet — the fallback branch was
> the only reachable one.
>
> **It is now installed in the server image, and the switch is `SENTRY_DSN`.** The root
> `Dockerfile` runs `uv sync --frozen --no-dev --group errors` (D-667): the sync target is
> the workspace ROOT, whose `dependencies` are exactly `whyb-api`,
> `whyb-voice-runtime` and `whyb-workers`, and `errors` is a root
> `[dependency-groups]` entry holding `sentry-sdk`. Not `--package`, because
> a member target refuses a root group and a repeated `--package` needs uv 0.9.8 while the
> image pins 0.8.17. It stays a group rather than a member's runtime dependency so that no
> member's list carries it and voice-runtime's boot graph (hard rule 3) is unchanged —
> `init_observability` imports the SDK only when a DSN is set. Development and CI install
> the same group with `uv sync --all-packages --group errors`. There is no host-side
> install: §2 puts no Python on the host. A deployment without `SENTRY_DSN` has no error
> reporting and the boot line names it; what notices a failure either way is OPERATIONS
> §4's alerts and the health endpoints below.

Operator
alerts leave the VPS by whichever transport `EMAIL_PROVIDER` names — `resend` (the
`RESEND_API_KEY` secret plus a verified sender domain) or `smtp` (a host) — plus
`ALERTS_EMAIL`, or nobody is told. Neither one is selected by a stray credential:
`EMAIL_PROVIDER` is the single decision, and a deployment that sets none logs
`alert_delivery_has_no_transport` at boot with the reason, which is precisely so this is
not discovered at 3am.
Their Prometheus SLO-rules + promtool-in-CI pattern is the reference for when we add
metrics endpoints (M2+); adopt the recording-rule + burn-rate-alert structure for our
SLOs (pipeline lag, webhook ack, dashboard p95). Until then: health endpoints +
OPERATIONS §4 alerts (email/WhatsApp) carry the load.

## 9. Go-live order (maps to their phases 6–14)

1. VPS baseline (§2) → 2. DNS zones in Cloudflare (grey first) → 3. host PG + the two
roles + the database + `max_connections = 200` (§2a) — **exact sequence in 3a below,
because a migration will otherwise create the app role for you with a password that is in
this repository** → 4. clone repo, place `.env` from the secrets manager AND
`apps/web/.env.local`, export the nginx four (4a below), first manual deploy —
**`scripts/vps-deploy.sh --dry-run --all` first, then `--all --no-pull`**, attended,
working through §4d's six hand-first items →
5. nginx + TLS, **in the order 5a gives**, because the obvious order deadlocks →
6. flip Cloudflare orange + Full (strict), verify with `dig +short` (CF IPs) and the
525 checklist → 7. install runner + repo Secrets/Variables **exactly as §3a lists them**,
**the privileged scripts and
the hygiene timer (9.7a)**, **and only now set `VPS_DEPLOY_ENABLED=true`** → 8. one full CD cycle
(push → CI → auto-deploy) verified green, **then the rollback drill of §4d step 7** → **9. backups (below — the longest step, and
the one this order previously assumed away)** → 10. ~~configure Bolna per-agent webhook URLs and verify the source-IP
allowlist~~ WITHDRAWN by D-639 (that first Bolna adapter and its allowlist were deleted); the engine's
configuration is §12 and setting it up is `runbooks/bolna.md` → 11. pre-launch checklist (OPERATIONS §8).

### 9.3a Step 3 in full — the two roles, and why the sequence is written out

Two roles, never one. The **owner** role runs migrations (`ALEMBIC_DATABASE_URL`): DDL,
policies, triggers, `GRANT`. The **app** role is what every service connects as
(`DATABASE_URL`) and is `NOSUPERUSER NOBYPASSRLS` — hard rule 1's tenant isolation is only
real if the role serving requests cannot bypass a policy, and a superuser bypasses FORCEd
RLS entirely.

**Do this before the first `alembic upgrade`.** Revision `05bba2f3c19c` contains
`CREATE ROLE whyb_app LOGIN PASSWORD 'whyb_app' … IF NOT EXISTS` — a local-dev
default, and its own comment says "staging/prod set it from the secrets manager". Nothing
enforces that. If the role does not already exist when migrations run on the VPS, the
migration creates it, and **the production app role's password is then a string committed
to this repository**, reachable from a Docker-published port that ufw does not filter (§2).
The `IF NOT EXISTS` guard makes the migration safe only for a human who went first.

```sh
# As the postgres superuser on the VPS. Both passwords come from the secrets manager —
# generate them there first; do not type one you can remember.
sudo -u postgres psql -v ON_ERROR_STOP=1 <<'SQL'
CREATE ROLE whyb      LOGIN PASSWORD '<owner-password-from-secrets-manager>'
    NOSUPERUSER NOCREATEROLE CREATEDB;
CREATE ROLE whyb_app  LOGIN PASSWORD '<app-password-from-secrets-manager>'
    NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
CREATE DATABASE whyb OWNER whyb;
SQL

# Schema privileges, as the OWNER, in the new database. PostgreSQL 15+ no longer grants
# CREATE on `public` to PUBLIC, so without this the app role cannot even resolve the
# schema; CI does exactly this line before it migrates.
PGPASSWORD='<owner-password>' psql -h 127.0.0.1 -U whyb -d whyb -v ON_ERROR_STOP=1 \
  -c "GRANT ALL ON SCHEMA public TO whyb_app;"
```

Then `pg_hba.conf`: containers reach host Postgres over the Docker bridge, so it must admit
that CIDR (`172.16.0.0/12` covers the default bridge pools) with `scram-sha-256`, and
`listen_addresses` must include the bridge gateway. Set `max_connections = 200` in the same
edit (§2a's budget totals ~101 against a default of 100) and restart once.

The migration's own `GRANT`s (usage on `public`, DML on all tables, and the matching
`ALTER DEFAULT PRIVILEGES`) then apply to the role you created rather than to one it
invented. **Verify before deploying**: `\du` shows `whyb_app` with no attributes, and
`SELECT rolbypassrls FROM pg_roles WHERE rolname='whyb_app'` is `f`.

### 9.4a Step 4's exports — four variables that are not in `.env` and never will be

`render_nginx` substitutes `ROOT_DOMAIN`, `TLS_LIVE_DIR`, `ORIGIN_CERT_PATH`,
`ORIGIN_KEY_PATH` (plus `ACME_WEBROOT`, which has a working default). None is a `Settings`
field and the deploy script never sources `.env` — they are hostnames and paths, exported
in the operator's shell:

```sh
export ROOT_DOMAIN=whybvoice.com
export TLS_LIVE_DIR=/etc/ssl/whyb/live
export ORIGIN_CERT_PATH=/etc/ssl/whyb/origin.pem
export ORIGIN_KEY_PATH=/etc/ssl/whyb/origin.key
```

CD supplies the same four from repo Variables (`.github/workflows/deploy.yml`); the human
first-deploy path had nothing, and the deploy discovered them at the last step — after
migrations and all three swaps. `preflight_plan` now refuses at the start, and
`--dry-run --all` refuses too, which is why the dry run comes first.

Step 4 also places **`apps/web/.env.local`** by hand from the secrets manager. It is a
second file because Next reads `.env*` from the PACKAGE directory and inlines every
`NEXT_PUBLIC_*` at BUILD time; a missing key there compiles to the empty string and ships
a console whose API base is the visitor's own localhost, behind a page that answers the
health poll 200.

### 9.5 note — the origin lock is `geo` + `map`, never `allow`/`deny`

The obvious construction pairs each Cloudflare range as `set_real_ip_from X; allow X;`
inside one snippet, on the reasoning that a single list cannot drift from itself. **It
refuses every visitor.** nginx's realip documentation says `set_real_ip_from` "changes the
client address for all places where the client address is used, including the access
module", and realip runs before the access phase — so `allow`/`deny` compares Cloudflare's
ranges against the address out of `CF-Connecting-IP`, i.e. the VISITOR's, which never
matches, and the closing `deny all` takes everything (nginx trac #1418).

It fails in the shape of a working lock: direct-to-IP is refused, which is what the config
promises, and so is every real request, with the identical 403. On this deployment it was
found by the first administrator clicking a valid single-use setup link.

So the decision is `geo` on **`$realip_remote_addr`** — the peer realip preserves — in
`infra/nginx/origin-trust.conf.template` at http scope (`geo` and `map` are not valid in a
snippet), and `snippets/whyb-origin.conf` keeps only the real-ip restoration plus
`if ($whyb_origin_denied) { return 403; }`. Loopback is judged separately on
`$remote_addr`, because a local request rewrites nothing and what `$realip_remote_addr`
holds in that case is not settled by the documentation — the deploy's own health poll goes
through that arm and is not the place to find out.

Both files carry the ranges and both carry a `CLOUDFLARE_IPS_UPDATED` stamp;
`check_cloudflare_ip_age` reads each, and `tests/nginx_origin_trust_test.py` fails if the
two lists diverge. That is the guarantee the paired-lines layout was reaching for, kept
somewhere it works.

### 9.5a Step 5 in full — the certificate order, which is not the obvious one

> **Production does not use this since 23 Nov 2026 (D-1037).** Let's Encrypt is retired and its timer off;
> `TLS_LIVE_DIR` is `/etc/ssl/whyb/live`, the Cloudflare Origin certificate for `*.whybvoice.com`. What
> follows is for a host that must hold a publicly trusted certificate.

The obvious order deadlocks: `certbot certonly --webroot` needs nginx serving
`/.well-known/acme-challenge/`, that location lives in `whyb-site.conf`, and that file
references `${TLS_LIVE_DIR}/fullchain.pem` in all three server blocks — so `nginx -t`
fails on a missing certificate, so nginx will not load the config that would let certbot
obtain it.

Break it with the certificate that needs no ACME:

1. **Cloudflare Origin CA first.** Issue a `*.whybvoice.com` origin certificate from the
   Cloudflare dashboard (15-year life, trusted by Cloudflare only) and place it at
   `ORIGIN_CERT_PATH`/`ORIGIN_KEY_PATH`, mode 0600, owned by root.
2. **Install `000-default.conf` alone** and reload. It listens on 80 and 443 as
   `default_server`, uses the origin certificate, and returns 444. This is also §10's
   first lesson: a certless `default_server` is what turns a healthy origin into
   Cloudflare 525.

   ⚠ **Its 444 is inside `location /`, and that is load-bearing rather than stylistic.**
   Because this block is the only port-80 listener loaded during issuance, it is also the
   block that has to serve `/.well-known/acme-challenge/` — so it carries a `^~` location
   for the webroot. A `return 444` written at SERVER scope, which is how this template
   originally shipped, is executed by ngx_http_rewrite_module in the server rewrite phase,
   **before nginx selects a location**: it fires for the challenge too, and step 3 fails
   with an empty response on a config that passes `nginx -t` cleanly. `tests/
   nginx_default_server_acme_test.py` fails if the `return` is ever hoisted back out.
3. **Obtain the Let's Encrypt certificates while only that file is loaded, WITH the
   renewal hook attached in the same command.** Its port-80 `default_server` answers the
   challenge for all four names:

   ```sh
   certbot certonly --webroot -w /var/www/certbot --cert-name whybvoice.com \
     -d whybvoice.com -d www.whybvoice.com \
     -d admin.whybvoice.com -d app.whybvoice.com -d api.whybvoice.com -d hooks.whybvoice.com \
     --deploy-hook "systemctl reload nginx"
   ```

   **Six names, and `--cert-name` is not cosmetic.** `TLS_LIVE_DIR` is
   `/etc/letsencrypt/live/whybvoice.com`; without the flag certbot names the lineage
   after the FIRST `-d` and the rendered config points at a directory that never exists.
   The apex and `www` are in the same lineage rather than served from the Cloudflare
   Origin CA cert that also covers them: that certificate exists for one job (a certless
   `default_server` is Cloudflare 525), and using it for a second is two mechanisms for
   one problem — one certificate, one renewal, one hook.

   `certonly`, never `--nginx` — that plugin rewrites templated config (§5). The
   `--deploy-hook` is part of issuance rather than a later step because a later step is
   where it does not happen; step 5 is why it is not optional and how to prove it fires.
4. **Now install `whyb-site.conf` + `whyb-rate-zones.conf` + the snippets**,
   `nginx -t`, reload. `TLS_LIVE_DIR` now exists, so the test passes.
5. **The renewal deploy hook — what step 3 attached, and why it is not decoration.**

   **Why it is not optional.** `certonly` deliberately never touches nginx (§5, §10 —
   `--nginx` rewrites templated config), which means a renewed certificate is a new file on
   disk that the running server has not read. certbot's own timer renews at ~day 60 and
   says nothing; nginx keeps serving the old certificate until something else reloads it,
   and the next reload is whenever logrotate or a deploy happens to run. On a 90-day
   certificate that is a 30-day fuse ending in an expired certificate on a live edge. This
   repository had the hook nowhere at all (`docs/evidence/raghava-deploy-teardown.md` §6.2,
   §9 row 15).

   **What `--deploy-hook` does, exactly**: certbot saves it into the lineage's renewal
   configuration as `renew_hook = …` in `/etc/letsencrypt/renewal/<lineage>.conf`, so every
   later `certbot renew` runs it — the flag is passed once, at issuance, and is not needed
   again. It runs ONLY when a certificate is actually issued or renewed, which is what
   separates it from `--post-hook` (every invocation) and from `--pre-hook`.

   `--deploy-hook` rather than dropping a script in `/etc/letsencrypt/renewal-hooks/deploy/`
   — both work and the directory form is the better answer on a host with many lineages,
   because the flag form runs **once per renewed certificate** and would reload nginx once
   per lineage. We have exactly one lineage covering all four names (one `certonly`, four
   `-d`), so the flag form fires once, keeps the intent in the command that created the
   certificate, and leaves nothing to be separately installed and separately forgotten.

   *Pass conditions*, and there are two because the obvious one does not test the hook:
   (a) `grep renew_hook /etc/letsencrypt/renewal/admin.whybvoice.com.conf` shows the reload;
   (b) `certbot renew --dry-run` succeeds. **A plain `--dry-run` does NOT run deploy hooks**
   — that is documented certbot behaviour, not a bug — so proving the hook fires needs
   `certbot renew --dry-run --run-deploy-hooks`, which runs them against the currently
   active certificate. That flag is present in current certbot (user guide, 5.7.0) and
   absent in 2.6.0; **the release that introduced it is not verified here**. If the
   installed certbot rejects it, prove the hook by running `systemctl reload nginx` by hand
   and confirming the edge stays up — do not record the plain dry run as evidence the hook
   works, because it is not.

   Sources (accessed 17 Aug 2026): certbot User Guide 5.7.0, "Renewing certificates" and
   "Pre and Post Validation Hooks"; certbot issue #6180 (`--deploy-hook` is undocumented in
   the `certonly` reference and does save `renew_hook`); Let's Encrypt community thread
   "Missing --run-deploy-hooks option in Certbot 2.6.0".
6. Only then flip Cloudflare to orange + Full (strict) — step 6 of §9.

`NGINX_AUTO_RELOAD` stays unset for this whole pass: the deploy renders the files and
prints the install commands, and a human installs them in the order above having read
them. (The automated path backs up and restores on a failed `nginx -t` — in
`whyb-nginx-apply`, §11 — but the first pass is the one where reading the config
matters most, and it also comes before the privileged scripts are installed at all: those
land at step 7, §9.7a.)

**Step 4 places §6 tier 1 — the bootstrap eight plus the two object-store credentials;
the other 55 keys are step 10a.** After the first deploy the platform is running and its
integrations are unconfigured —
each refusing by name, none pretending to work. Open `admin.whybvoice.com/ops` and set
them: engine (`pipecat` and the values §12 lists), the Sarvam extraction key, the four `AZURE_OPENAI_*` values
(resource, key, deployment, model — D-410), `EMAIL_PROVIDER`
plus its credential (`RESEND_API_KEY` for `resend`, `SMTP_*` for `smtp`) and
`ALERTS_EMAIL`, `USD_INR_RATE` (the FALLBACK rate, since D-475: vendor costs normally
convert at the reference rate `apps/workers/fx_pull.py` pulls every five minutes, and
this value is what they convert at while that pull has nothing fresh — still worth
setting accurately, and still `on_restart`), and the GST invoice identity when the
entity exists.
`POST /v1/ops/secrets/{key}/test` asks the vendor a cheap authenticated question before a
credential goes live, so a wrong key is refused at the screen rather than at the first
call. `GET /v1/ops/config` is also the pre-launch audit: it shows every key with its
source, so "is anything still on a code default in production" is one screen rather than
an SSH session — worth reading before ticking OPERATIONS §8.

**But the ops console has a door, and step 4 is also where somebody is given a key.**
`admin_users` is the allowlist the entire admin realm resolves against, it is
ops-managed and reconciled from nothing at all (the file that used to say so,
`core/clerk_identity.py`, went with the vendor at D-177 — the design statement survives
it and is now simply true by construction: there is no upstream to reconcile FROM), and
**nothing in this repository ever inserted a row** — not `seed.py`,
not the deploy script, not any migration. So a fresh deploy came up green with an empty
table and every admin request 403ing: no organization creatable, no platform setting
writable, no KYC record verifiable, and no way to reach the screen the paragraph
above sends you to. It fails closed, so this was never a security hole; it was a
deployment with no way in. After the first `vps-deploy.sh` run, once per host:

```sh
# ON THE VPS: through the IMAGE, because §2 puts no Python and no uv on the host and the
# `uv run` form this block used to carry therefore could not run there at all (D-188).
# `--no-deps` so this never starts redis; `--rm` so it leaves nothing behind. Verified end
# to end against a scratch database, including the no-mail-provider path below.
docker compose -p whyb -f compose.prod.yml run --rm --no-deps \
  --entrypoint python api -m scripts.bootstrap_admin \
  --email ops@yourdomain.example --role superadmin --name "…"

# ON A DEV BOX, where the venv exists:
DATABASE_URL=… ALEMBIC_DATABASE_URL=… uv run python -m scripts.bootstrap_admin \
  --email ops@yourdomain.example --role superadmin --name "…"
```

**It needs `AUDIT_CHAIN_SECRET`, and that is a BOOTSTRAP ORDERING rather than a
preference (D-188).** Creating the first operator writes the `auth.admin_bootstrapped`
audit row, and the hash chain refuses to sign without a key outside `local` — the script
stops with `hmac_key_missing` before it touches the database. The key is normally
console-managed (`platform_secrets`), and on a fresh host **the console cannot be the
answer**: reaching it needs an operator, and creating one needs this key. So on the first
run it comes from the environment, which beats the store by design (D-95's
`env → db → default → refuse`). The compose form above reads `.env`, so add it there
alongside the bootstrap eight and leave it there — `IDEMPOTENCY_SCOPE_SECRET` and
`IMPERSONATION_GRANT_SECRET` are the same shape and `/healthz/ready` names all three
until they are set.

**BOTH URLs, and they are different roles.** `ALEMBIC_DATABASE_URL` is the owner role,
because this writes the operator allowlist and the app role has no business holding write
access to it. `DATABASE_URL` is the app role, because `auth_credentials` and
`auth_email_tokens` are FORCE-RLS'd against `app.auth`, a GUC set on the application
connection.

**What it does (D-171):** creates the `admin_users` row with NO password and mails a
**single-use setup link that expires in 60 minutes**. The operator opens
`https://admin.whybvoice.com/auth/admin/bootstrap?token=…`, sets a password, and is then a working
administrator. **The link is also printed to stdout**, deliberately — a deployment whose
mail provider is not configured yet must still be able to acquire its first operator, and
the mail credentials are themselves stored by an operator, in the console. No password is
ever generated, printed or defaulted anywhere.

**If the link expires, run the command again.** That is the supported recovery and it is
safe: re-running before anyone has set a password re-issues a fresh link for the SAME row
(and retires the previous link), so it is a resend rather than a second account.

**Once any operator holds a password the script REFUSES** with `already_bootstrapped`, and
there is no `--force`. Adding further operators is an ordinary audited act in the admin
console, where an existing operator vouches for the next one. A flag that minted an
unattached administrator from a shell would be reachable by anyone who has ever held
database credentials — a contractor, a restored backup, a compromised CI runner — which is
exactly the back door this is designed not to be.

Both halves are audited: `auth.admin_bootstrapped` when the link is minted (naming the
address) and `auth.admin_bootstrap_completed` when the password is set. This is the most
privileged act in a deployment's life and it leaves a record of when and to whom.

*(This used to take `--clerk-user-id`. Clerk is gone — D-170 — so there is no vendor
dashboard in which to make the first account, and that flag was deleted rather than
deprecated: it cannot work, and a flag that cannot work is worse than one that is absent.)*

**Step 9 in full — `infra/backup/README.md` §8 is the ordered checklist; the shape of it:**
create the R2 **backup** bucket **with location hint `apac`** (one-shot, and a
separate one-shot from the recordings bucket — D-450) + a token scoped to it alone →
install wal-g (v3.0.8,
Jan 2026) → place `/etc/wal-g/walg.json` from the template with real values from the
secrets manager → `wal-g backup-list` (this is the first moment anyone learns whether
wal-g and R2 actually agree — **budget for it failing**) → confirm `SHOW data_checksums`
is `on` → install the archiving drop-in and **restart** PostgreSQL (`archive_mode` and
`wal_level` need one) → first `backup-push --verify` by hand, watched → install the
base-backup and health timers (no offsite dump, D-927) → apply the R2 bucket lock (30 days, never indefinite) →
**run `runbooks/backup-restore-drill.md` end to end.** Until that drill has passed once,
"backups verified" on the OPERATIONS §8 pre-launch checklist cannot be ticked, because
what exists is a backup system we believe in rather than one anyone has recovered from.

### 9.7a Step 7's other half — the privileged scripts and the daily timer

Step 7 is where the runner account stops being a login and starts being the thing that runs
every merged pull request. That is the moment its privileges must already be decided, and
they are: **one sudoers grant, one root-owned script, no arguments** (§11,
`infra/privileged/README.md` §2 for the exact install commands and §5 for the five pass
conditions). Two of those pass conditions are worth repeating here because they are the ones
an operator skips:

- `sudo -l -U <deploy-user>` must LIST the script. If it lists nothing, the policy file is
  being ignored — sudo silently skips any name in `/etc/sudoers.d` containing a `.`.
- `sudo -n /usr/local/sbin/whyb-nginx-apply --help` must be refused **by sudo**, before
  the script runs. That is the argument restriction working.

Then the hygiene timer (`infra/hygiene/README.md` §5): install the unit and timer, run
`systemd-analyze verify`, install the journald cap, and run the job once by hand. It is
placed here rather than with the backups because it shares the deploy's lock — installing it
before there is a deploy to lock against proves nothing.

**`NGINX_AUTO_RELOAD` stays unset until all of that is done and step 5's certificate order
has been walked by hand.** The first nginx install is the one where reading the config
matters most (§9.5a), and the privileged path is for every deploy after it.

## 10. Known raghava lessons to NOT relearn (their HARDENING_HISTORY, our checklist)

- 525 on healthy origin = certless `default_server` (SNI-less strict validation).
- `certbot --nginx` destroys templated config; `certonly` only.
- Maintenance gate: `if` in rewrite phase can't see auth_request vars; two-hop
  error_page dies on `recursive_error_pages off`; single-hop `=503` is the pattern.
- `auth_request` buffers request bodies → big uploads 500; exempt upload locations +
  `proxy_request_buffering off`.
- Health windows sized for migrate-on-boot (90×2s), or operators learn to ignore red.
- Docker Dead-container tombstones break compose recreate; sweep before up.
- One runner directory per project; never copy a configured runner.
- Parallel docker builds OOM 4GB hosts; build serially; swap mandatory.
- Redis never publishes host ports; unique passwords per service.
- Wildcards in a sudoers argument position are a root escalation, not a convenience: sudo
  matches the argument list as one string and the wildcard spans `/` and words (§11).
- A daily cleanup that is not synchronised with the deploy will eventually delete something
  a deploy is using; and one that prunes host-globally on a host with a second compose
  project will eventually delete somebody's debugging session (§7).
- `certonly` never reloads nginx, so a renewed certificate is invisible until something
  else does — attach `--deploy-hook` at issuance (§9.5a).

## 11. Privilege on the host (D-167)

**The deploy account holds exactly one root grant, and it takes no arguments.**
`infra/privileged/` is the authority — the policy, the script it names, the install
procedure, and the five things a human must prove. This section is the summary and the
reason.

`docs/evidence/raghava-deploy-teardown.md` §8.3 found the reference host granting its runner
`NOPASSWD: /usr/bin/rm -rf /var/lib/docker/containers/*` and two `cp` grants with wildcards
on both sides. **sudo matches a command line as one concatenated string and a wildcard in it
spans `/` and words**, so the first grant permits deleting any path on the box and the
others permit writing any file into `/etc/nginx` from a world-writable source — held by the
account that runs code from every merged pull request. That is not a hardening detail to
copy carefully; it is the pattern to invert.

Ours:

| | |
|---|---|
| **What is granted** | `whyb ALL=(root) NOPASSWD: /usr/local/sbin/whyb-nginx-apply ""` — and nothing else. The trailing `""` is sudoers for "may be run only with an empty argument list". |
| **How variation travels** | a fixed staging directory (`/var/lib/whyb/nginx-staging`) that the root script validates: no symlinks, no subdirectories, no non-regular files, one basename shape, and an owner and mode it checks before reading anything. |
| **Why the script is root-owned in `/usr/local/sbin`** | a script the caller can rewrite is a command the caller can construct. `/var/www/whyb` is rewritten by every deploy, so nothing privileged may live there. |
| **What is refused** | `rm` under `/var/lib/docker` at any path (§4 step 4 refuses with the command instead), `systemctl restart docker`, a bare `systemctl reload nginx`, anything for the hygiene timer, and `certbot`. |
| **What this does NOT claim to contain** | `docker` group membership, which §2 grants and which is root-equivalent by design. The policy neither worsens it nor is excused by it; what the policy governs is the one action that is not Docker. |

**It is installed, and a deploy does not update it.** The runner's deploys install nginx config through it
(`NGINX_AUTO_RELOAD=1`). When a release changes `infra/privileged/`, a human installs the new files again
(`infra/privileged/README.md` §2).

## 12. The voice engine: configuration

`ENGINE=pipecat`, our own call loop (`apps/voice-worker`) with Plivo as the carrier, is the
production engine (D-1125); Bolna (`ENGINE=bolna`) is the backup engine, kept ready and selectable,
and `fake` is for tests (D-1097, D-1124). Our loop is set up by `runbooks/carriers.md` and
`runbooks/voice-worker.md`, Bolna by `runbooks/bolna.md`, and moving every agent from one to the
other by `runbooks/engine-switch.md`. On both, the call runs on our own keys: Sarvam hears
(`OWN_STACK_STT_MODEL`), our Gemini answers, Clear speaks on Sarvam
(`OWN_STACK_CLEAR_TTS_MODEL`) and Studio on Cartesia (`OWN_STACK_STUDIO_TTS_MODEL`). Bolna vendor
facts cite `bolna-findings/snapshots/2026-12-02/` (VERIFIED-VENDOR-DOCS).

| Variable | Read by | Where it comes from | What it is for |
|---|---|---|---|
| `ENGINE` | api, workers, voice-runtime | the VPS `.env` for where a server starts, then Switch engine in the console, whose choice wins (D-1121) | `bolna` selects `apps/api/engine/bolna.py`, `pipecat` our own loop. `thinnest` is no longer an engine: the deploy refuses a `.env` that names it (`engine_retired`, §12a). |
| `CARRIER` | api, workers | ops console (**Phone carrier for new numbers**), default `plivo` | The carrier our own loop searches and rents NEW numbers on: `plivo` (production, D-1125) or `exotel`. A number held stays on the carrier its handle names (`pipecat:plivo:…`, D-1112). |
| `PLIVO_AUTH_ID` / `PLIVO_AUTH_TOKEN` | api, workers | Plivo's console home page; the ID in Platform configuration, the token in Credentials and keys after **Test with the vendor** (`runbooks/carriers.md`, Plivo) | Our loop's numbers, dials and hand-overs on Plivo; with Bolna connected to the same account, also what ends a connected Bolna call and forwards a held line. |
| `VOICE_WORKER_STREAM_URL` / `VOICE_WORKER_SERVICE_HOST` | api, workers | ops console (**Address of our call loop**, **Pipecat Cloud name**) | Where a call's audio is streamed: `wss://voice.<ROOT_DOMAIN>` on our own server (§4e), or Pipecat Cloud's `wss://ap-south.api.pipecat.daily.co` with our deployment's name. Read when a call is answered, so a change moves the next call. |
| `VOICE_WORKER_RUNS_ON` / `PIPECAT_CLOUD_ENV_SET` | api, workers | ops console (**Where the call loop runs**, **Pipecat Cloud secret set of the call loop**) | `own_server` or `pipecat_cloud` (§4f); the secret set the loop on Pipecat Cloud reads. |
| `PIPECAT_CLOUD_PRIVATE_KEY` | api, workers | ops console Secrets | Pipecat Cloud's private API key, for the routes in §4f. Unset: the loop still takes calls, but its capacity is unread and the ops page is empty. |
| `VOICE_WORKER_API_TOKEN` | api, workers | ops console (**Make one**), and the same value as the loop's `WORKER_API_TOKEN` (`runbooks/voice-worker.md`) | The secret the loop presents to our API and the key its one-call tokens are signed with. |
| `BOLNA_API_KEY` | api, workers | Bolna's console, Settings → Developers, saved in our ops console after **Test with the vendor** | Absent, the Bolna engine reports itself unconfigured and cannot be switched to. The speech, model and voice keys Bolna holds for us (`SARVAM_VOICE_API_KEY`, `GEMINI_API_KEY`, `CARTESIA_API_KEY`) are saved in our console too; we put them into Bolna and an hourly check puts back any that are missing (`apps/workers/bolna_keys.py`). |
| `BOLNA_WEBHOOK_SOURCE_IPS` | voice-runtime | ops console, default Bolna's published sending addresses | Bolna does not sign a delivery, so these addresses and the secret in the webhook address are what prove one, as a hint; the worker reads the call back by id (`WEBHOOK_AUTH_BY_ENGINE["bolna"] = "shared_secret"`). |
| `BOLNA_TELEPHONY_PROVIDER` | api, workers | ops console, default `plivo` | The carrier Bolna runs our agents' audio on: `plivo`, `exotel` or `trunk`. With Plivo, the same account's `PLIVO_AUTH_ID` / `PLIVO_AUTH_TOKEN` end a connected call and forward a held line (`apps/api/engine/bolna_line.py`). |
| `BOLNA_MAX_CONCURRENT_CALLS` / `PIPECAT_MAX_CONCURRENT_CALLS` | api, workers | ops console, default 10 each | Simultaneous calls on the engine, inbound and outbound together. `INBOUND_RESERVE_RATIO` of it is kept for callers; every dial counts our live outbound calls under one lock and is refused with `carrier_lines_busy` when the pool is full, and a vendor `429` holds off every dial for its `Retry-After`. |
| `BOLNA_LOW_WALLET_USD` | workers | ops console, default 10 | Dollars left in our Bolna wallet under which an operator is told, read hourly; 0 never tells. |
| `ENGINE_INTAKE_KEK` | api, workers, **voice-runtime** | **generate it on your own machine**: base64 of 32 random bytes (`python -c "import base64,os; print(base64.b64encode(os.urandom(32)).decode())"`), the SAME value in the VPS `.env` for all three; back it up with `PLATFORM_KEK` | seals the verified delivery bodies voice-runtime queues for the worker (`apps/api/reliability/engine_intake_keys.py`). `ENV_ONLY`: voice-runtime needs it and never opens the credential store, so unlike `PLATFORM_KEK` it is **not** blanked for voice-runtime in `compose.prod.yml`. A delivery sealed under a lost key cannot be opened. Under `ENGINE=bolna` or `pipecat` outside `local`, and in `prod` with no `ENGINE` line (the console then holds the engine, never the test double there), an unset value is refused by the deploy preflight (`engine_intake_kek_missing`); a value that is not 32 base64 bytes, or is the development key this repository publishes, is refused in every non-local environment (`engine_intake_kek_unusable`). |
| `ENGINE_INTAKE_KEK_RETIRED` | api, workers, voice-runtime | the VPS `.env`, only during a rotation | the previous intake key, used only to open what it sealed. Equal to `ENGINE_INTAKE_KEK` is refused (`retired_key_equals_active`). |
| `WEBHOOK_BASE_URL` | api, voice-runtime | ops console (needs republish) | Bolna sends each call's result to `<WEBHOOK_BASE_URL>/hooks/v1/engine/bolna`; our own loop's carrier callbacks reach voice-runtime's carrier routes on the same host. Not a public `https://` origin is refused by the deploy preflight (`webhook_base_url_not_public`). |
| `ENGINE_ACTIONS_BASE_URL` | api | ops console (needs republish), no default | The API's public `https://` origin (e.g. `https://api.whybvoice.com`). Each agent's in-call actions (opt-out, call-back, call-back cancel, hand-over, and the search of the business's knowledge) call `<ENGINE_ACTIONS_BASE_URL>/v1/worker/engine-actions/<engine>/<tool>`, and Bolna's caller lookups `/v1/worker/engine-lookups/bolna`. Publish refuses with `engine_actions_url_not_public` while it is unset or not public, and the drift sweep raises `engine_actions_unreachable` (`apps/workers/engine_reconciliation.py`). Not `WEBHOOK_BASE_URL`, which is voice-runtime's host. |
| `IN_CALL_MODEL_DEFAULT` | api, workers | ops console (applies to live agents), default `gemini-3.1-flash-lite` (D-817) | The Gemini model an agent with none of its own answers with; must be offerable (key installed, price attested, no Google access limit). |
| `CALL_REPLY_LENGTH` | api, workers | ops console (applies to live agents), added by D-769, default 800 | The reply ceiling, in tokens, every agent with none of its own is published with (Bolna `max_tokens`). A reply that reaches it is cut off mid-word, so the default is the top of the range. An operator sets one agent's own on the admin agent page (Call handling, "Reply length"). |
| `CALL_TURN_SILENCE_MS` | api, workers | ops console (applies to live agents), default 250 (200-3000) | The pause after the caller's last words before the agent answers, for an agent that sets none of its own (Bolna `endpointing`). |
| `CALL_OPENING_WAIT_MS` | api, workers | ops console (applies to live agents), default unset | How long an opening that waits for the person's hello waits through silence before it plays (Bolna `welcome_message_delay`). Unset, the engine's own wait applies. |
| `CALL_EARLY_ANSWERS` / `CALL_ACKNOWLEDGEMENTS` / `CALL_INTERRUPT_WORDS` | api, workers | ops console (applies to live agents); defaults on / off / 2 (1-6) | Whether replies start before the caller has finished, whether the agent says a short acknowledgement while a caller explains, and how many words a caller must say over the agent to stop it (Bolna `number_of_words_for_interruption`, one fewer). The settings a call on Bolna ignores are listed in `docs/ENGINE-PARITY.md`. |
| `REPLY_TIME_TYPICAL_TARGET_MS` / `REPLY_TIME_SLOW_TARGET_MS` | api | ops console (applies live), added by D-896, defaults 1600 / 2200 | How long a caller should wait from the end of their speech to the first word of the actual answer (D-902; a filler line does not end it): the typical wait (median) and the slow one (p90). The admin Voice response time screen judges calls against them. |
| `TRIAL_CALLER_NUMBER` | api | ops console (applies live), added by D-697 (9 Oct 2026), optional | The shared +91 number every free-trial test call rings from, held in our own engine account and recorded against no client. Unset, trial calling is shown as not available yet. On Bolna, while **Answer callers who ring our test numbers back** (`BOLNA_TRIAL_LINE_ANSWERS`, default off) is on, someone ringing it back hears that it only places test calls (`apps/api/campaigns/platform_line_answer.py`). |
| `TRIAL_DAILY_CALL_CAP` | api | ops console (applies live), added by D-697, default 10 | Test calls one trial account may place per IST day. |
| `TRIAL_STUDIO_MINUTES` | api | ops console (applies live), added by D-727, default 15 | Studio minutes one trial account may use on test calls before a Studio test call is refused (`trial_studio_minutes_used`); Clear test calls are unaffected. |
| `TRIAL_CALL_MAX_SECONDS` | api | ops console (applies live), added by D-697, default 180 (60..1200) | The longest a trial test call may run. |
| `PAID_TEST_DAILY_CALL_CAP` | api | ops console (applies live), default 10 | Test calls one paying account may place per IST day (D-859), apart from the trial's `TRIAL_DAILY_CALL_CAP`. |
| `OWN_NUMBER_TEST_MAX_SECONDS` | api | ops console (applies live), default 900 (60..1200) | The longest a paying account's test call from its own number may run (D-904); the agent's own longest-call setting applies when shorter, and never below `TRIAL_CALL_MAX_SECONDS`. |
| `SELF_SERVE_TRIAL_DAYS` | api | ops console (applies live), added by D-703, default 7 (D-853) | Days of free trial every new account starts with, signed up or invited. An operator's trial for a client replaces it. |
| `SELF_SERVE_TRIAL_FREE_MINUTES` | api | ops console (applies live), added by D-703, default 15 (D-853) | Free test-call minutes every new account starts with. |

What a minute costs us is an operator attestation, not an environment variable (hard rule 7):
`apps/api/billing/engine_minutes.py` reads the attested minute rates, and Gemini tokens and, on Studio,
Cartesia characters are added (`apps/api/billing/own_stack_costs.py`). Without an attested rate no
minute on an engine is sold (`runbooks/engine-switch.md`, Price per minute).

### 12a. A server still on ThinnestAI is refused (D-1124)

This release has no ThinnestAI adapter. A stored handle with no `bolna:` or `pipecat:` prefix is a
retired ThinnestAI handle; it resolves to no adapter and nothing calls a vendor about it, while its
calls, transcripts, copied recordings, bills and leads stay readable in our database. That is safe
only once nothing of ours still runs on ThinnestAI, so the deploy stops before migrations and before
any container is swapped:

- **`.env` says `ENGINE=thinnest`.** `scripts/check_deploy_env.py` (`retired_engine()`, code
  `engine_retired`) refuses it and names the line to change: `ENGINE=pipecat`, the production engine
(D-1125). A `.env` still
  holding `THINNEST_API_KEY`, `THINNEST_API_BASE_URL`, `THINNEST_DEVELOPER_WORKSPACE_ID` or
  `THINNEST_ACTION_SOURCE_IPS` is refused as `retired_env_key`; every process would refuse to boot
  on them (`RETIRED_ENV_KEYS`).
- **The database still uses it.** `scripts/check_engine_retired.py`, run in the new image by the
  `migrate` service of `compose.prod.yml` before alembic, refuses when the
  engine saved on Switch engine is `thinnest`; when ThinnestAI still has agents, published inbound
  lines, running or paused campaigns, unreleased numbers or calls in our records and
  `closed_engines` does not name `thinnest` (nobody pressed **This engine is gone**); or when a
  ThinnestAI call is still queued, ringing or in progress. Answered ThinnestAI calls with no
  recording in our store are counted and printed for the operator, never refused: our records
  cannot tell an uncopied recording from a call that was not recorded.

So this release reaches a server only after the switch to our own call loop has finished there (D-1125), **This engine
is gone** has been pressed for ThinnestAI, and its recordings and call results have been copied. Production
on 0.10.1 can do none of that and takes 0.11.0 first (`runbooks/engine-switch.md` §9). ThinnestAI-only columns and tables stay in the schema for this
release and are dropped in the next (hard rule 8).


## 13. Time zone: IST everywhere (D-709)

IST (`Asia/Kolkata`, +05:30, no daylight saving) is the platform's standard time. Stored
data does not change: every time column is `timestamptz`, an absolute instant. What D-709
sets is the zone things are SHOWN, LOGGED and SCHEDULED in. What each layer does:

| Layer | Zone | Where it is set |
|---|---|---|
| App log lines (`"ts"`) | IST, offset printed | `apps/api/core/logging.LOG_TIMEZONE` — in code, not the container's `TZ` |
| ARQ cron fields | IST | `apps/workers/settings.CRON_TIMEZONE` → `WorkerSettings.timezone` |
| Container local time (anything that names no zone) | IST | `TZ=Asia/Kolkata` in `Dockerfile` (with `tzdata`); `redis` in `compose.prod.yml` |
| The app's own database session | **UTC, on purpose** | `apps/api/db/session.APP_SESSION_TIMEZONE`, a connect-time option that outranks any server default. It keeps every datetime in Python a UTC-aware instant; every IST calendar question in SQL names its zone. |
| psql, and Postgres's own log lines | IST | `ALTER SYSTEM` below |
| Host clock, journald display, nginx `$time_local`, cron | IST | `timedatectl` below |
| systemd timers | IST, named in each unit | `OnCalendar=… Asia/Kolkata`; same instants as the old `… UTC` spellings |
| Docker's own `docker logs --timestamps` prefix | UTC | the json-file driver writes UTC; read the `"ts"` field instead |

**Order does not matter.** The host change cannot move a cron (the worker names its zone)
and cannot move a stored instant (the app's sessions pin UTC). The app image change ships
with an ordinary `scripts/vps-deploy.sh` run. What the new image changes on its own: every
daily and weekly ARQ cron fires 30 minutes EARLIER in absolute time than before (the full
before/after table is D-709), and log stamps read `+05:30`.

### 13.1 On the VPS — run as `d_user`, one block at a time, reading each result

Whether these steps have been run on the VPS is not recorded anywhere in this repository,
including the 18 Dec 2026 cutover record (`runbooks/whyb-cutover.md`): treat it as unknown.
Step 1 changes nothing and answers it: `timedatectl` names the host zone, and the `psql` lines
show whether Postgres already has `Asia/Kolkata`. Every step after it is safe to run again.
Each step prints what it changed.

**1. Inspect first.** Record the output; it is also the rollback reference.

```sh
timedatectl                          # "Time zone:" line — Etc/UTC if this section was never run
date; date -u
ls -l /usr/share/zoneinfo/Asia/Kolkata   # must exist (package tzdata)
systemctl list-timers 'whyb-*' --all # NEXT/LAST instants, to compare after
sudo -u postgres psql -Atc "SELECT name, setting, source, coalesce(sourcefile,'') FROM pg_settings WHERE name IN ('TimeZone','log_timezone')"
sudo -u postgres psql -Atc "SELECT coalesce(d.datname,'*'), coalesce(r.rolname,'*'), s.setconfig FROM pg_db_role_setting s LEFT JOIN pg_database d ON d.oid = s.setdatabase LEFT JOIN pg_roles r ON r.oid = s.setrole"   # regdatabase is Postgres 17+; this works on 16
```

The second `psql` line lists per-database and per-role settings. If any row carries a
`TimeZone=` or `timezone=`, it overrides step 3 for that database or role — stop and
decide whether it should go before continuing.

**2. The host clock.**

```sh
sudo timedatectl set-timezone Asia/Kolkata
timedatectl | grep 'Time zone'       # expect: Asia/Kolkata (IST, +0530)
```

**3. Postgres: what psql shows and what its log lines say.** Both settings are reloadable;
no restart. The app is not affected (its sessions pin UTC at connect time, which outranks
`ALTER SYSTEM` — measured on postgres:16, 10 Oct 2026).

```sh
sudo -u postgres psql -c "ALTER SYSTEM SET timezone = 'Asia/Kolkata'" \
                      -c "ALTER SYSTEM SET log_timezone = 'Asia/Kolkata'" \
                      -c "SELECT pg_reload_conf()"
sudo -u postgres psql -Atc "SHOW timezone" -c "SHOW log_timezone" -c "SELECT now()"
# expect: Asia/Kolkata / Asia/Kolkata / a time ending +05:30
```

**4. Services that read the zone only at start.** cron and rsyslog cache it; restart each
only if it is active on this host. nginx: reload, check the stamp, restart only if the
stamp still says +0000 (a restart drops in-flight connections for a moment).

```sh
for s in cron rsyslog; do systemctl is-active --quiet "$s" && sudo systemctl restart "$s" && echo "restarted $s"; done
sudo nginx -t && sudo systemctl reload nginx
curl -s -o /dev/null https://api.whybvoice.com/healthz/live; sudo tail -n 1 /var/log/nginx/access.log
# expect [dd/Mon/yyyy:HH:MM:SS +0530]; if it still says +0000: sudo systemctl restart nginx
```

**5. The timer units**, so the host's copies match the repository. The instants are
unchanged (the old units named UTC explicitly), so this is housekeeping, not a fix.
Install only units that are already installed:

```sh
cd /var/www/whyb
for t in infra/backup/systemd/whyb-basebackup.timer infra/backup/systemd/whyb-dump-offsite.timer infra/hygiene/systemd/whyb-hygiene.timer; do
  [ -f "/etc/systemd/system/$(basename "$t")" ] && sudo install -o root -g root -m 0644 "$t" /etc/systemd/system/ && echo "installed $(basename "$t")"
done
sudo systemctl daemon-reload
systemctl list-timers 'whyb-*' --all  # NEXT must be the same instants as in step 1, now shown in IST
```

**6. Ship the image** with the usual deploy (§4; `scripts/vps-deploy.sh --all --no-pull
--expected-sha <sha>`). Redis takes its `TZ` the next time compose recreates it; that is
log-only and needs no special step.

### 13.2 Verify

```sh
cd /var/www/whyb
docker compose -p whyb -f compose.prod.yml exec -T workers date          # … IST …
docker compose -p whyb -f compose.prod.yml logs --since 10m api | tail -n 1  # "ts":"…+05:30"
# The app's own session must still be UTC — this is the property that keeps stored instants honest:
docker compose -p whyb -f compose.prod.yml exec -T api python - <<'PY'
import asyncio
from sqlalchemy import text
from apps.api.db.session import untenanted_session
async def main() -> None:
    async with untenanted_session() as s:
        print((await s.execute(text("SHOW timezone"))).scalar())
asyncio.run(main())
PY
# expect: UTC
sudo tail -n 2 /var/log/postgresql/postgresql-16-main.log   # stamps end in IST
# backup-health.sh parses the timers' LastTriggerUSec with `date -d`, and systemctl now prints
# it with the zone abbreviation "IST". GNU date 9.4 reads "IST" as +05:30 (checked on
# ubuntu:24.04, 10 Oct 2026); this host's `date` is NOT verified, so check it parses to the
# same instant `-u` shows — a failure here would raise backup_timer_not_firing falsely:
t=$(systemctl show -p LastTriggerUSec --value whyb-basebackup.timer); echo "$t"; date -u -d "$t"
```

### 13.3 Rollback

```sh
sudo timedatectl set-timezone Etc/UTC
sudo -u postgres psql -c "ALTER SYSTEM RESET timezone" -c "ALTER SYSTEM RESET log_timezone" -c "SELECT pg_reload_conf()"
for s in cron rsyslog; do systemctl is-active --quiet "$s" && sudo systemctl restart "$s"; done
sudo systemctl reload nginx
```

The app image needs no rollback for the host's sake: it names every zone it depends on.

Cross-references: TRD §1 (deployables) · OPERATIONS §5–6 (SLOs, drills) ·
SECURITY-COMPLIANCE §5 (secrets, TLS) · ROADMAP D-25/D-26/D-27/D-763/D-1097/D-1124/D-1125 · SURFACES §3 ·
`docs/ENGINE-PARITY.md`, `runbooks/voice-worker.md`, `runbooks/carriers.md` and `runbooks/bolna.md` for
the engines configured in §12.
