# Runbook — a deploy failed

**Symptom**: `scripts/vps-deploy.sh` printed the `DEPLOY FAILED` banner, or the Deploy
workflow is red.

**Read the banner first.** It names the STEP. This runbook is ordered by that step,
because the recovery for a failed build and a failed container swap are not the same
procedure and doing the wrong one is how a red deploy becomes an outage.

> Production deploys through `scripts/vps-deploy.sh`. This failure procedure is written
> from the script, line by line; no walk-through of a real failed deploy is recorded here.

The first fact you need in every case: **the script aborts at the failing step and runs
nothing after it.** There is no partial continuation and no automatic rollback.

```
docker compose -p calevate -f compose.prod.yml ps
cat /var/www/calevate/.deploy-state/history | tail -5
```

`ps` says what is actually running. `history` says what the last *successful* deploy put
there (the script writes it only at the very end, so a failed deploy does not appear).
Each line is `<utc> <sha> image=<ref> migrations=<applied|skipped-rollback|none> <plan>` —
the image ref is the artefact you can roll back onto without a rebuild, and the migration
verdict answers "did that deploy move the schema?" without reading anything else.

**Use `-f compose.prod.yml`, always.** A bare `docker compose` in that directory picks
`docker-compose.yml`, which is the DEV file. It declares its own project name
(`calevate-dev`) so it can no longer collide with the production project, but it also
means a bare command shows you an empty stack rather than production.

---

## 1. Failed at `preflight` or `preflight (plan-scoped)`

Nothing was touched. The site is still serving the previous release.

**Two steps, and the banner says which.** `preflight` runs first and asks what is true of
every deploy. `preflight (plan-scoped)` runs after the component plan is resolved — it
cannot run earlier, because its questions are "is `web` in this plan?" and "is `nginx`?" —
and it still runs before anything is built, migrated or swapped. Between them only
`git pull --ff-only` happens.

| Message | What it means |
|---|---|
| `.env is missing` | Place it from the secrets manager. No script writes it (DEPLOYMENT §6). |
| `the object store has no credentials in .env` | `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`. botocore reads those exact names, nothing in the tree passes them, so without them the platform boots green and cannot copy a recording. |
| `declares no top-level 'name:'` / `declares 'name: calevate'` | `docker-compose.yml` is the DEV file and must not share a compose project with `compose.prod.yml`. Restore `name: calevate-dev` at its top. Until it is there, a bare `docker compose up -d` in this directory recreates production redis from the dev definition. |
| `the checkout has local modifications` | Somebody edited the tree on the box. `git diff` it, decide, then commit or `git checkout --`. Do not deploy around it. |
| `only NGB free` | `docker image prune -af && docker builder prune --keep-storage 3GB`. If that does not clear it, the disk is being eaten by something else — check `journalctl --disk-usage` and the compose json-file logs. |
| `Cloudflare IP ranges ... days ago` | Refresh `infra/nginx/snippets/calevate-origin.conf` from cloudflare.com/ips, update the stamp, commit, redeploy. Do NOT raise `CLOUDFLARE_IPS_MAX_AGE_DAYS` to make it pass. |
| `HEAD is X but CI validated Y` | main moved after CI. This is the gate working. Re-run CI on HEAD, or deploy commit Y. |
| `apps/web/.env.local is missing` | Plan-scoped (`web`). Next inlines `NEXT_PUBLIC_*` at BUILD time from the package directory; without the file the bundle ships with an empty API base and the deploy still reports success. Place it from the secrets manager. |
| `pnpm`/`pm2 is not installed on this host` | Plan-scoped (`web`). DEPLOYMENT §2's baseline. |
| `PLATFORM_KEK is not set in .env` | It unwraps every console-managed credential. It is not in `BOOTSTRAP_REQUIRED`, so the container boots clean and answers `/healthz` — `runtime_config_missing_keys` DOES name it, but only after the swap and only outside `local`, which is a red probe on a deployment already taking traffic. This refusal is what moves that discovery to before the swap. Take it from the secrets manager — never generate a new one on a deployment that already has stored secrets: the old ones become undecryptable. |
| `VOICE_RUNTIME_WORKERS is N on an M-vCPU host` | DEPLOYMENT §2a. Set it to the vCPU count. The supported concurrency drops with it (§2a's table) — that is the honest answer on a smaller box, and adding workers back is not. |
| `swap is NMB` (warning, not a refusal) | `next build` peaks over 2GB and an OOM kill produces no error at all. On a box with plenty of free RAM this is safe to ignore; check `free -m` before you do. |
| `NGINX_AUTO_RELOAD=1 but nginx is not installed` / `NGINX_AUTO_RELOAD=1 but /usr/local/sbin/calevate-nginx-apply is not installed` | Plan-scoped (`nginx`), and only when the script is going to write to `/etc/nginx`. The privileged script is installed by a human, once per host — `infra/privileged/README.md` §2. |
| `this account may not run /usr/local/sbin/calevate-nginx-apply without a password prompt` | The sudoers policy is missing, or is being IGNORED: sudo silently skips any file in `/etc/sudoers.d` whose name contains a `.`. Check with `sudo -l -U <deploy-user>` — if it lists nothing, that is the cause. Under CD a prompting sudo does not fail, it blocks until the job times out with the containers already swapped. Do NOT "fix" this by widening the policy; DEPLOYMENT §11. |
| `<path> is missing or not writable by this account` | The nginx staging directory. Create it per `infra/privileged/README.md` §2 — the deploy hands rendered config to root through that fixed path, because the sudoers grant permits no arguments. |
| `the nginx step needs these exported` | Plan-scoped (`nginx`). `ROOT_DOMAIN`, `TLS_LIVE_DIR`, `ORIGIN_CERT_PATH`, `ORIGIN_KEY_PATH` are exported in the operator's shell (CD supplies them from repo Variables) — DEPLOYMENT §9 step 4a. |

## 1b. Failed at `reclaim disk`

`not enough free disk to build, after pruning, purging the build cache, dropping every
per-commit image but the newest, and removing every unreferenced image.`

**Nothing has been built, migrated or swapped.** The step runs before all three precisely
so the disk is not discovered halfway through a layer extraction, and the ladder has
already taken everything Docker had to give (DEPLOYMENT §4 step 5). So this is not a Docker
problem: something else on the volume is. `du -xhd1 / | sort -rh`, then again one level
down on whatever is largest. Usual suspects on this host: the journal if the
`SystemMaxUse=` cap was never installed (`infra/hygiene/journald-cap.conf`), the pnpm
store, `apps/web/.next`, and Postgres's `pg_wal` if archiving has stalled — which is a
backup incident first and a disk incident second (`runbooks/backup-*`).

Note what the ladder may already have cost you: below the purge floor it drops per-commit
app images beyond the newest, so **a rollback to an older commit may now be a rebuild
rather than a swap.** The deploy says so when it does it.

Do not raise `RECLAIM_REFUSE_FLOOR_GB` to get past this. It is the number below which a
build fails halfway and leaves dangling layers, which makes the next attempt fail sooner.

`another deploy or the daily hygiene job has held …/host.lock` is the other refusal from
this area, and it happens before preflight. `fuser -v <path>` names the holder. A dead
deploy never leaves a stale lock — `flock` releases on exit, however the process exits.

## 2. Failed at `build` or `verify bootstrap env`

Still nothing swapped — the old containers are serving. The new image either did not
build or built and cannot read a usable environment.

- **Build failure**: read it as a normal build failure. The one deploy-specific cause is
  memory: builds are serial precisely because parallel ones OOM a 4GB host
  (DEPLOYMENT §10), and an OOM kills the runner rather than the build, so a build that
  "just stops" with no error is the signature. `free -m`, confirm 2GB swap exists.
- **`engine_retired` or `retired_env_key`**: `.env` still names ThinnestAI. `engine-switch.md` section 9,
  step 6.
- **`validate_bootstrap_env` failure**: the message names the variable. Fix `.env` on the
  host from the secrets manager and re-run. This step exists so that a missing `APP_ENV`
  is a refusal here rather than a container that boots into `local` mode and accepts a
  dev token whose subject the caller chooses (`apps/api/core/settings.py`).

## 3. Failed at `migrations` — the one that needs thinking

**Do not run `alembic downgrade` reflexively.** Read this whole section first.

> **First: did it FAIL, or did it SKIP?** A yellow **MIGRATIONS SKIPPED** banner is not a
> failure and the deploy carried on past it. It means the database is at a revision this
> commit has no script for, i.e. you are rolling back, and the schema was deliberately left
> where it is (§4). Nothing below applies to that case.

**`[engine_retired] …` above the banner is not a failed migration.** The step asks first whether ThinnestAI
still holds anything (`scripts/check_engine_retired.py`), and nothing was migrated. Do what the sentence
says on the release that is running (`engine-switch.md` section 9), then run the deploy again.

What is true at this moment:

- The database is at the last revision that fully applied. PostgreSQL has transactional
  DDL and alembic runs each revision in its own transaction (`alembic/env.py` passes
  `transaction_per_migration=True` — alembic's default is one transaction for the WHOLE
  run, and this line is what makes the sentence true), so there is no half-applied
  revision — there is a *partially applied migration set*.
- **CHECK FOR AN INVALID INDEX ANYWAY.** Three revisions build an index with
  `CREATE INDEX CONCURRENTLY` inside an `autocommit_block()`, which is a real commit point
  no transaction setting can wrap — that is what CONCURRENTLY means. A build interrupted
  there leaves an index that is **INVALID**: never used to answer a read, still enforcing
  uniqueness on every insert. One of them is on `credit_ledger`, which is money.

  ```sql
  SELECT indexrelid::regclass AS index, indrelid::regclass AS table
  FROM pg_index WHERE NOT indisvalid;
  ```

  If a row comes back, `DROP INDEX` it and let the re-run rebuild it. An INVALID index is
  not a state the revision can resume from.
- **The old containers are still serving, and they can serve on this schema.** That is
  hard rule 8 doing its job: a migration may not drop a column in the same release that
  stops writing it, which is the same statement as "old code runs against new schema".
- Nothing new has been deployed.

So the safe default is: **leave the database where it is, fix the migration, deploy
again.** The forward path is the supported one.

```
docker compose -p calevate -f compose.prod.yml run --rm --no-deps --entrypoint alembic api current
docker compose -p calevate -f compose.prod.yml run --rm --no-deps --entrypoint alembic api history -r-5:
```

Downgrade only if the applied revisions are themselves the problem, and only having
answered this out loud: **has anything written data through the new schema yet?** If the
swap never happened the answer is no, and a downgrade is merely undoing DDL. If a partial
swap did happen (you are here from §4, not §3), the answer may be yes, and a downgrade can
drop a column that now holds the only copy of something. That is why the script never does
this automatically — it is a judgement, not a step.

The revision to downgrade *to* is on the failure banner (`db rev`), which is the whole
reason it is recorded before the migration runs.

## 3a. Failed at `migrations` with `db rev : unreadable` — the database is not reachable

**This is NOT §3.** §3 is a migration that ran and failed. This is a migration that never
ran, because nothing could connect. The banner looks almost identical and the remedies are
opposite: §3 asks you to think about schema state, and here there IS no schema state to
think about — nothing was applied, nothing is partial, and there is nothing to downgrade.

**The tell is the banner itself.** `db rev : unreadable` means `alembic current` failed
BEFORE any migration was attempted (`scripts/vps-deploy.sh` reads the revision first, and
its `|| echo "unreadable"` is that failure). A migration that genuinely failed prints a
real revision there. `db rev : not read` is a third thing — the variable was never set.

**FIRST OBSERVED 6 Sep 2026, and the cause was boot ordering.** The host rebooted.
Postgres started before dockerd created `docker0`, so the address it is configured to bind
did not yet exist on any interface; the bind failed, Postgres logged a warning, and it came
up on `127.0.0.1` ALONE. Everything then looked healthy and nothing worked: `pg_isready`
with no arguments tests the UNIX SOCKET and answered "accepting connections", the app
containers reported `(healthy)` because their compose healthcheck is `/healthz/live` which
touches no dependency on purpose (§4 and `apps/api/core/health.py` — that is correct, not a
bug), and every database call got `connection refused`.

### Confirm it in one command

```
# The two that MISLEAD, shown so you recognise them rather than trust them.
# Both answer about the UNIX SOCKET and both said "fine" through the whole outage:
pg_isready
sudo -u postgres psql -tAc "SELECT 1"

# The three that ANSWER:
sudo ss -tlnp | grep 5432
sudo -u postgres psql -tAc "SHOW listen_addresses"
docker network inspect bridge -f "{{range .IPAM.Config}}{{.Gateway}}{{end}}"
```

**`ss` is the instrument, not `psql` and not `pg_isready`.** You are looking for a LISTEN
line per address in `listen_addresses`. One line where the setting names two is the whole
diagnosis: the second bind failed. Check the gateway Docker reports against the address
Postgres is configured for — if they differ, the bridge subnet moved and the fix is the
config, not a restart.

### Fix

```
sudo systemctl restart postgresql && sudo ss -tlnp | grep 5432
```

docker0 exists now, so the restart binds both. Expect TWO lines. Then re-run the same
deploy — nothing about it needs changing, and `--expected-sha` will confirm the checkout is
still where it was.

⚠ **DO NOT SET `listen_addresses = '*'`.** It makes the error go away and binds the PUBLIC
interface, leaving only ufw in front — and ufw does not filter Docker. It satisfies the
words of "must include the Docker bridge gateway" while defeating its purpose, which is
the failure class CLAUDE.md hard rule 12 names. Name localhost and the bridge gateway
specifically.

### Stop it recurring

Ordering only — a broken Docker must never keep the database down, so no `Requires`:

```
sudo mkdir -p /etc/systemd/system/postgresql@.service.d
sudo tee /etc/systemd/system/postgresql@.service.d/after-docker.conf <<'EOF'
[Unit]
After=docker.service
EOF
sudo systemctl daemon-reload
```

**Verify it landed on the unit that actually runs**, because a drop-in on the wrong name
is invisible until the next reboot:

```
systemctl show postgresql@16-main -p After | tr ' ' '\n' | grep docker
```

⚠ **UNTESTED AGAINST A REBOOT at the time of writing (6 Sep 2026).** The immediate fix was
verified — two LISTEN lines, deploy green, migrations applied. The drop-in was not, because
that needs a reboot nobody wanted mid-incident. Confirm it at the next planned restart.

---

## 4. Failed at `swap <service>` — the new image is running and unhealthy

This is the only branch where production is degraded. The service was recreated with the
new image, and it did not answer `/healthz` within 180 seconds.

```
docker compose -p calevate -f compose.prod.yml logs --tail=200 <service>
curl -sS -i http://127.0.0.1:8000/healthz     # api
curl -sS -i http://127.0.0.1:8100/healthz     # voice-runtime
```

**`swap workers` and `swap workers-bulk` have no URL to poll.** Each fails with `<service> is not staying up` when the
new container restarted, exited or was not running at any sample in its 30-second settle
window (`SETTLE_S`). The status and restart count are in the message; the cause is in
`docker compose -p calevate -f compose.prod.yml logs --tail=200 workers` (or `workers-bulk`), and it is almost
always an import error or a configuration refusal at startup. api and voice-runtime have
not been swapped yet when this fires — both workers go first, the bulk one before the main
one (D-929; the main worker's dispatcher publishes bulk jobs at startup).

`/healthz` checks Postgres and Redis. A 503 there with a healthy `/healthz/live` means the
process is fine and a dependency is not — check host Postgres and the redis container
before assuming the release is bad.

**WHICH dependency is not in that body** (D-128): the health endpoints answer an
uncredentialled caller with the verdict only, because `/healthz/ready` used to name the
credentials a deployment was missing to anyone on the internet. The detail is in the
logs of the service you just curled — `health_db_unavailable` / `health_redis_unavailable`
per failed probe, and `health_not_ready` carrying `degradation_mode`, `queue_depth` and
`missing_config_keys` — which is the same `docker compose logs` you already have open.
A session holding `ops:manage` gets it in the response body instead.

**Rolling back the code** (fast, and it is the right first move if the logs point at the
release rather than at a dependency):

```
tail -5 /var/www/calevate/.deploy-state/history            # what was live, and its image
git -C /var/www/calevate log --oneline -5
/var/www/calevate/scripts/vps-deploy.sh --checkout <previous-sha> --all
```

`--checkout` fetches, moves the checkout to that exact commit and leaves it DETACHED — it
is the whole rollback, and it replaced the two-command form (`git checkout` then
`--all --no-pull`) when the deploy workflow needed to reach it. It refuses a branch or tag
name: a ref names whatever it points at when the line runs.

**You do not need this shell.** The same rollback runs from GitHub → Actions → Deploy →
*Run workflow* with `commit_sha` set to the previous sha (DEPLOYMENT §3b), which is the
faster path when SSH is the thing that is slow.

**The tree stays detached on purpose**, so the next automatic deploy REFUSES instead of
pulling back to the branch tip and redeploying what you just rolled away from. When the
fix has merged, either dispatch the workflow again with the new sha, or
`git -C /var/www/calevate checkout production` to hand the host back to automatic deploys.

**It does not rebuild if it does not have to.** Each deploy tags its image
`calevate/app:<12-char sha>` and `history` records the ref, so if that artefact is still on
the host — the newest five are kept — the rollback skips the build entirely and is a
container swap. Only if it has been pruned do you pay for a serial `docker build` on a host
that is already degraded.

**The database does not roll back with it**, and by rule 8 it does not need to: the
previous release runs on the current schema. Do not pair a code rollback with a schema
downgrade by reflex — see §3.

**⚠ ONE THING IS LOST IF YOU DO DOWNGRADE PAST `c9f3a71e58d2` (credit lots, D-547): THE
FROZEN RATES OF EVERY LOT OPENED SINCE THE UPGRADE.** That revision's downgrade drops
`credit_lots` — the table holding, per purchase, the two per-minute rates that purchase was
sold at. **No money moves and no wallet changes**: the balance lives on `credit_ledger`,
lots never wrote a delta, and the zero-delta `lot_migration` marker rows are removed with
the table so the next upgrade can re-run cleanly. What is gone is the TERMS: a client who
bought a ₹15,000 pack at ₹4.70 / ₹6.50 has credits again priced by whatever the previous
release charged — `self_serve_inr_per_min`, which still resolves — and re-upgrading opens
their balance as ONE migration lot at the ₹5,000-pack rates (₹5.00 / ₹7.00), not at what
they actually paid. **So before downgrading this revision, dump what you are about to
delete** — it is the only copy:

```
# RUN IT AS postgres, NOT AS $DATABASE_URL. `credit_lots` is FORCE RLS, so the app role AND
# the owner role are both subject to `tenant_isolation`, which is fail-closed on an unset
# `app.tenant_id`: the dump would succeed, write a header and no rows, and tell you there
# was nothing to lose. A superuser bypasses RLS and sees every tenant.
# `\copy` is CLIENT-side, so the file is written by the OS user psql runs as -- postgres,
# under sudo -- which is why it lands in /tmp and is moved afterwards. This repo has no
# established dump directory (grepped: none); put it somewhere that survives the incident
# and name the path in the record.
OUT="/tmp/credit_lots-$(date -u +%Y%m%dT%H%M%SZ).csv"
sudo -u postgres psql -d calevate -v ON_ERROR_STOP=1 \
  -c "\copy (SELECT * FROM credit_lots ORDER BY opened_at) TO '$OUT' CSV HEADER"
wc -l "$OUT"     # header + one line per lot. JUST the header means RLS ate it -- see above
sudo mv "$OUT" /root/ && ls -l /root/"$(basename "$OUT")"
```

Then say so in the incident record, because it is a billing fact and not an operational
one: any purchase made between the upgrade and the rollback needs its rates restored by
hand when the release goes forward again. A code-only rollback (`--checkout <sha>`, the
paragraph above) touches none of this — **it is the schema downgrade, and only the schema
downgrade, that destroys the rates.** Prefer rolling the code back and leaving the schema
alone, which is what §3 already tells you and what this revision is designed for.

**And the deploy no longer dies trying.** `--all` puts the python services in the plan, so
the migrate step runs — from the OLDER image. If the deploy you are rolling back carried a
migration, the database is at a revision that image has no script for, and
`alembic upgrade head` cannot even resolve it (`Can't locate revision identified by ...`,
exit 255): the rollback used to abort there, before swapping a single container, with
production still on the broken release. The script now asks
`scripts/deploy_revision_check` — inside the image — whether its own chain contains the
revision the database is at, and on "no" it prints a **MIGRATIONS SKIPPED** banner, leaves
the schema alone (the seed too), and carries on to the swap. That is the same policy the
paragraph above states, made executable. If the checker cannot answer, the deploy stops
rather than guessing, because guessing "rollback" on a forward deploy would swap new code
onto an old schema.

**If `voice-runtime` is the unhealthy one**, that is the urgent case: it receives our own
loop's carrier callbacks (answer, hand-over, status) and Bolna's call events, so while it is
down the numbers of our own loop, which runs production (D-1125), cannot be answered, and no
finished Bolna call is recorded. Calls on Bolna, the backup engine, are themselves unaffected
(Bolna runs them). A lost Bolna event is settled later by
the reconciliation poller, which reads the call back by id, so expect transcripts, leads and
costs to land late rather than go missing. Roll back rather than debug forward.

### 4a. What a rollback does to queued work

A rollback (`--checkout <older sha>`) puts older code on the queues. Three kinds of waiting
work meet it differently:

- **Outbox rows a migration of the newer release queued** carry that migration's revision
  (`outbox_messages.min_revision`). The older image does not contain it, so they wait, and
  after 30 minutes `outbox_held_for_release` says so. They run on the next forward deploy.
- **Outbox rows for a job the older code does not have** are dead-lettered after 30 minutes
  (`outbox_dead_letter`, "no worker runs job …"), payload intact; replay them after the
  forward deploy.
- **Jobs already on a Redis queue** (published before the rollback) for a function the
  older code lacks are failed by arq at once (`job_function_not_registered`). An outbox
  message among them is put back by the unconsumed sweep two hours later
  (`outbox_unconsumed`); a job queued directly (not through the outbox) is lost and its
  trigger must be repeated. To see what is queued before rolling back:

```
docker compose -p calevate -f compose.prod.yml exec redis redis-cli ZRANGE arq:queue 0 -1
docker compose -p calevate -f compose.prod.yml exec redis redis-cli ZRANGE arq:bulk 0 -1
```

Each entry is `<job>:<key>`; the job name is the part before the first colon.

### 4b. The voice engine, when you go back past 0.11.0

From 0.11.0 an engine chosen on Switch engine wins over `ENGINE` in `.env`. **An older release does the
opposite**, so before you roll back make the line name the engine in use:

```
grep ^ENGINE= /var/www/calevate/.env
sudo -u calevate nano /var/www/calevate/.env      # ENGINE=bolna or pipecat
```

From 0.12.0 go back to 0.11.0 (`7045cf5ce`) and no further: before it there is no list of engines that are
gone, and before 0.10.0 no engine our agents are on. 0.11.0 does not know the new names of fourteen
call settings (the pause before an answer, the silence waits, the reply length and others, renamed by
`d4e8b1c6a2f9`), so it reads each at its default, not at what was saved on the console. Before you roll
back, copy the saved values under the names it knows (the release running now ignores the copies):

```
sudo -u postgres psql -d calevate -v ON_ERROR_STOP=1 -c "INSERT INTO platform_settings (key, value, updated_by, note) SELECT n.old, s.value, s.updated_by, 'Copied for a rollback to 0.11.0' FROM platform_settings s JOIN (VALUES ('call_acknowledgements','thinnest_acknowledgements'), ('call_temperature_tenths','thinnest_agent_temperature_tenths'), ('call_early_answers','thinnest_early_answers'), ('call_end_after_silence_seconds','thinnest_end_after_silence_seconds'), ('call_interrupt_words','thinnest_interrupt_words'), ('call_nudge_after_seconds','thinnest_nudge_after_seconds'), ('call_nudge_count','thinnest_nudge_count'), ('call_opening_wait_ms','thinnest_opening_wait_ms'), ('in_call_model_default','thinnest_own_model_default'), ('call_reask_after_ms','thinnest_reask_after_ms'), ('call_reply_length','thinnest_reply_length'), ('call_thinking_delay_ms','thinnest_thinking_delay_ms'), ('call_thinking_repeat_ms','thinnest_thinking_repeat_ms'), ('call_turn_silence_ms','thinnest_turn_silence_ms')) AS n(new, old) ON n.new = s.key ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by, note = EXCLUDED.note, updated_at = now() RETURNING key, value"
```

It prints one line per setting that was ever saved; `INSERT 0 0` means all fourteen are at their defaults and
nothing is lost. If you already rolled back, run it now: the servers pick it up without a restart. An agent
published on 0.11.0 before the copy keeps the defaults until it is published again.

Once you are forward again, delete the copies. The values under the new names are untouched; one changed
on the console while 0.11.0 ran has to be set again.

```
sudo -u postgres psql -d calevate -v ON_ERROR_STOP=1 -c "DELETE FROM platform_settings WHERE starts_with(key, 'thinnest_') RETURNING key, value"
```

## 5. Failed at `deploy web` or the nginx steps

Containers are already swapped and healthy; this is the tail of the deploy.

- **`pnpm install --frozen-lockfile` failed**: the lockfile and a manifest disagree. Do
  not "fix" it with a plain `pnpm install` on the production host — that rewrites the
  lockfile on the box, which is both a supply-chain hole (hard rule 9) and an
  un-reviewed dependency change. Fix it in a PR.
- **`next build` was killed**: memory. DEPLOYMENT §7a's answer is to move this build into
  CI and ship the artifact; until that happens, confirm swap exists and retry.
- **`next build` stopped with `JavaScript heap out of memory`**: it reached
  `WEB_BUILD_HEAP_MB` (default 2048), the ceiling that keeps it from pushing the live api
  into swap. Re-run with a larger value only if `free -m` shows the room for it, e.g.
  `WEB_BUILD_HEAP_MB=2560 scripts/vps-deploy.sh web`. The build runs under `nice -n 19`
  and `ionice -c 3` so the api is scheduled first; slower is expected.
- **`nginx -t` failed**: nothing was reloaded — nginx keeps the previous config until a
  successful reload — **and the previous files have been put back on disk.** That second
  half is not cosmetic. `nginx -t` reads `/etc/nginx`, so a candidate config has to be
  installed before it can be tested, and this step used to leave a rejected config sitting
  there: the running nginx was fine, and the next reload was not — and reloads are
  triggered by Debian's daily logrotate and by certbot's renewal hook (DEPLOYMENT §9.5a
  step 5), days later, by nobody. The abort message comes from
  `/usr/local/sbin/calevate-nginx-apply` — the root-owned script that owns this whole
  install/test/restore sequence (DEPLOYMENT §11) — and names both directories: the staging
  set (to read the error against) and the backup of the set that was replaced, under
  `/var/tmp/calevate-nginx-backup.*`. If the message instead says the
  RESTORED config does not test either, stop and treat `/etc/nginx` as unknown — do not
  reload anything until `nginx -t` is clean.
- **`pm2 reload` succeeded but the site is stale**: `--update-env` is already passed;
  if a changed variable is still not visible, `pm2 delete calevate-web` and
  `pm2 start apps/web/ecosystem.config.cjs && pm2 save`, which is a fuller restart than a
  reload. (That file exists now. It did not when this line was first written, which is why
  the deploy could not start the web tier at all on a fresh host.)
- **`could not remove calevate/app:<tag>`** at the prune step: **the deploy succeeded.**
  This is disk housekeeping running after the fact — the newest five image tags are kept
  and older ones dropped — and a warning here means something still references that image.
  `docker ps -a --filter ancestor=<ref>` names it.

## 6. When it is over

A deploy that failed and was recovered still did not record itself — `.deploy-state/deployed-sha`
is unchanged, so the next `--changed` run will re-plan from the last *successful* deploy.
That is correct and needs no fixing. The same holds after a successful deploy of NAMED
components that did not cover everything changed since that pointer: it prints
`deployed-sha NOT advanced` with the pending components, and the next `--changed` run
deploys them.

Cross-references: DEPLOYMENT §4 (the script) · DEPLOYMENT §4b (the swap gap) ·
OPERATIONS §5 (`webhook_ack_slow` triage) · `runbooks/database-restore.md` (if a
migration did damage rather than merely failing).
