#!/usr/bin/env bash
# WHYB Voice VPS deploy — the mechanism DEPLOYMENT §4 describes.
#
# WHAT IT DOES, IN ONE SENTENCE: fast-forwards the checkout to a CI-validated commit,
# builds one image, runs migrations from THAT image, then swaps the affected containers
# one at a time and refuses to call itself finished until each one answers /healthz.
#
# ------------------------------------------------------------------------------------
# THE THREE PROPERTIES THIS SCRIPT IS BUILT AROUND
#
# 1. VOICE-RUNTIME IS NEVER DEPLOYED BECAUSE `api` CHANGED (hard rule 3).
#    Components are selected from the diff between the last recorded deploy and HEAD,
#    through an EXPLICIT path map (`components_for_paths`). An `apps/api/crm/**` edit
#    resolves to {api, workers} and voice-runtime is not restarted, not rebuilt, not
#    touched. The map is deliberately conservative in the other direction: voice-runtime
#    imports `apps/api/core` and `packages/shared`, so a change to EITHER does deploy it.
#    That is not coupling, it is the truth about what its process contains — and stating
#    it in one table is what makes it reviewable.
#
# 2. MIGRATIONS RUN BEFORE THE SWAP, AND NEVER ROLL THEMSELVES BACK.
#    Ordering argument in `run_migrations` — read it before changing the order.
#
# 3. A FAILED DEPLOY IS LOUD AND LEAVES A KNOWN STATE.
#    `set -Eeuo pipefail` plus an ERR trap that names the step, the exit code and the
#    rollback command. There is no `|| true` in this file and none should be added.
#
# ------------------------------------------------------------------------------------
# SECRETS. This script NEVER writes, generates, prints or defaults a secret. It requires
# `$ROOT/.env` to already exist — placed by a human from the secrets manager (DEPLOYMENT
# §6 tier 1) — and aborts if it does not. Everything it substitutes into nginx config is
# a hostname or a path. If you ever find yourself adding a `--set-secret` flag here, the
# answer is the secrets manager, not this file.
#
# A push to `production` runs this script through the Actions runner on the VPS, after the
# pre-deploy backup and without waiting for CI (D-990, D-991; DEPLOYMENT §3a). Running it by
# hand stays the fallback. The rollback is not recorded as drilled (DEPLOYMENT §4d step 7).
#
# Usage:
#   scripts/vps-deploy.sh                       # deploy what changed since last deploy
#   scripts/vps-deploy.sh --all                 # everything, ignoring the diff
#   scripts/vps-deploy.sh voice-runtime         # exactly one component, by name
#   scripts/vps-deploy.sh --dry-run --all       # print the plan, change nothing
#   scripts/vps-deploy.sh --expected-sha <sha>  # abort unless HEAD is that commit
#   scripts/vps-deploy.sh --checkout <sha> --all   # ROLLBACK: deploy that exact commit
#
# Options:
#   --all                 deploy every component
#   --changed             deploy components affected since the last recorded deploy
#                         (the default when no component is named)
#   --expected-sha SHA    refuse to deploy anything other than this commit
#   --checkout SHA        fetch, then move the deploy checkout to that commit and deploy
#                         it. THE ROLLBACK PATH, and the only supported way to deploy a
#                         commit that is not the branch tip. Implies --no-pull, and --all unless components are named.
#   --no-pull             do not `git pull`; deploy the tree as it stands
#   --web-build FILE      a .tar.gz of apps/web's build made in CI for this same commit;
#                         the web step unpacks it instead of building here. Ignored, with a
#                         warning, when it names another commit; the web is then built here.
#   --dry-run             resolve and print the plan; touch nothing
#   -h, --help            this text
#
# Components: api  voice-runtime  workers  workers-bulk  voice-worker  web  nginx
#   `workers` also deploys `workers-bulk` (D-929): one release, both queues served.
#   `voice-worker` is our own call loop. It exists only on a server that holds `.env.voice`
#   (compose.voice.yml); there, naming `api` also deploys it when it changed. On a server of the
#   loop's own (runbooks/voice-worker.md) it and `nginx` are the only components.

set -Eeuo pipefail

# --- configuration ------------------------------------------------------------------
# Every one of these is a path, a port, a count or a timeout. None is a credential.
ROOT=${VPS_CLIENT_PATH:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)}
COMPOSE_FILE=${COMPOSE_FILE:-compose.prod.yml}
COMPOSE_PROJECT=${COMPOSE_PROJECT:-whyb}
STATE_DIR=${WHYB_DEPLOY_STATE:-$ROOT/.deploy-state}

# Health poll: 90 attempts x 2s = 180s. DEPLOYMENT §10 records why it is not 60s — a
# window shorter than a slow start trains operators to ignore red deploys, which is worse
# than no health check at all because it looks like one.
HEALTH_ATTEMPTS=${HEALTH_ATTEMPTS:-90}
HEALTH_INTERVAL_S=${HEALTH_INTERVAL_S:-2}

# How long a service with no HTTP listener (workers) must stay up, unrestarted, before its
# swap counts. `restart: unless-stopped` turns an import error into a restart loop whose
# container is "running" most of the time, so one look is not enough: every sample in this
# window must show the SAME container running with RestartCount 0.
SETTLE_S=${SETTLE_S:-30}

# V8 heap ceiling, in MB, for each Node process of the web build. The production host has one
# vCPU and 3.8GB, and the build runs beside the live api; a build that grows without bound
# pushes the api into swap, and an api worker that stops answering is killed and replaced by
# its supervisor. A build that hits this ceiling fails loudly with a heap error and can be
# re-run with a larger value; DEPLOYMENT §2 records that `next build` peaks over 2GB.
WEB_BUILD_HEAP_MB=${WEB_BUILD_HEAP_MB:-2048}

# Disk is not a constant in this file any more. It is a LADDER, and it lives in
# `scripts/deploy/docker-reclaim.sh` because the daily hygiene job needs the same
# primitives and two copies of "how this host reclaims Docker disk" would drift. Both
# floors (`RECLAIM_PURGE_FLOOR_GB`, `RECLAIM_REFUSE_FLOOR_GB`) are named and argued there.
#
# What used to be here was a single refusal at 3GB with two commands printed for a human,
# which is one side of the deadlock the reference host's own comment describes: a prune
# that only runs after a SUCCESSFUL build never runs on the host that needs it. A floor is
# not a strategy.

# nginx is only reloaded when this is explicitly 1. A deploy that silently rewrites the
# edge config of a live site is not a deploy anyone can review afterwards.
NGINX_AUTO_RELOAD=${NGINX_AUTO_RELOAD:-0}
# These two are the deploy's view of where the config lands: they are what `preflight_plan`
# probes and what the manual install instructions print. They are NOT what the automated
# path writes to — `whyb-nginx-apply` hardcodes both, because a root script that takes
# its destination from the caller is a root script with an argument, and the whole shape of
# `infra/privileged/` is that it has none. Overriding them here changes the probe and the
# printed commands and nothing else; if a host really does put nginx elsewhere, the
# privileged script's constants are the place to say so, once, as root.
NGINX_CONF_DIR=${NGINX_CONF_DIR:-/etc/nginx/conf.d}
NGINX_SNIPPET_DIR=${NGINX_SNIPPET_DIR:-/etc/nginx/snippets}

# The oldest nginx that can LOAD `infra/nginx/`. Not a preference and not a hardening
# floor: the templates use the standalone `http2 on;` directive, which appeared in nginx
# 1.25.1, and an older binary refuses the whole configuration rather than that one line.
# Read by `preflight_plan`; the argument is at the check.
NGINX_MIN_VERSION=${NGINX_MIN_VERSION:-1.25.1}

# Cloudflare publishes its edge ranges and changes them. `whyb-origin.conf` carries
# the date it was last refreshed; past this age the deploy stops, because a stale list
# does not degrade gracefully — it either blocks live traffic or trusts an address
# Cloudflare has released.
CLOUDFLARE_IPS_MAX_AGE_DAYS=${CLOUDFLARE_IPS_MAX_AGE_DAYS:-180}

# ONE IMAGE PER COMMIT, and this is what makes a rollback cheap enough to take.
#
# `compose.prod.yml` names the image `whyb/app:${WHYB_IMAGE_TAG:-local}` and
# NOTHING used to set that variable, so every build overwrote one mutable `:local` tag.
# Two consequences, both paid during an incident: a rollback had no artefact to go back to
# and meant a full serial `docker build` on a degraded host, and an api-only build replaced
# the image `voice-runtime` would use at its NEXT recreate — hard rule 3 held at the
# container level and not at the artefact level.
#
# The tag is the commit, so an artefact is identifiable, a rollback lands on a build that
# already exists, and `IMAGE_KEEP` bounds what that costs on disk. 12 hex characters: long
# enough that a collision is not a thing that happens to a repository, short enough to read
# in `docker image ls`.
IMAGE_REPO=${IMAGE_REPO:-whyb/app}
IMAGE_KEEP=${IMAGE_KEEP:-5}

# Where the nginx step hands its rendered files to root. FIXED, and that is the point:
# `infra/privileged/sudoers.d/whyb-deploy` grants exactly one command with an EMPTY
# argument list, so the privileged script cannot be told which files to install — it reads
# this directory and validates everything in it. See `infra/privileged/README.md`.
NGINX_STAGING_ROOT=${NGINX_STAGING_ROOT:-/var/lib/whyb/nginx-staging}
NGINX_APPLY=${NGINX_APPLY:-/usr/local/sbin/whyb-nginx-apply}

# The call loop's image, named as `compose.voice.yml` names it and tagged the same way.
VOICE_COMPOSE_FILE=${VOICE_COMPOSE_FILE:-compose.voice.yml}
VOICE_IMAGE_REPO=${VOICE_IMAGE_REPO:-whyb/voice-worker}

# --- a server that runs the call loop and nothing else (D-1140) ---------------------------
# `scripts/deploy/voice-server-setup.sh` writes the role. There, only the loop and its nginx site are
# ever planned, no `.env` of the application is asked for, and what the app server's GitHub variables
# say is known from the set-up itself, so a stale variable cannot point it at another domain.
SERVER_ROLE_FILE=${SERVER_ROLE_FILE:-/etc/whyb/server-role}
voice_only() {
  [[ -r "$SERVER_ROLE_FILE" && "$(cat "$SERVER_ROLE_FILE")" == voice ]]
}

if voice_only; then
  COMPOSE_PROJECT=whyb-voice
  IMAGE_REPO=$VOICE_IMAGE_REPO
  NGINX_AUTO_RELOAD=1
  TLS_LIVE_DIR=/etc/ssl/whyb/live
  ORIGIN_CERT_PATH=/etc/ssl/whyb/origin.pem
  ORIGIN_KEY_PATH=/etc/ssl/whyb/origin.key
  ROOT_DOMAIN=""
  if [[ -r "$ROOT/.env.voice" ]]; then
    ROOT_DOMAIN=$(sed -nE 's#^WORKER_API_BASE_URL=https?://api\.([^/:]+).*#\1#p' "$ROOT/.env.voice" | tail -n 1 | tr -d '\r')
  fi
  if [[ -r /etc/nginx/certs/whyb-origin-pull-ca.pem ]]; then CF_ORIGIN_PULL=on; else CF_ORIGIN_PULL=off; fi
fi

readonly ALL_COMPONENTS=(api voice-runtime workers workers-bulk voice-worker web nginx)

# Set by `run_migrations` when it recognised a rollback and left the schema alone. Declared
# here because `set -u` is on and the summary reads it whether or not migrations ran.
MIGRATIONS_SKIPPED=0

# --- output -------------------------------------------------------------------------
STEP="startup"

log()  { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[warn]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[abort]\033[0m %s\n' "$*" >&2; exit 1; }
step() { STEP="$1"; log "$1"; }

on_error() {
  local code=$?
  printf '\n\033[1;31m========================= DEPLOY FAILED =========================\033[0m\n' >&2
  printf 'step   : %s\n' "$STEP" >&2
  printf 'exit   : %s\n' "$code" >&2
  printf 'commit : %s\n' "$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)" >&2
  printf 'db rev : %s\n' "${DB_REVISION_BEFORE:-not read}" >&2
  printf '\nNothing after the failing step ran. What is running now is whatever was\n' >&2
  printf 'running before this step — see runbooks/deploy-failed.md, which is ordered by\n' >&2
  printf 'WHICH step failed, because the recovery for a failed build and a failed swap\n' >&2
  printf 'are not the same procedure.\n' >&2
  printf '\033[1;31m=================================================================\033[0m\n' >&2
  exit "$code"
}
trap on_error ERR

# --- shared with the daily hygiene job ------------------------------------------------
# Sourced AFTER `log`/`warn` exist, deliberately: `docker-reclaim.sh` only defines its own
# plain-text fallbacks when the caller has none, so this file's coloured output is what a
# deploy prints and a systemd unit still gets readable lines.
# shellcheck source=scripts/deploy/host-lock.sh
source "$ROOT/scripts/deploy/host-lock.sh"
# shellcheck source=scripts/deploy/docker-reclaim.sh
source "$ROOT/scripts/deploy/docker-reclaim.sh"

# --- argument parsing ---------------------------------------------------------------
MODE=changed
DRY_RUN=0
DO_PULL=1
EXPECTED_SHA=""
CHECKOUT_SHA=""
SELECTED=()
WEB_BUILD=""

usage() { sed -n '2,65p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --all)          MODE=all; shift ;;
    --changed)      MODE=changed; shift ;;
    --dry-run)      DRY_RUN=1; shift ;;
    --no-pull)      DO_PULL=0; shift ;;
    --expected-sha) EXPECTED_SHA=${2:?--expected-sha needs a value}; shift 2 ;;
    --web-build)    WEB_BUILD=${2:?--web-build needs a file}; shift 2 ;;
    --checkout)
      CHECKOUT_SHA=${2:?--checkout needs a value}
      # A COMMIT, never a ref. `--checkout main` would deploy whatever the branch points
      # at by the time this line runs, which is the exact ambiguity `--expected-sha`
      # exists to remove — and the caller that reaches for this flag is rolling back,
      # i.e. is choosing one artefact on purpose. Hex only, so the value is also
      # incapable of being an option or a path.
      [[ "$CHECKOUT_SHA" =~ ^[0-9a-f]{7,40}$ ]] \
        || die "--checkout takes a commit sha (7-40 hex chars), not '$CHECKOUT_SHA'.
     A branch or tag name is refused on purpose: it names whatever it points at when this
     runs, and this flag exists to deploy one specific artefact."
      DO_PULL=0
      shift 2 ;;
    -h|--help)      usage; exit 0 ;;
    -*)             die "unknown option: $1 (try --help)" ;;
    *)
      # shellcheck disable=SC2076  # literal match is exactly what is wanted here
      [[ " ${ALL_COMPONENTS[*]} " == *" $1 "* ]] || die "unknown component: $1 (known: ${ALL_COMPONENTS[*]})"
      SELECTED+=("$1"); MODE=explicit; shift ;;
  esac
done

# A ROLLBACK DEPLOYS EVERYTHING unless components are named. `--changed` diffs the recorded
# `deployed-sha` against HEAD, and that pointer only advances after a deploy that finished:
# when the release being rolled away from failed half way (migrated, workers swapped, api
# red), the pointer still names the commit being rolled back TO, the diff is empty, and the
# rollback would print "nothing to deploy" and exit 0 with the broken workers still running.
# The workflow's rollback dispatch passes `--checkout <sha>` alone, so this cannot be left to
# the caller remembering `--all`.
if [[ -n "$CHECKOUT_SHA" && "$MODE" == changed ]]; then
  MODE=all
fi

cd "$ROOT"

compose() { docker compose -p "$COMPOSE_PROJECT" -f "$COMPOSE_FILE" "$@"; }
# No `-p`: the file names its own project, which a deploy of this one must never reach.
voice_compose() { docker compose -f "$VOICE_COMPOSE_FILE" "$@"; }

# Does this server run the call loop itself? Its environment file, which only a human places, is
# the answer: a server without it has nothing to deploy, and a container that is down for a moment
# does not change what the server is for. A release from before the loop has no file for it: rolled
# back to, it leaves the loop that is running alone and deploys the rest.
voice_worker_here() { [[ -f "$ROOT/.env.voice" && -f "$ROOT/$VOICE_COMPOSE_FILE" ]]; }

# --- 1. preflight -------------------------------------------------------------------
# Everything here is a refusal, not a fix. A deploy script that repairs its own
# preconditions is a deploy script whose preconditions nobody knows.

preflight() {
  step "preflight"

  for tool in git docker curl envsubst; do
    command -v "$tool" >/dev/null || die "$tool is not installed on this host"
  done
  docker compose version >/dev/null 2>&1 \
    || die "docker compose v2 plugin is missing (v2.24+ required — DEPLOYMENT §2)"

  [[ -f "$ROOT/$COMPOSE_FILE" ]] || die "missing $ROOT/$COMPOSE_FILE"
  [[ -f "$ROOT/Dockerfile" ]]    || die "missing $ROOT/Dockerfile"

  check_dev_compose_cannot_collide
  if ! voice_only; then preflight_app_env; fi

  git -C "$ROOT" rev-parse --git-dir >/dev/null 2>&1 || die "$ROOT is not a git checkout"
  if [[ -n "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ]]; then
    git -C "$ROOT" status --short --untracked-files=no >&2
    die "the checkout has local modifications. A deploy from an edited tree deploys
     something that was never reviewed and never built in CI. Commit it or discard it."
  fi

  # Disk is REPORTED here and DECIDED at `reclaim_disk`, which runs immediately before the
  # build. Two reasons it is that way round. Reclaiming needs to run after the tombstone
  # sweep (a Dead container holds an image) and as close to the build as possible, because
  # anything measured earlier is a number, not a guarantee. And a refusal here would be a
  # refusal that could not RECLAIM — which is exactly the half-answer this repo used to
  # have. `--dry-run` exits before the ladder, so the warning below is the only disk signal
  # a dry run gets, and it is worth having.
  local free_gb
  free_gb=$(reclaim_free_gb "$ROOT")
  log "disk: ${free_gb}GB free (min of $ROOT and the docker root)"
  (( free_gb >= RECLAIM_PURGE_FLOOR_GB )) || warn \
    "that is below the ${RECLAIM_PURGE_FLOOR_GB}GB build floor. The pre-build step will
     escalate through the reclaim ladder before building, and may give up this host's
     rollback images to do it (scripts/deploy/docker-reclaim.sh)."

  check_cloudflare_ip_age
}

# What the application cannot run without, and the call loop's own server never holds.
preflight_app_env() {
  # The one precondition this script will never satisfy for you.
  [[ -f "$ROOT/.env" ]] || die \
    ".env is missing at $ROOT/.env. Deploy scripts NEVER write secrets (DEPLOYMENT §6):
     place it by hand from the secrets manager, then re-run. Pydantic Settings will fail
     fast on anything still missing from it."

  # Not fatal — a wrong mode is the operator's to fix and stopping a deploy over it would
  # be worse than the exposure — but it is said out loud every single time.
  local mode
  mode=$(stat -c '%a' "$ROOT/.env")
  [[ "$mode" == "600" || "$mode" == "400" ]] \
    || warn ".env is mode $mode; it holds every bootstrap credential. chmod 600 it."

  # The object store's credentials, checked by NAME and never by value. botocore resolves
  # these itself — nothing in the tree passes them to boto3 — so a `.env` without them
  # produces a platform that boots, passes every fail-fast check, reports 200 on
  # `/healthz`, and then cannot copy a single recording: `NoCredentialsError` at the first
  # `put_object`, three arq retries, DLQ, and a recording that TRAI says we must hold for
  # 90 days and that the vendor's link does not promise to keep. `/healthz/ready` reports
  # them by name too, but that is after the swap; this is before it.
  #
  # `grep`, not a source: this script never sources `.env` (see the mode warning above),
  # and reading a key's PRESENCE never needs its value.
  local credential missing_credentials=()
  for credential in AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY; do
    grep -qE "^${credential}=." "$ROOT/.env" || missing_credentials+=("$credential")
  done
  (( ${#missing_credentials[@]} == 0 )) || die \
    "the object store has no credentials in .env: ${missing_credentials[*]}.
     They are not Settings fields — botocore reads these exact names — so nothing
     refuses at boot and the first failure is a recording copy that lands in the DLQ.
     See DEPLOYMENT §6 tier 1. AWS_REGION is optional and defaults to 'auto' (R2)."

  # PLATFORM_KEK, by NAME, for the same reason and by the same means. It is the key that
  # opens the credential store: every console-managed secret is ciphertext until it
  # unwraps them. It is deliberately NOT in `BOOTSTRAP_REQUIRED` (a worker must boot
  # tolerantly), so a deployment that never had it boots clean and answers /healthz.
  # `runtime_config_missing_keys` DOES name it — this comment claimed otherwise in three
  # places and was wrong in all three — so /healthz/ready goes 503 `config_missing` with
  # PLATFORM_KEK in `fields[]`. That is a red probe on a container already swapped into
  # rotation, which is why the refusal belongs HERE as well: this one catches the deploy,
  # readiness catches the host somebody edited afterwards, and neither covers the other.
  # Losing it later is worse and is not recoverable by any means: every stored credential
  # becomes permanently undecryptable, and no probe can report that at all.
  #
  # PRESENCE, never the value or its length: `apps/api/core/envelope.py` owns the
  # encoding and the length rule and refuses on a short key at read time, and a second
  # copy of that rule here would be a second thing to keep in step. This check moves the
  # ABSENT case from "the first outbound call in production" to "before anything is
  # deployed", which is all it is for.
  grep -qE "^PLATFORM_KEK=." "$ROOT/.env" || die \
    "PLATFORM_KEK is not set in .env. It unwraps every console-managed credential
     (PLATFORM-CONFIG §3/§4), it is env-only by design — the store cannot hold the key to
     itself — and nothing refuses at boot without it: the deploy would go green and the
     first vendor call would fail. Generate it into the secrets manager, once per
     deployment, and never lose it:
       python -c \"import base64,os; print(base64.b64encode(os.urandom(32)).decode())\""
}

# --- 1b. the refusals that need to know the PLAN --------------------------------------
#
# SEPARATE FUNCTION, AND THIS IS WHY. These checks arrived inside `preflight()` guarded by
# `in_plan web` / `in_plan nginx` — and `preflight` runs BEFORE `resolve_plan`, so `PLAN`
# was an unset array. Under `set -u`, bash 4.4+ expands `"${PLAN[@]}"` of an unset array to
# nothing rather than erroring, so `in_plan` answered "no" to every question and every
# check inside those two blocks silently never ran. Not a check that was wrong: a check
# that was NOT THERE, while three documents said it was and the deploy printed nothing
# either way. The class of defect is the one CLAUDE.md calls half-wired.
#
# Called from `main` immediately after `resolve_plan` and BEFORE `--dry-run` exits, so
# `scripts/vps-deploy.sh --dry-run --all` — the first command DEPLOYMENT §9 step 4 tells an
# operator to run — reports a missing browser env file or an unexported ROOT_DOMAIN
# instead of printing a plan that cannot execute. Nothing between it and `preflight` mutates
# anything: only `git pull --ff-only` runs in between.

preflight_plan() {
  step "preflight (plan-scoped)"

  # Every one of these was previously discovered at the step that needed it — i.e. AFTER
  # migrations had run and all three containers had been swapped — so a missing tool or a
  # missing file aborted a deploy that had already half-happened. A precondition found
  # late is a precondition that costs a rollback.

  # The browser tier's configuration. Next loads `.env*` from the PACKAGE directory and
  # inlines every NEXT_PUBLIC_* at BUILD time, so a missing file here does not fail the
  # build — it bakes empty strings into the bundle and ships. The observable result is a
  # console whose API base is `http://localhost:8000`, i.e. every client's browser calling
  # its own machine, behind a page that returns 200 to the health poll.
  if in_plan web; then
    [[ -f "$ROOT/apps/web/.env.local" || -f "$ROOT/apps/web/.env.production" ]] || die \
      "apps/web/.env.local is missing. Next inlines NEXT_PUBLIC_* at BUILD time from the
     PACKAGE directory — the root .env is not read and is forbidden from carrying them
     (apps/web/.env.example). Without it the bundle ships with an empty API base and empty
     browser configuration, and the deploy still reports success. Place it by hand from
     the secrets manager, then re-run."
    # The ONLY copy of this check. `deploy_web` used to repeat it, which is two ways of
    # asking one question and is a defect here even though both worked: the copy at step
    # 10 is the one that fires after migrations have run.
    local tool
    for tool in pnpm pm2; do
      command -v "$tool" >/dev/null || die "$tool is not installed on this host (DEPLOYMENT §2)"
    done

    # THE pm2 LOG DIRECTORY, and it is here because its absence cost a whole deploy.
    # `ecosystem.config.cjs` names `/var/log/whyb/web-*.log`, NOTHING in this
    # repository creates it, and no document listed it as a host prerequisite. pm2 tries
    # to create it, cannot (that path needs root; this script deliberately holds no
    # privilege), and fails the ONE step that runs after migrations and all three
    # container swaps. A half-happened deploy, for a `mkdir`.
    #
    # The path is READ OUT OF the ecosystem file rather than repeated here — a second
    # literal is the drift this project has already paid for twice (D-103/D-105) — and a
    # write is ATTEMPTED rather than inferred from ownership bits, because "owned by us"
    # and "writable by us" differ under a sticky bit, a read-only mount or a stray ACL.
    local log_dir
    log_dir=$(sed -n 's|.*out_file:[[:space:]]*"\(.*\)/[^/]*",|\1|p' \
      "$ROOT/apps/web/ecosystem.config.cjs" | head -n 1)
    [[ -n "$log_dir" ]] || die "could not read out_file from apps/web/ecosystem.config.cjs —
     this preflight cannot tell whether pm2's log directory exists. Check that file."
    [[ -d "$log_dir" ]] && touch "$log_dir/.whyb-write-probe" 2>/dev/null || die \
      "pm2's log directory $log_dir is missing or not writable by $(id -un).
     apps/web/ecosystem.config.cjs writes web-out.log and web-error.log there, pm2 cannot
     create it (that path needs root, and this script holds no privilege), and the failure
     lands on the LAST step of the deploy — after migrations and after every container has
     been swapped. Create it once, as root:
       sudo install -d -o $(id -un) -g $(id -gn) -m 0755 $log_dir"
    rm -f "$log_dir/.whyb-write-probe"
  fi

  # The five the nginx step needs. They are NOT in .env and are not Settings fields — this
  # script never sources .env — so they must be exported in the operator's shell. Checked
  # here rather than at `render_nginx`, which is the last step of the deploy. ACME_WEBROOT
  # is the fifth and is not listed: it has a real default in `render_nginx`, and demanding
  # an export for a value that defaults correctly trains people to export noise.
  if in_plan nginx; then
    local missing=() var
    for var in ROOT_DOMAIN TLS_LIVE_DIR ORIGIN_CERT_PATH ORIGIN_KEY_PATH; do
      [[ -n "${!var:-}" ]] || missing+=("$var")
    done
    (( ${#missing[@]} == 0 )) || die \
      "the nginx step needs these exported in this shell and they are unset: ${missing[*]}.
     They are deliberately not in .env (this script never sources it) and not Settings
     fields. See DEPLOYMENT §9 step 4."
    assert_site_domain

    # THE VERSION, and it is a REFUSAL because the config does not degrade (D-188).
    # `infra/nginx/whyb.conf.template` uses the standalone `http2 on;` directive in all
    # four TLS server blocks. That directive APPEARED IN nginx 1.25.1, replacing the
    # `listen ... http2` parameter deprecated in the same release
    # (https://nginx.org/en/docs/http/ngx_http_v2_module.html#http2 — read Aug 2026). An
    # older nginx does not warn and does not ignore it: `nginx -t` answers
    # `unknown directive "http2"` and the ENTIRE edge fails to load — measured on
    # nginx/1.24.0, and the same file is `test is successful` on 1.27.
    #
    # This matters because DEPLOYMENT §2 said "nginx >= 1.24" and §1 says Ubuntu 22.04:
    # 22.04 ships 1.18 and 24.04 ships 1.24, so BOTH documented baselines were versions
    # this config cannot load. §2 now says 1.25.1 and this is the check that means it.
    #
    # Checked whenever nginx is installed, not only under NGINX_AUTO_RELOAD: an operator
    # following the printed install commands by hand hits the identical wall, and the
    # useful moment to learn it is before the deploy rather than at `sudo nginx -t`.
    if command -v nginx >/dev/null; then
      # `nginx -v` writes to stderr, always, on every version.
      local nginx_version
      nginx_version=$(nginx -v 2>&1 | sed -n 's|^nginx version: nginx/\([0-9.]*\).*|\1|p')
      # `sort -V` rather than arithmetic on three fields: it is the tool for this and it
      # gets 1.10 vs 1.9 right, which hand-rolled comparisons famously do not.
      if [[ -z "$nginx_version" ]]; then
        warn "could not parse 'nginx -v' output; skipping the >= $NGINX_MIN_VERSION check.
     Confirm by hand that this nginx knows the 'http2' directive (1.25.1+)."
      elif [[ "$(printf '%s\n%s\n' "$NGINX_MIN_VERSION" "$nginx_version" | sort -V | head -1)" \
              != "$NGINX_MIN_VERSION" ]]; then
        die "nginx is $nginx_version and this config needs >= $NGINX_MIN_VERSION.
     infra/nginx/whyb.conf.template uses the standalone 'http2 on;' directive, which
     appeared in nginx 1.25.1. On $nginx_version 'nginx -t' fails with
     'unknown directive \"http2\"' and NO server block loads — the whole edge, not one
     vhost. Ubuntu 22.04 ships 1.18 and 24.04 ships 1.24, so a stock VPS needs the
     nginx.org mainline/stable repository. Do not 'fix' this by reverting the template to
     'listen 443 ssl http2' — that spelling is deprecated and warns on every reload."
      fi
    fi

    # Only when the script is going to touch /etc/nginx. Unset, it renders and prints the
    # install commands, and none of this is needed.
    if [[ "$NGINX_AUTO_RELOAD" == "1" ]]; then
      command -v nginx >/dev/null || die "NGINX_AUTO_RELOAD=1 but nginx is not installed
     on this host (DEPLOYMENT §2 baseline)."
      for var in NGINX_CONF_DIR NGINX_SNIPPET_DIR; do
        [[ -d "${!var}" ]] || die "$var is ${!var}, which is not a directory. nginx is
     either not installed the way DEPLOYMENT §5 expects or these overrides point at
     nothing; either way the install step would create files nginx never reads."
      done
      # THE EXACT COMMAND, not `sudo -n true`. The policy in
      # `infra/privileged/sudoers.d/whyb-deploy` grants ONE command and nothing else, so
      # `sudo -n true` is refused on a correctly configured host — it would have failed the
      # deploy for having the right policy. `sudo -n -l <path>` asks the question actually
      # worth asking ("may this account run THAT, without a prompt?") and exits non-zero
      # when the answer is no.
      #
      # `-n` matters for the same reason it always did: the install step is unattended under
      # CD, and a sudo that PROMPTS there does not fail — it blocks, holding the deploy open
      # until the job times out 45 minutes later, with the container swap already done and
      # the edge config not.
      [[ -x "$NGINX_APPLY" ]] || die "NGINX_AUTO_RELOAD=1 but $NGINX_APPLY is not
     installed. It is the root-owned, argument-free script that installs and tests the edge
     config; install it per infra/privileged/README.md §2 before enabling auto-reload."
      sudo -n -l "$NGINX_APPLY" >/dev/null 2>&1 || die "this account may not run
     $NGINX_APPLY without a password prompt. Install infra/privileged/sudoers.d/whyb-deploy
     and check it with 'sudo -l -U <deploy-user>' — sudo silently IGNORES any file in
     /etc/sudoers.d whose name contains a dot, so a policy installed under the wrong name
     is not a policy. Under CD a prompting sudo does not fail, it hangs until the job times
     out — with the containers already swapped."

      # The fixed handover directory. Checked here rather than at the nginx step, which is
      # the LAST thing a deploy does: a missing staging directory discovered there costs a
      # deploy that has already migrated the database and swapped all three containers.
      local staged
      for staged in "$NGINX_STAGING_ROOT/conf.d" "$NGINX_STAGING_ROOT/snippets"; do
        [[ -d "$staged" && -w "$staged" ]] || die "$staged is missing or not writable by
     this account. It is where the deploy hands rendered config to root; the privileged
     script reads that path and nothing else, because the sudoers grant permits no
     arguments. Create it per infra/privileged/README.md §2."
      done
    fi
  fi

  # --- host capacity, for the two components that have a hard requirement ------------
  #
  # Both are stated as rules in DEPLOYMENT §2/§2a and neither was ever checked, so the
  # first symptom of each is a deploy that has already half-happened.

  # `next build` peaks over 2GB. §2 requires 2GB of swap for exactly this, and the OOM
  # killer takes the build with no error message — `deploy-failed.md` §5 lists it as the
  # first cause of "the build just stopped". Read from /proc rather than `free`, whose
  # output format is localised.
  if in_plan web; then
    local swap_kb=0
    if [[ -r /proc/meminfo ]]; then
      swap_kb=$(awk '/^SwapTotal:/ {print $2}' /proc/meminfo)
    fi
    (( swap_kb >= 1000000 )) || warn "swap is $(( swap_kb / 1024 ))MB; DEPLOYMENT §2 wants
     2GB for the web build. \`next build\` peaks over 2GB and an OOM kill leaves no error,
     only a build that stopped. This is a warning rather than a refusal because a bigger
     box legitimately needs no swap — check free RAM before ignoring it."
  fi

  # §2a is unambiguous: "NEVER more workers than vCPU — each one saturates a core, so
  # oversubscribing trades throughput for context switching." The default is 1, for the
  # starter box (§2b); a value above the host's vCPU silently costs ack latency, the one
  # budget hard rule 3 spends. A refusal, not a warning: the honest fix is fewer workers
  # and a lower supported concurrency, and it is one environment variable.
  if in_plan voice-worker; then
    # By NAME and never by value, like the object store's above.
    local voice_key voice_missing=()
    for voice_key in WORKER_API_BASE_URL WORKER_API_TOKEN; do
      grep -qE "^${voice_key}=." "$ROOT/.env.voice" || voice_missing+=("$voice_key")
    done
    (( ${#voice_missing[@]} == 0 )) || die \
      "the call loop's settings are missing from .env.voice: ${voice_missing[*]}.
     runbooks/voice-worker.md says where each value comes from."
  fi

  if in_plan voice-runtime; then
    # THE VALUE THIS CHECK READS MUST BE THE VALUE THE CONTAINER GETS, and it was not.
    # `compose.prod.yml` interpolates `${VOICE_RUNTIME_WORKERS:-1}`, and compose resolves
    # that from the shell FIRST and from the project `.env` second. This check only ever
    # looked at the shell — so `VOICE_RUNTIME_WORKERS=1` sitting in `.env`, which is where
    # a durable host setting belongs, left the refusal reading the default (then 4) and aborting
    # a deploy that would have started exactly one worker. The mirror case is worse: a
    # future check that passed on a shell value while `.env` said something larger would
    # wave through the oversubscription it exists to prevent.
    #
    # `grep`, not `source`: this script never sources `.env` (see the mode warning above),
    # and the same one-key read is already how the object-store credentials are checked.
    local vcpu workers from_env
    vcpu=$(nproc)
    from_env=$(sed -n 's/^VOICE_RUNTIME_WORKERS=[[:space:]]*"\{0,1\}\([0-9]\{1,\}\)"\{0,1\}[[:space:]]*$/\1/p' \
      "$ROOT/.env" 2>/dev/null | tail -n 1)
    workers=${VOICE_RUNTIME_WORKERS:-${from_env:-1}}
    (( workers <= vcpu )) || die \
      "VOICE_RUNTIME_WORKERS is $workers on a ${vcpu}-vCPU host. DEPLOYMENT §2a: never more
     workers than vCPU — each saturates a core, and oversubscription is paid out of the
     500ms ack budget on the service carrying live calls. Set VOICE_RUNTIME_WORKERS=$vcpu
     (and read §2a's table: fewer workers means a lower supported concurrency, which is the
     honest answer on this box)."
  fi
}

# The deploy root is a checkout of this repository, so `docker-compose.yml` — the DEV
# infra file — is always sitting next to `compose.prod.yml`, and `docker compose` with no
# `-f` picks the dev one. What made that dangerous was not its presence, it was its
# ABSENT project name: compose falls back to the directory basename, `/var/www/whyb`
# is `whyb`, and `compose.prod.yml` declares `name: whyb`. One project, two files,
# both defining a service called `redis` — so a bare `docker compose up -d` recreated
# PRODUCTION redis from the dev definition (no `--appendonly yes`, no `redis-data`
# volume: the ARQ queue and the webhook dedupe keys, gone), published Postgres and MinIO
# on 0.0.0.0 behind ufw rules that do not filter Docker's nat/FORWARD entries, and
# `docker compose down -v` took the production volumes with it.
#
# So this refuses a MISSING OR COLLIDING project name rather than the file itself —
# refusing the file would refuse every deploy, since it is committed and always there.
check_dev_compose_cannot_collide() {
  local dev="$ROOT/docker-compose.yml" declared
  [[ -f "$dev" ]] || return 0

  # Top-level `name:` only — column 0, so a `name:` nested under a service cannot answer
  # for the project. `if grep` rather than `grep || true`: no-match is an expected answer
  # here, and the header of this file promises no `|| true` anywhere in it.
  declared=""
  if declared=$(grep -m1 -E '^name:[[:space:]]*[^[:space:]]' "$dev"); then
    declared=${declared#name:}
    declared=${declared//[[:space:]]/}
  fi

  [[ -n "$declared" ]] || die \
    "$dev declares no top-level 'name:', so compose would default its project to this
     directory's basename ($(basename "$ROOT")). If that equals the production project
     ($COMPOSE_PROJECT), a bare 'docker compose up -d' here recreates production redis
     from the DEV definition — no appendonly, no redis-data volume — and 'down -v'
     deletes the production volumes. Add 'name: whyb-dev' to it."

  [[ "$declared" != "$COMPOSE_PROJECT" ]] || die \
    "$dev declares 'name: $declared', which is the production compose project. Two files
     addressing one project both define a 'redis' service; the dev one has no persistence.
     Give the dev file its own project name."
}

check_cloudflare_ip_age() {
  # BOTH FILES CARRY THE RANGES NOW and both carry the stamp: `origin-trust.conf` decides
  # who may connect, `snippets/whyb-origin.conf` decides whose `CF-Connecting-IP` to
  # trust. Checking only one would let the other go stale silently — and the stale one
  # would be the security control either way round.
  local conf stamp age_days
  for conf in "$ROOT/infra/nginx/origin-trust.conf.template" \
              "$ROOT/infra/nginx/snippets/whyb-origin.conf"; do
  [[ -f "$conf" ]] || die "missing $conf"
  # `if grep`, not `grep || true`. The header of this file says there is no `|| true` in
  # it and none should be added; there was one, here, and it made that sentence false in
  # the one place a reader checks it. A no-match is an expected answer, and `if` is how
  # bash asks for one without turning off the setting that makes every OTHER failure loud.
  stamp=""
  if stamp=$(grep -m1 -oE 'CLOUDFLARE_IPS_UPDATED: [0-9]{4}-[0-9]{2}-[0-9]{2}' "$conf"); then
    stamp=${stamp##* }
  fi
  [[ -n "$stamp" ]] || die "$conf carries no CLOUDFLARE_IPS_UPDATED stamp; refusing to
     install an origin allowlist of unknown age"
  age_days=$(( ( $(date -u +%s) - $(date -u -d "$stamp" +%s) ) / 86400 ))
  (( age_days <= CLOUDFLARE_IPS_MAX_AGE_DAYS )) || die \
    "Cloudflare IP ranges in $conf were last refreshed $stamp (${age_days} days ago).
     Refresh from https://www.cloudflare.com/ips-v4 and /ips-v6, update the stamp, commit,
     and redeploy. A stale list either blocks live traffic or trusts a released address."
  log "cloudflare ranges in $(basename "$conf") refreshed $stamp (${age_days}d ago, limit ${CLOUDFLARE_IPS_MAX_AGE_DAYS}d)"
  done
}

# --- 2. get to the commit CI validated ----------------------------------------------

sync_checkout() {
  step "sync checkout"
  if [[ -n "$CHECKOUT_SHA" ]]; then
    # THE ROLLBACK PATH, and the reason it lives here rather than in the caller. Before
    # this flag the documented rollback was two commands — `git checkout <sha>` then
    # `vps-deploy.sh --all --no-pull` — which meant every caller that wanted to roll back
    # had to know how to move the checkout. `.github/workflows/deploy.yml` is such a
    # caller and cannot be trusted with a second copy of that knowledge: a workflow that
    # does its own git surgery is a workflow that drifts from this file. One flag, one
    # place, and `scripts/check_deploy_workflow.py` refuses a workflow that reaches past
    # it.
    log "--checkout: moving the deploy checkout to $CHECKOUT_SHA"
    git -C "$ROOT" fetch --prune origin
    git -C "$ROOT" rev-parse --verify --quiet "${CHECKOUT_SHA}^{commit}" >/dev/null \
      || die "$CHECKOUT_SHA is not a commit in this checkout, even after fetching origin.
     Check the sha against 'git -C $ROOT log --oneline' or .deploy-state/history."
    # Detached on purpose: the tree is deliberately off the branch tip, and the pull path
    # below refuses to run from there rather than silently undoing this.
    git -C "$ROOT" checkout --detach "$CHECKOUT_SHA"
  elif (( DO_PULL )); then
    # A detached HEAD here means a previous run rolled this host back. `git pull --ff-only`
    # from detached HEAD fails with a message about no upstream, which reads like a git
    # misconfiguration and not like what it is.
    git -C "$ROOT" symbolic-ref -q HEAD >/dev/null || die \
      "the checkout is detached at $(git -C "$ROOT" rev-parse --short HEAD), which is what a
     rollback leaves behind. This deploy would have pulled straight back onto the branch
     tip — i.e. undone the rollback — so it stops instead.
       roll forward to a fix:  scripts/vps-deploy.sh --checkout <sha> --all
       resume automatic CD:    git -C $ROOT checkout production
     Automatic deploys stay stuck here until one of those is run, by design."
    # This shell goes on reading the copy of this file it started with (git replaces the file, it
    # does not rewrite it), so the step the new commit adds to this script first runs on the deploy
    # after. A check a release needs on its own deploy belongs in the new image or compose file.
    git -C "$ROOT" pull --ff-only
  else
    log "--no-pull: deploying the tree as it stands"
  fi

  HEAD_SHA=$(git -C "$ROOT" rev-parse HEAD)

  # The SHA gate. CI proved a specific commit; without this check a deploy triggered by
  # that CI run can quietly ship a LATER commit that nothing has tested — the race is
  # real and it is silent, because the deploy still succeeds.
  if [[ -n "$EXPECTED_SHA" && "$HEAD_SHA" != "$EXPECTED_SHA" ]]; then
    die "HEAD is $HEAD_SHA but CI validated $EXPECTED_SHA.
     This deploy would ship untested code. Re-run CI on HEAD, or deploy that commit."
  fi

  # EXPORTED, because compose reads it from the environment for every `build`, `run` and
  # `up` in this script. Set here rather than at the build step so that the migrate `run`,
  # the bootstrap-env `run` and each swap all resolve the SAME artefact as the build did —
  # a deploy where those disagree is one nobody can reason about afterwards.
  export WHYB_IMAGE_TAG="${HEAD_SHA:0:12}"
  IMAGE_REF="$IMAGE_REPO:$WHYB_IMAGE_TAG"

  log "deploying $HEAD_SHA as $IMAGE_REF"
}

# --- 3. which components ------------------------------------------------------------
# THE PATH MAP. One table, read in one place, so "does this change touch voice-runtime?"
# has exactly one answer and it is reviewable in a diff.
#
# Deliberately over-inclusive rather than clever: `uv.lock`, `pyproject.toml`, the
# Dockerfile and the compose file change what EVERY python service contains, so they
# deploy all three. Under-selecting here means a container running code that no longer
# matches the tree — which is invisible until something behaves like the old version.

components_for_paths() {
  local -A hit=()
  local path
  while IFS= read -r path; do
    [[ -n "$path" ]] || continue
    case "$path" in
      apps/web/*|pnpm-lock.yaml|pnpm-workspace.yaml|package.json)
        hit[web]=1 ;;
      infra/nginx/*)
        hit[nginx]=1 ;;
      # Shared foundations: every python service is built from them.
      # The call loop is built from the shared package too, and has a lock of its own.
      packages/shared/*)
        hit[api]=1; hit[voice-runtime]=1; hit[workers]=1; hit[workers-bulk]=1; hit[voice-worker]=1 ;;
      apps/voice-worker/*|compose.voice.yml)
        hit[voice-worker]=1 ;;
      uv.lock|pyproject.toml|Dockerfile|compose.prod.yml|apps/__init__.py)
        hit[api]=1; hit[voice-runtime]=1; hit[workers]=1; hit[workers-bulk]=1 ;;
      # `apps/api/core` is a LIBRARY, imported by voice-runtime (see its module
      # docstring). Sharing library code is not deploy coupling; pretending it is not
      # shared would be a lie that ships a stale receiver.
      apps/api/core/*)
        hit[api]=1; hit[voice-runtime]=1; hit[workers]=1; hit[workers-bulk]=1 ;;
      # The rest of what voice-runtime loads from apps/api: the session, uuid7 and the
      # inbox claim. The set is ALLOWED_APPS_MODULES in
      # tests/voice_runtime_import_surface_test.py; tests/deploy_swap_gates_test.py asks this
      # function about every module in it.
      apps/api/__init__.py|apps/api/db/__init__.py|apps/api/db/base.py|apps/api/db/result.py|apps/api/db/session.py|apps/api/reliability/__init__.py|apps/api/reliability/service.py|apps/api/reliability/engine_intake_keys.py|apps/api/reliability/call_claims.py|apps/api/reliability/held_callers.py|apps/api/reliability/loop_reading.py|apps/api/reliability/untaken_callers.py|apps/api/reliability/carrier_signing.py|apps/api/reliability/warm_hand_over.py)
        hit[api]=1; hit[voice-runtime]=1; hit[workers]=1; hit[workers-bulk]=1 ;;
      apps/voice-runtime/*)
        hit[voice-runtime]=1 ;;
      # The api imports worker modules too (the redactor, storage, job helpers).
      apps/workers/*)
        hit[api]=1; hit[workers]=1; hit[workers-bulk]=1 ;;
      # The seed data the api and the workers read at run time (retention defaults,
      # vertical templates).
      scripts/seed.py|scripts/__init__.py)
        hit[api]=1; hit[workers]=1; hit[workers-bulk]=1 ;;
      # Read at run time from the image: `core/alarm_guide` takes each alarm mail's "what it
      # means / what to do" from alarm-index.md, and the admin Pip searches the runbooks.
      # Not voice-runtime: its alarm mails take the new text at its next deploy, because a
      # document edit is not worth an ack gap on the receiver (hard rule 3).
      runbooks/*)
        hit[api]=1; hit[workers]=1; hit[workers-bulk]=1 ;;
      # Everything else under apps/api is the monolith proper. Workers import it
      # (the post-call pipeline is built on those modules); voice-runtime does not.
      apps/api/*)
        hit[api]=1; hit[workers]=1; hit[workers-bulk]=1 ;;
      # A new revision changes the schema every service reads.
      alembic/*|alembic.ini)
        hit[api]=1; hit[voice-runtime]=1; hit[workers]=1; hit[workers-bulk]=1 ;;
    esac
  done
  local component
  for component in "${ALL_COMPONENTS[@]}"; do
    if [[ -n "${hit[$component]:-}" ]]; then printf '%s\n' "$component"; fi
  done
}

# The commit every component is known to be running, or nothing when there is no usable
# record: a first deploy, or a state file naming a commit this checkout does not have (a
# force-push, a re-clone).
last_deployed_sha() {
  local last=""
  [[ -f "$STATE_DIR/deployed-sha" ]] && last=$(cat "$STATE_DIR/deployed-sha")
  if [[ -n "$last" ]] && git -C "$ROOT" cat-file -e "${last}^{commit}" 2>/dev/null; then
    printf '%s\n' "$last"
  fi
}

# Drops from a list of components what this server does not run, so it is neither deployed here nor
# counted as waiting to be: the call loop on a server without it, and on the loop's own server
# everything but the loop and its site.
on_this_host() {
  local component
  while IFS= read -r component; do
    if voice_only && [[ "$component" != voice-worker && "$component" != nginx ]]; then continue; fi
    if [[ "$component" != voice-worker ]] || voice_worker_here; then printf '%s\n' "$component"; fi
  done
}

# Components whose inputs differ between the last recorded deploy and HEAD — every
# component when there is no usable record, because guessing a subset from an unknown
# baseline would silently skip a service.
components_since_last_deploy() {
  local last
  last=$(last_deployed_sha)
  if [[ -z "$last" ]]; then
    printf '%s\n' "${ALL_COMPONENTS[@]}" | on_this_host
  else
    git -C "$ROOT" diff --name-only "$last" HEAD | components_for_paths | on_this_host
  fi
}

# The call loop changed and this server does not run it. Said once, because the loop may be on
# Pipecat Cloud, which nothing here can deploy or ask.
note_loop_elsewhere() {
  local last
  voice_worker_here && return 0
  if [[ -f "$ROOT/.env.voice" ]]; then
    warn "this release has no call loop, so the one running on this server is left as it is. An
     API this old answers no call that reaches it."
    return 0
  fi
  last=$(last_deployed_sha)
  [[ -n "$last" ]] || return 0
  if git -C "$ROOT" diff --name-only "$last" HEAD | components_for_paths | grep -x voice-worker >/dev/null; then
    warn "the call loop (apps/voice-worker) changed and does not run on this server. If calls use it on Pipecat Cloud, deploy it there too: pipecat cloud deploy --config-file apps/voice-worker/pcc-deploy.toml"
  fi
}

resolve_plan() {
  step "resolve plan"
  if voice_only; then
    # Otherwise the plan would be empty, and the commit recorded as deployed with no loop running.
    voice_worker_here || die "this is the call loop's own server and its settings are not here yet:
     sudo scripts/deploy/voice-server-setup.sh settings https://api.<your domain>"
    local named
    for named in ${SELECTED[@]+"${SELECTED[@]}"}; do
      [[ "$named" == voice-worker || "$named" == nginx ]] || die \
        "$named does not run on this server: it is the call loop's own. Deploy it on the application's."
    done
  fi
  case "$MODE" in
    explicit) PLAN=("${SELECTED[@]}") ;;
    all)      mapfile -t PLAN < <(printf '%s\n' "${ALL_COMPONENTS[@]}" | on_this_host) ;;
    changed)
      local last
      last=$(last_deployed_sha)
      mapfile -t PLAN < <(components_since_last_deploy)
      if [[ -z "$last" ]]; then
        log "no usable last-deployed SHA — deploying every component"
      else
        log "changed since ${last:0:12}: ${PLAN[*]:-nothing}"
      fi
      ;;
  esac

  # `workers` NAMES BOTH WORKER SERVICES (D-929). They run one image and split one job
  # list between two queues, so a release that moves a job onto the bulk queue must reach
  # both, and the deploy command the founder already types (`api voice-runtime workers
  # web`) keeps deploying everything. `workers-bulk` alone still deploys only that.
  if in_plan workers && ! in_plan workers-bulk; then
    PLAN+=(workers-bulk)
  fi

  if in_plan voice-worker && ! voice_worker_here; then
    [[ ! -f "$ROOT/.env.voice" ]] || die "this release has no call loop: there is no $ROOT/$VOICE_COMPOSE_FILE in it."
    die "this server does not run the call loop: there is no $ROOT/.env.voice.
     To run it here: runbooks/voice-worker.md. On Pipecat Cloud it is deployed with
       pipecat cloud deploy --config-file apps/voice-worker/pcc-deploy.toml"
  fi
  # The command already typed for a release (`api voice-runtime workers web`) carries the loop
  # when it changed, so the two halves of a call do not stay a release apart by omission. Its
  # calls finish on the old one, so this costs no call. Not `grep -q`: it stops reading at the
  # match, and under `pipefail` the writer it cuts off would turn a match into "no".
  if in_plan api && ! in_plan voice-worker && voice_worker_here \
     && components_since_last_deploy | grep -x voice-worker >/dev/null; then
    PLAN+=(voice-worker)
  fi
  note_loop_elsewhere

  if (( ${#PLAN[@]} == 0 )); then
    log "nothing to deploy — HEAD is already live. (Use --all to force.)"
    # Nothing between the pointer and HEAD maps to a component, so every component already
    # runs what HEAD would build: the pointer moves to HEAD. Left behind, it keeps HEAD
    # looking undeployed to `scripts/deploy/auto-deploy.sh`, which then takes a full
    # pre-deploy backup every two minutes until the next code push, and that backup's
    # keep-10 retention rotates out the dump taken before the last real migration.
    if (( ! DRY_RUN )); then
      mkdir -p "$STATE_DIR"
      printf '%s\n' "$HEAD_SHA" > "$STATE_DIR/deployed-sha"
      printf '%s %s image=none migrations=none (nothing to deploy)\n' \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$HEAD_SHA" >> "$STATE_DIR/history"
    fi
    exit 0
  fi
  log "plan: ${PLAN[*]}"
}

in_plan() {
  local want=$1 item
  for item in "${PLAN[@]}"; do [[ "$item" == "$want" ]] && return 0; done
  return 1
}

python_services_in_plan() {
  local service
  for service in api voice-runtime workers workers-bulk; do
    if in_plan "$service"; then printf '%s\n' "$service"; fi
  done
}

# --- 4. build -----------------------------------------------------------------------

sweep_tombstones() {
  step "sweep dead containers"
  # Docker `Dead`-state ghosts break compose's rename-on-recreate (DEPLOYMENT §10), and
  # the symptom is a rename error that reads like a bug in compose.
  #
  # DELIBERATELY NOT the playbook's `sudo rm -rf /var/lib/docker/containers/<id>`. An
  # automated `rm -rf` under the daemon's own state directory, running unattended on
  # every deploy, is a bigger hazard than the problem — the recovery for one bad id is
  # a rebuilt Docker host. This DETECTS and refuses with the exact command instead, so a
  # human deletes it having read what they are deleting.
  local dead
  dead=$(docker ps -a --filter "label=com.docker.compose.project=$COMPOSE_PROJECT" \
                     --filter "status=dead" --format '{{.ID}} {{.Names}}')
  [[ -z "$dead" ]] && { log "no dead containers"; return 0; }
  printf '%s\n' "$dead" >&2
  die "dead-state containers exist in project $COMPOSE_PROJECT (above). Compose cannot
     recreate over them. Remove each one, and if 'docker rm -f' will not:
       sudo rm -rf /var/lib/docker/containers/<id>   # then: sudo systemctl restart docker
     Do this by hand, having read the id. This script will not rm -rf under the daemon."
}

build_images() {
  local services
  mapfile -t services < <(python_services_in_plan)
  (( ${#services[@]} )) || { log "no python service in plan — nothing to build"; return 0; }

  # THE ARTEFACT FOR THIS COMMIT MAY ALREADY EXIST, and on the rollback path it usually
  # does. The checkout is verified clean in `preflight`, so the commit fully determines
  # what a build would produce; rebuilding it would burn a serial `docker build` on a host
  # that is, in the case this matters, already degraded. To force one, delete the tag:
  #   docker image rm $IMAGE_REF
  if docker image inspect "$IMAGE_REF" >/dev/null 2>&1; then
    step "build images"
    log "$IMAGE_REF already exists — reusing it (this is what makes a rollback fast)"
    return 0
  fi

  step "build images (serial)"
  # SERIAL, one --build-arg-free service at a time. Parallel builds OOM a 4GB host
  # (DEPLOYMENT §10) and the OOM kills the runner, not the build, so it reads as a CI
  # infrastructure flake rather than as a memory ceiling.
  #
  # All three services share one image (see Dockerfile), so in practice the first build
  # populates the layer cache and the rest are near-instant. The loop exists so that a
  # future split into per-service images does not need a new mechanism.
  local service
  for service in "${services[@]}"; do
    log "building $service"
    compose build "$service"
  done
}

# The call loop's image, from its own lock and its own Dockerfile target.
build_voice_image() {
  local ref="$VOICE_IMAGE_REPO:$WHYB_IMAGE_TAG"
  step "build voice-worker"
  if docker image inspect "$ref" >/dev/null 2>&1; then
    log "$ref already exists — reusing it (this is what makes a rollback fast)"
    return 0
  fi
  voice_compose build voice-a
}

# --- 5. the environment the NEW image will actually see ------------------------------

verify_bootstrap_env() {
  step "verify bootstrap env"
  # DEPLOYMENT §4 step 7, run in the image rather than on the host: what matters is what
  # the process about to serve traffic can read, and that is `.env` as seen through
  # compose's env_file, not whatever the deploy user happens to have exported.
  #
  # BEFORE ANY SWAP, on purpose. `validate_bootstrap_env` is the gate that turns "APP_ENV
  # is unset" into a sentence instead of a container that boots into `local` mode and
  # accepts a dev token whose subject the caller picks (apps/api/core/settings.py). That
  # must fail while the old containers are still serving.
  # AND THE VALUES BEHIND THOSE KEYS (D-168). `check_deploy_env` IS the gate above —
  # it calls `validate_bootstrap_env` and constructs `Settings()`, so this step is still
  # exactly what DEPLOYMENT §4 step 6 describes — plus the questions nothing anywhere
  # asked: do the two DSNs name the same database through different roles, does `REDIS_URL`
  # name a host this container can reach, is a value still the placeholder `.env.example`
  # ships, does `.env` still carry a key a decision retired (`RETIRED_ENV_KEYS` — every
  # process would refuse to boot on it). Each of those produces a deploy that swaps cleanly
  # and fails AFTERWARDS, which is the one class this step exists to move earlier. Every
  # problem at once, no value printed, non-zero exit ends the deploy here.
  #
  # It replaced an inline `python -c` that ran the same two calls: two implementations of
  # one step, and two `compose run`s. The host-side `preflight` above keeps its `grep`s for
  # the same keys' PRESENCE — that is the cheap refusal saving a ten-minute serial build,
  # and it is the only question answerable there, since DEPLOYMENT §2 says Python is not
  # installed on the host. One question split by WHEN it can be answered, not two
  # implementations of one check.
  compose run --rm --no-deps --entrypoint python api -m scripts.check_deploy_env
}

# --- 6. migrations ------------------------------------------------------------------

# Is the database at a revision this image has never heard of?
#
# THE ROLLBACK CASE, and the only one this answers. `runbooks/deploy-failed.md` §4 and the
# summary banner both tell an operator to roll back with `--checkout <previous-sha> --all`
# (it was two commands, `git checkout` then `--all --no-pull`, until the workflow needed a
# reachable rollback and one caller-proof form). `--all` puts the python services in the
# plan, so `run_migrations`
# would run `alembic upgrade head` FROM THE OLDER IMAGE — and if the deploy being rolled
# back carried a migration, alembic resolves the stored `alembic_version` against its own
# script directory first and dies with `Can't locate revision identified by '<rev>'`
# (verified against the installed alembic; exit 255). The rollback aborted before swapping
# a single container, in exactly the incident it exists for.
#
# The right behaviour is the one the docs already promise for the other direction: **code
# rolls back, the schema does not.** Rule 8 makes that safe — the older release can serve
# on the newer schema, because a migration may not remove anything the previous release
# still uses. So the upgrade is not merely impossible here, it is unwanted, and the fix is
# to recognise it rather than to attempt it.
#
# THE SEED IS SKIPPED WITH IT. It is idempotent and rule 8 says the older seed can run
# against the newer schema — but the newer release has already seeded everything the older
# one knows about, so the upside is nil, and a rollback is the worst moment to discover an
# edge of rule 8. Nothing is skipped silently: both are named in the banner below and in
# `.deploy-state/history`.
#
# `scripts/deploy_revision_check` answers with an EXIT CODE, in the image, so that "the
# database is ahead" and "the check broke" cannot be confused. Only a clean `3` skips;
# anything else migrates, or dies trying, which is the safe direction.
rolling_back_onto_a_newer_database() {
  local revision=${DB_REVISION_BEFORE%% *}   # `alembic current` prints "<rev> (head)"
  # An empty version table is a first deploy and an unreadable one is a database problem;
  # neither is a rollback, and both belong to the migrate step that follows.
  [[ -n "$revision" && "$revision" != "unreadable" ]] || return 1

  # The checker answers 3 for ANY string alembic cannot resolve, so a line that is not
  # `alembic current` output (a stray stdout line whose first word would be taken as the
  # revision) would read as "the database is ahead" and skip a migration this release
  # needs. The whole line must be a 12-hex revision id — alembic's generated form, and the
  # form of every revision in this tree (tests/deploy_swap_gates_test.py holds that) —
  # followed only by alembic's parenthesised markers such as "(head)".
  [[ "$DB_REVISION_BEFORE" =~ ^[0-9a-f]{12}( \([a-z ]+\))*$ ]] || die "'alembic current' printed something that is
     not a revision id, so this deploy cannot tell a rollback from a forward deploy. Refusing
     rather than guessing. Run it by hand and read the output:
       docker compose -p $COMPOSE_PROJECT -f $COMPOSE_FILE run --rm --no-deps --entrypoint alembic api current"

  local verdict=0
  compose run --rm --no-deps --entrypoint python api \
    -m scripts.deploy_revision_check "$revision" || verdict=$?

  case "$verdict" in
    0) return 1 ;;   # this image knows the revision — an ordinary forward deploy
    3) ;;            # it does not: the database is ahead of this artefact
    *) die "could not decide whether the database is ahead of this image (checker exit
     $verdict, database at '$revision'). Refusing to guess: guessing 'ahead' would skip a
     migration this release needs and swap new code onto an old schema. Fix the checker or
     run the migration by hand — runbooks/deploy-failed.md §3." ;;
  esac

  printf '\n\033[1;33m===================== MIGRATIONS SKIPPED =====================\033[0m\n' >&2
  printf 'The database is at revision %s, which this commit does not contain.\n' "$revision" >&2
  printf 'That means this deploy is a ROLLBACK: the code is going backwards and the\n' >&2
  printf 'schema is staying where it is. "alembic upgrade head" from here cannot work\n' >&2
  printf "(alembic cannot resolve a revision it has no script for) and is not wanted —\n" >&2
  printf 'hard rule 8 is what makes the previous release able to serve on this schema.\n' >&2
  printf 'The seed is skipped with it. Containers WILL be swapped.\n' >&2
  printf 'If you meant to move the schema back, that is a considered manual downgrade:\n' >&2
  printf 'runbooks/deploy-failed.md §3.\n' >&2
  printf '\033[1;33m==============================================================\033[0m\n' >&2
  return 0
}

run_migrations() {
  in_plan api || in_plan workers || in_plan workers-bulk || in_plan voice-runtime || return 0
  step "migrations"

  # NOTHING TO APPLY, NOTHING RUN. When no revision and no seed changed since the commit
  # every component is recorded as running, the database is already at this release's
  # head and the seed already ran on it, so the three one-off containers (about 25s) are
  # skipped. Not on --all, and not without a usable record: both mean "trust nothing".
  # A rollback changes alembic/ by definition, so it never takes this path.
  local last
  last=$(last_deployed_sha)
  if [[ "$MODE" != all && -n "$last" ]] && git -C "$ROOT" diff --quiet "$last" HEAD -- alembic alembic.ini scripts/seed.py; then
    log "no migration or seed changes since ${last:0:12} — skipped"
    return 0
  fi

  # ================================ ORDERING ======================================
  # MIGRATE FIRST, THEN SWAP CONTAINERS. The alternative (swap, then migrate) was
  # rejected, and hard rule 8 is the reason it is not a coin flip:
  #
  #   Rule 8 forbids dropping a column in the same release that stops writing it
  #   (two-step deprecation). That rule is exactly the statement "the OLD code can
  #   always run against the NEW schema" — an expand-only migration adds things the old
  #   code ignores and removes nothing it still uses.
  #
  #   It says NOTHING about the reverse. New code against the OLD schema is not
  #   protected by anything: a release that starts reading a column added this release
  #   fails on every request until the migration lands.
  #
  #   So the window between migrate and swap is safe by construction, and the window
  #   between swap and migrate is not. Migrate first.
  #
  # ================================ ON FAILURE ====================================
  # NO AUTOMATIC DOWNGRADE, EVER. PostgreSQL has transactional DDL and alembic runs each
  # revision in its own transaction — because `alembic/env.py` passes
  # `transaction_per_migration=True`, which is what makes this sentence true; alembic's
  # default is one transaction for the whole run. So a failure leaves the database at the
  # last revision that fully applied — a valid intermediate state which, by the argument
  # above, the currently-running OLD containers can serve on. Automatically downgrading
  # from here would be the dangerous move, not the safe one: a downgrade can drop a
  # column the partially-deployed system has already written to, turning a failed deploy
  # into data loss. So this aborts, prints the revision it reached, and leaves it.
  # `runbooks/deploy-failed.md` §3 owns what comes next.
  #
  # This is also why the revision is recorded BEFORE and AFTER: the pair is the only
  # thing that makes a manual `alembic downgrade <before>` a considered action rather
  # than a guess taken under pressure.
  DB_REVISION_BEFORE=$(compose run --rm --no-deps --entrypoint alembic api current 2>/dev/null \
                       | tail -1 | tr -d '\r') || DB_REVISION_BEFORE=unreadable
  log "alembic revision before: ${DB_REVISION_BEFORE:-none}"

  if rolling_back_onto_a_newer_database; then
    MIGRATIONS_SKIPPED=1
    return 0
  fi

  # The service first asks the database whether the engine D-1124 retired still holds anything
  # (`scripts.check_engine_retired`) and migrates nothing while it does. compose.prod.yml says why
  # it is asked there.
  compose --profile migrate run --rm --no-deps migrate

  # THEN SEED. `scripts/seed.py` was invoked nowhere in production — only by `make
  # db-reset`, which is the dev reset — so `reserved_slugs` was empty on every deployed
  # database. That table is the sole enforcement of slug reservation (`admin/service.py`
  # probes it and refuses only if a row exists), so against an empty table `admin`, `api`,
  # `app`, `www`, `hooks`, `login`, `billing`, `support`, `security` and `whyb` were
  # all claimable. Contained today because self-serve signup defaults OFF, and a public
  # impersonation surface the minute it is switched on.
  #
  # Idempotent and non-destructive by construction (seed.py says so and inserts with
  # ON CONFLICT), so it runs on every deploy rather than only the first.
  compose --profile migrate run --rm --no-deps --entrypoint python migrate -m scripts.seed

  DB_REVISION_AFTER=$(compose run --rm --no-deps --entrypoint alembic api current 2>/dev/null \
                      | tail -1 | tr -d '\r') || DB_REVISION_AFTER=unreadable
  log "alembic revision after: ${DB_REVISION_AFTER:-none}"
}

# --- 7. swap + health ----------------------------------------------------------------

health_url() {
  case "$1" in
    api)           printf 'http://127.0.0.1:8000/healthz' ;;
    voice-runtime) printf 'http://127.0.0.1:8100/healthz' ;;
    web)           printf 'http://127.0.0.1:3000/' ;;
    *)             return 1 ;;
  esac
}

wait_healthy() {
  local component=$1 url attempt
  if ! url=$(health_url "$component"); then
    wait_settled "$component"
    return 0
  fi
  log "waiting for $component at $url (${HEALTH_ATTEMPTS}x${HEALTH_INTERVAL_S}s)"
  for (( attempt = 1; attempt <= HEALTH_ATTEMPTS; attempt++ )); do
    if curl -fsS --max-time 5 "$url" >/dev/null 2>&1; then
      log "$component healthy after $(( attempt * HEALTH_INTERVAL_S ))s"
      return 0
    fi
    sleep "$HEALTH_INTERVAL_S"
  done
  die "$component never became healthy at $url within
     $(( HEALTH_ATTEMPTS * HEALTH_INTERVAL_S ))s. It is running the NEW image and failing.
     Logs:  docker compose -p $COMPOSE_PROJECT -f $COMPOSE_FILE logs --tail=200 $component
     Then:  runbooks/deploy-failed.md §4"
}

# The gate for a service that answers no HTTP. `workers` has no healthcheck on purpose
# (compose.prod.yml says why), and returning 0 here used to let a worker that died on
# import pass its swap: the deploy printed DEPLOYED and recorded the commit while the queue
# filled behind a restart loop. Queue staleness on `/healthz/ready` catches that later;
# this catches it before the deploy calls itself finished.
# Takes one or more components and watches them over the same window.
wait_settled() {
  local elapsed=0 id state component i
  local -a ids=() owners=() found
  for component in "$@"; do
    mapfile -t found < <(compose ps -q "$component")
    (( ${#found[@]} )) || die "$component has no container after 'up -d'. Nothing is running
     for it now.
     Logs:  docker compose -p $COMPOSE_PROJECT -f $COMPOSE_FILE logs --tail=200 $component
     Then:  runbooks/deploy-failed.md §4"
    for id in "${found[@]}"; do ids+=("$id"); owners+=("$component"); done
  done
  log "watching $* for ${SETTLE_S}s (no HTTP listener; it must stay up, unrestarted)"
  while :; do
    for i in "${!ids[@]}"; do
      id=${ids[$i]}; component=${owners[$i]}
      state=$(docker inspect -f '{{.State.Status}} {{.RestartCount}}' "$id")
      [[ "$state" == "running 0" ]] || die "$component is not staying up (container
     ${id:0:12}: status/restarts '$state'). It is running the NEW image and failing.
     Logs:  docker compose -p $COMPOSE_PROJECT -f $COMPOSE_FILE logs --tail=200 $component
     Then:  runbooks/deploy-failed.md §4"
    done
    (( elapsed >= SETTLE_S )) && break
    sleep "$HEALTH_INTERVAL_S"
    elapsed=$(( elapsed + HEALTH_INTERVAL_S ))
  done
  log "$* stayed up for ${SETTLE_S}s"
}

swap_service() {
  local service=$1
  step "swap $service"
  # `--no-deps` IS THE HARD-RULE-3 LINE. Without it, compose walks `depends_on` and
  # would restart redis — and through it, everything else — for a single-service deploy.
  # With it, deploying `api` provably cannot restart the container answering live calls.
  #
  # This is a RECREATE, not a blue/green rollout: compose stops the old container and
  # starts the new one, so there is a gap of a few seconds. That is stated rather than
  # hidden — see DEPLOYMENT §4b for the size of the gap, what absorbs it for each
  # service, and why a third-party rollout plugin on the production host was not adopted
  # without a decision-log entry.
  compose up -d --no-deps "$service"
  wait_healthy "$service"
}

# Which port each of `compose.voice.yml`'s two services answers on.
voice_port() { if [[ "$1" == voice-a ]]; then echo 8200; else echo 8201; fi; }

# A loop that is finishing its calls answers 503, so this is "would it take a call".
voice_takes_calls() {
  curl -fsS --max-time 5 "http://127.0.0.1:$(voice_port "$1")/healthz" >/dev/null 2>&1
}

start_voice() {
  local service=$1 attempt
  step "start $service"
  # If this one is still finishing calls from the deploy before, compose waits for it.
  voice_compose up -d --no-build --no-deps "$service"
  for (( attempt = 1; attempt <= HEALTH_ATTEMPTS; attempt++ )); do
    if voice_takes_calls "$service"; then log "$service takes calls"; return 0; fi
    sleep "$HEALTH_INTERVAL_S"
  done
  die "$service never became healthy on port $(voice_port "$service"). A loop that was running
     before this deploy still is, and still answers calls.
     Logs:  docker compose -f $VOICE_COMPOSE_FILE logs --tail=200 $service
     Then:  runbooks/voice-worker.md"
}

# NOT `swap_service`. That recreates a container in place, and a call is a socket held by the
# container: the calls on it would end, and new ones would be refused while it was away. The new
# loop starts beside the old one and nginx sends calls to whichever takes them
# (infra/nginx/voice.conf.template). SIGTERM makes the old one refuse new calls, finish the ones
# it has and leave; Docker does not restart a container it was asked to signal. The deploy does
# not wait for it, because a call may last longer than anyone should hold the host lock.
deploy_voice() {
  local old new
  if voice_takes_calls voice-a && voice_takes_calls voice-b; then
    log "both loops are running (more calls than one process carries): one at a time, each
     waiting for its calls to end"
    start_voice voice-a
    start_voice voice-b
    return 0
  fi
  if voice_takes_calls voice-a; then old=voice-a; new=voice-b; else old=voice-b; new=voice-a; fi
  start_voice "$new"
  if [[ -n "$(voice_compose ps -q --status running "$old")" ]]; then
    voice_compose kill -s SIGTERM "$old"
    log "$old takes no new calls and leaves when its own have ended"
  fi
}

deploy_web() {
  step "deploy web (pm2)"
  # Next.js runs on the host under pm2, not in Compose (DEPLOYMENT §1). `next build`
  # peaks over 2GB, which is why §2 requires 2GB of swap and why §7a wants this build
  # moved into CI once self-serve opens.
  #
  # `pnpm` and `pm2` are NOT checked here any more — `preflight_plan` owns that, before
  # anything has been built, migrated or swapped. Two copies of one refusal is a defect
  # even while both work: the survivor is always the one that fires late.

  # `--frozen-lockfile` is the supply-chain line, not a speed flag: it makes the install
  # reproduce the reviewed lockfile exactly and FAIL if the manifest and the lock
  # disagree, which is what a tampered or drifted dependency looks like (hard rule 9).
  #
  # Both run at the lowest CPU and I/O priority, so on a one-vCPU host the api answering
  # live traffic is scheduled first and the build takes whatever is left.
  local -a yield_to_live=(nice -n 19)
  if command -v ionice >/dev/null 2>&1; then yield_to_live+=(ionice -c 3); fi
  "${yield_to_live[@]}" pnpm install --frozen-lockfile
  # BUILT BESIDE THE LIVE ONE, NEVER INTO IT. `next build` used to write into
  # apps/web/.next while pm2 served from it, so for the four minutes of a build a page could
  # ask for a file that had just been replaced and render blank (15-16 Nov 2026). The new
  # build goes to .next-build (`WHYB_DIST_DIR`, read by next.config) and is swapped in
  # by two renames once complete; the live tier never sees a half-written directory.
  local web="$ROOT/apps/web"
  rm -rf "$web/.next-build" "$web/.next-prev"
  if [[ -n "$WEB_BUILD" ]] && web_build_matches "$WEB_BUILD"; then
    log "  unpacking the web build made in CI for $(git -C "$ROOT" rev-parse --short HEAD)"
    mkdir -p "$web/.next-build"
    tar -xzf "$WEB_BUILD" -C "$web/.next-build"
  else
    # The webpack cache rides along, so this build is incremental on the last one.
    mkdir -p "$web/.next-build"
    if [[ -d "$web/.next/cache" ]]; then mv "$web/.next/cache" "$web/.next-build/cache"; fi
    # STATED, never inferred. `apps/web/next.config.ts` refuses to build when this is set
    # and the browser tier's three build-time values are empty — which is the only moment
    # anyone can catch it, because `next build` inlines `NEXT_PUBLIC_*` and an absent key
    # compiles to "" rather than throwing. It is a flag rather than an unconditional check
    # because CI builds this package as a COMPILE check with no environment at all, and
    # that is a legitimate build; see the config's comment for the full argument.
    # `WHYB_SKIP_BUILD_CHECKS`: lint and type checks are CI's (`frontend` job), and here
    # they were 95 of a 270-second build on a live host.
    WHYB_DEPLOY_BUILD=1 WHYB_SKIP_BUILD_CHECKS=1 WHYB_DIST_DIR=.next-build \
      NODE_OPTIONS="${NODE_OPTIONS:+$NODE_OPTIONS }--max-old-space-size=${WEB_BUILD_HEAP_MB}" \
      "${yield_to_live[@]}" pnpm -C apps/web build
  fi
  # The last build's static files stay beside the new ones, so a page opened before the
  # swap still loads its own chunks; ones older than two days are dropped below.
  if [[ -d "$web/.next/static" ]]; then
    mkdir -p "$web/.next-build/static"
    cp -an "$web/.next/static/." "$web/.next-build/static/"
  fi
  if [[ -d "$web/.next" ]]; then mv "$web/.next" "$web/.next-prev"; fi
  mv "$web/.next-build" "$web/.next"
  if ! find "$web/.next/static" -type f -mtime +2 -delete; then
    warn "  could not drop static files older than two days from $web/.next/static (above)"
  fi

  # START IF ABSENT, RELOAD IF PRESENT.
  #
  # This was `pm2 reload` alone, which exits non-zero on an unregistered app — and nothing
  # in this repository has ever run `pm2 start`. There was no ecosystem file at all, and
  # DEPLOYMENT §2 lists only `pm2 startup`, which makes pm2 resurrect a SAVED list rather
  # than create one. So the first deploy on a fresh host aborted here, at the web step,
  # with migrations already applied and all three containers already swapped — and
  # `runbooks/deploy-failed.md` then told the operator to start it "from the ecosystem
  # definition", which did not exist.
  #
  # `pm2 save` after a start so `pm2 startup`'s resurrect actually has a list to restore;
  # without it a host reboot brings the containers back and leaves the web tier down.
  if pm2 describe whyb-web >/dev/null 2>&1; then
    # `--update-env` so a changed .env is actually picked up; without it pm2 re-executes
    # with the environment it was first started with, and an operator who rotated a key
    # watches the old one keep working.
    pm2 reload whyb-web --update-env
  else
    log "  whyb-web is not registered with pm2 — starting it for the first time"
    pm2 start "$ROOT/apps/web/ecosystem.config.cjs" --update-env
    pm2 save
  fi
  wait_healthy web
  rm -rf "$web/.next-prev"
}

# The CI build carries the commit it was made from (`.whyb-commit`, written by the
# deploy workflow's build job). Only a build of exactly this checkout is used.
web_build_matches() {
  local file=$1 built here
  [[ -f "$file" ]] || { warn "  --web-build $file does not exist; building the web here"; return 1; }
  built=$(tar -xzOf "$file" ./.whyb-commit 2>/dev/null) || built=""
  here=$(git -C "$ROOT" rev-parse HEAD)
  if [[ "$built" != "$here" ]]; then
    warn "  the CI web build is for ${built:-an unknown commit}, not $here; building the web here"
    return 1
  fi
}

# --- 8. nginx -------------------------------------------------------------------------

# The origin-pull switch the installed site was rendered with, `off` where there is none. A
# deploy that was not told it keeps it: the hand commands and the auto-deploy timer name no
# CF_ORIGIN_PULL, and rendering `off` over `on` takes the client-certificate check off the edge.
installed_origin_pull() {
  local mode=""
  if [[ -r "$NGINX_CONF_DIR/whyb-site.conf" ]]; then
    mode=$(sed -n 's/^[[:space:]]*include .*whyb-origin-pull-\([a-z]*\)\.conf;.*/\1/p' \
      "$NGINX_CONF_DIR/whyb-site.conf" | head -n 1)
  fi
  printf '%s' "${mode:-off}"
}

# The web is built for one API address, kept on this host. A ROOT_DOMAIN for any other domain puts
# that domain's certificate in front of this one, and Cloudflare answers 526 on every page while
# `nginx -t` and every local health check pass. A stale GitHub `production` environment variable
# did exactly that on 19 Dec 2026: an environment's variables beat the repository's.
assert_site_domain() {
  local file="$ROOT/apps/web/.env.local" built
  [[ -r "$file" ]] || return 0
  built=$(sed -n 's/^NEXT_PUBLIC_API_BASE_URL=["'"'"']\{0,1\}https:\/\/api\.\([^/"'"'"':]*\).*/\1/p' "$file" | tail -n 1)
  [[ -z "$built" || "$built" == "$ROOT_DOMAIN" ]] || die \
    "ROOT_DOMAIN is $ROOT_DOMAIN, but this site is built for $built (apps/web/.env.local).
     Installing that nginx config would take every page down. Correct ROOT_DOMAIN, TLS_LIVE_DIR,
     ORIGIN_CERT_PATH and ORIGIN_KEY_PATH where this deploy got them: in GitHub, check the
     \`production\` environment's variables as well as the repository's, because they win."
}

render_nginx() {
  step "render nginx config"

  : "${ROOT_DOMAIN:?ROOT_DOMAIN must be set (e.g. whybvoice.com) to render nginx config}"
  : "${TLS_LIVE_DIR:?TLS_LIVE_DIR must be set (e.g. /etc/ssl/whyb/live)}"
  : "${ACME_WEBROOT:=/var/www/certbot}"
  : "${ORIGIN_CERT_PATH:?ORIGIN_CERT_PATH must be set — the Cloudflare Origin CA cert for the default_server (DEPLOYMENT §5)}"
  : "${ORIGIN_KEY_PATH:?ORIGIN_KEY_PATH must be set — the Cloudflare Origin CA key}"
  # Cloudflare Authenticated Origin Pulls (D-734): off | optional | on. Unset keeps what is
  # installed, and OFF on a server nobody has set it on. Requiring the client certificate before zone-level AOP is switched on
  # in Cloudflare refuses every request, so the switch is the operator's, in that order
  # (infra/nginx/snippets/whyb-origin-pull-on.conf).
  : "${CF_ORIGIN_PULL:=$(installed_origin_pull)}"
  case "$CF_ORIGIN_PULL" in
    off|optional|on) ;;
    *) die "CF_ORIGIN_PULL must be off, optional or on (got: $CF_ORIGIN_PULL)" ;;
  esac
  if [[ "$CF_ORIGIN_PULL" != off && ! -r /etc/nginx/certs/whyb-origin-pull-ca.pem ]]; then
    die "CF_ORIGIN_PULL=$CF_ORIGIN_PULL needs the zone's origin-pull CA at /etc/nginx/certs/whyb-origin-pull-ca.pem"
  fi
  # nginx loads an expired certificate without complaint (`nginx -t` passes) and Cloudflare
  # then answers 526 on every host: the 23 Nov 2026 outage (D-1037). Refuse to render over one.
  local leaf="$TLS_LIVE_DIR/fullchain.pem"
  # nginx reads it as root; this account may not be able to, and then the check is skipped.
  if [[ ! -r "$leaf" ]]; then
    warn "cannot read $leaf as $(id -un); its expiry is not checked"
  elif command -v openssl >/dev/null && ! openssl x509 -checkend 86400 -noout -in "$leaf" >/dev/null; then
    die "the certificate at $leaf has expired or expires within a day; point TLS_LIVE_DIR at a current one (DEPLOYMENT §5)"
  fi
  export ROOT_DOMAIN TLS_LIVE_DIR ACME_WEBROOT ORIGIN_CERT_PATH ORIGIN_KEY_PATH CF_ORIGIN_PULL

  # Rendered under the state directory, not /tmp. With NGINX_AUTO_RELOAD unset the step
  # fails by printing `sudo install <rendered file> …` for a human, and when the deploy runs
  # from `whyb-autodeploy.service` (PrivateTmp=yes) a /tmp path is in a namespace that
  # is gone when the unit stops: the printed commands would name files nobody can reach.
  # Only the newest render is kept, since a re-run renders and prints afresh.
  local staging
  mkdir -p "$STATE_DIR"
  find "$STATE_DIR" -maxdepth 1 -type d -name 'nginx-render.*' -exec rm -rf {} +
  staging=$(mktemp -d "$STATE_DIR/nginx-render.XXXXXX")
  # EXPLICIT VARIABLE LIST. `envsubst` with no argument substitutes EVERY `$name` it
  # finds — and an nginx config is nothing but `$name`: `$host`, `$remote_addr`,
  # `$binary_remote_addr` would all be replaced with empty strings, producing a file that
  # passes `nginx -t` and rate-limits every request into the same bucket. Naming the five
  # (and the origin-pull switch) is what makes this safe.
  # shellcheck disable=SC2016  # envsubst wants the LITERAL `${NAME}` list, unexpanded
  local subst='${ROOT_DOMAIN} ${TLS_LIVE_DIR} ${ACME_WEBROOT} ${ORIGIN_CERT_PATH} ${ORIGIN_KEY_PATH} ${CF_ORIGIN_PULL}'

  # FIRST, and the `00-` prefix is load-bearing: `nginx.conf` includes `conf.d/*.conf` in
  # ALPHABETICAL order and `log_format` must be defined before the `access_log` that names
  # it. Named `log-format.conf` this sorted after `whyb-site.conf` and every vhost
  # failed to load with `unknown log format "whyb_redacted"` — measured with `nginx -t`
  # over the rendered prefix, not reasoned about.
  envsubst "$subst" < "$ROOT/infra/nginx/00-log-format.conf.template" > "$staging/00-whyb-log-format.conf"
  if voice_only; then
    envsubst "$subst" < "$ROOT/infra/nginx/voice-server.conf.template" > "$staging/whyb-voice-server.conf"
  else
    envsubst "$subst" < "$ROOT/infra/nginx/whyb.conf.template"     > "$staging/whyb-site.conf"
  fi
  envsubst "$subst" < "$ROOT/infra/nginx/000-default.conf.template"  > "$staging/000-default.conf"
  envsubst "$subst" < "$ROOT/infra/nginx/rate-zones.conf.template"   > "$staging/whyb-rate-zones.conf"
  # http-scope, and it must be a conf.d file rather than a snippet: `geo` and `map` are
  # only valid there, which is the whole reason the origin decision could not stay in
  # `snippets/whyb-origin.conf` (see that file, and origin-trust.conf.template).
  envsubst "$subst" < "$ROOT/infra/nginx/origin-trust.conf.template"  > "$staging/whyb-origin-trust.conf"
  # Only where the call loop runs: its name needs a DNS record and a place on the certificate
  # that no other server has.
  if voice_worker_here; then
    if [[ -r "$leaf" ]] && command -v openssl >/dev/null \
       && ! openssl x509 -checkhost "voice.$ROOT_DOMAIN" -noout -in "$leaf" | grep 'does match' >/dev/null; then
      die "the certificate at $leaf does not cover voice.$ROOT_DOMAIN, so every call to our own
     loop would be refused at the edge. Add the name to it (runbooks/voice-worker.md)."
    fi
    envsubst "$subst" < "$ROOT/infra/nginx/voice.conf.template" > "$staging/whyb-voice.conf"
  fi

  # An unsubstituted placeholder means a variable was added to a template and not to the
  # list above. nginx would accept the literal `${FOO}` in many positions and fail in
  # exactly one, at reload, on the live host.
  if grep -RlE '\$\{[A-Z_]+\}' "$staging" >/dev/null; then
    grep -RnE '\$\{[A-Z_]+\}' "$staging" >&2
    die "unsubstituted placeholders remain (above) — add the variable to the envsubst list"
  fi

  NGINX_STAGING="$staging"
  log "rendered to $NGINX_STAGING"
}

install_nginx() {
  step "install nginx config"
  if [[ "$NGINX_AUTO_RELOAD" != "1" ]]; then
    # THE MANUAL PATH VERIFIES ITSELF, AND IT DID NOT — WHICH BOOKED A DEPLOY THAT NEVER
    # HAPPENED. This branch printed three commands for a human to run and returned 0, so
    # `record_deploy` filed `nginx` as deployed at HEAD while the files on disk were still
    # whatever the last successful install left. On the first host to use it that gap ran
    # two commits deep: `.deploy-state` claimed the apex vhost was live and
    # `/etc/nginx/conf.d/whyb-site.conf` had never heard of it. A deploy record that
    # can be wrong is worse than no record, because the next operator reads it instead of
    # the disk.
    #
    # So the render still refuses to install anything — that is the whole point of the
    # unattended-off mode, and the privileged half deliberately lives in a root-owned
    # script — but it now COMPARES what it rendered against what is installed, and fails
    # the step if they differ. Two consequences, both wanted: the first run of a changed
    # config fails with the commands to run, and the second run passes and records a
    # deploy that is true.
    #
    # THE PRINTED COMMANDS NAME EACH FILE, NEVER A GLOB. `render_nginx` stages into
    # `mktemp -d`, which is mode 0700 owned by THIS account — so a `sudo install
    # $NGINX_STAGING/*.conf` typed by a different operator account expands the glob as
    # THAT user, matches nothing, and `install` fails while the `echo` after it still
    # prints. That is how the two-commit gap above went unnoticed for three attempts.
    local staged installed missing=()
    log "NGINX_AUTO_RELOAD is not 1 — config rendered but NOT installed by this script."

    for staged in "$NGINX_STAGING"/*.conf; do
      installed="$NGINX_CONF_DIR/$(basename "$staged")"
      cmp -s "$staged" "$installed" || missing+=("install -m 0644 $staged $NGINX_CONF_DIR/")
    done
    for staged in "$ROOT"/infra/nginx/snippets/*.conf; do
      installed="$NGINX_SNIPPET_DIR/$(basename "$staged")"
      cmp -s "$staged" "$installed" || missing+=("install -m 0644 $staged $NGINX_SNIPPET_DIR/")
    done

    if (( ${#missing[@]} == 0 )); then
      log "every rendered file is already installed byte-for-byte — nothing to do"
      return 0
    fi

    local line command_list=""
    for line in "${missing[@]}"; do command_list+="       sudo $line"$'\n'; done
    die "${#missing[@]} rendered file(s) differ from what is installed. Review them, then:

$command_list       sudo nginx -t && sudo systemctl reload nginx

     Re-run this deploy afterwards. It fails rather than returning 0 because returning 0
     records a deploy of config that is still sitting in $NGINX_STAGING."
  fi

  # ===================== WHY THIS STEP DOES ALMOST NOTHING NOW =======================
  #
  # It used to run six privileged commands of its own construction: `sudo cp -p` per file
  # for the backup, two `sudo install` globs, `sudo nginx -t`, `sudo rm -f` per introduced
  # file on the restore path, and `sudo systemctl reload`. Every one of those needs a
  # sudoers grant, and a grant for `sudo install <anything> /etc/nginx/...` is a grant with
  # a wildcard in an argument position — which sudo matches as one concatenated string, so
  # the wildcard spans `/` and words and the grant is not scoped to /etc/nginx at all. That
  # is precisely the escalation `docs/evidence/raghava-deploy-teardown.md` §8.3 found on the
  # reference host, and copying its shape while criticising it would have been the worst
  # available outcome.
  #
  # So the privileged half moved WHOLE into a root-owned, argument-free script
  # (`infra/privileged/sbin/whyb-nginx-apply`), including the backup-and-restore dance
  # that used to live here — the reasoning for that dance is now in that file's header,
  # where the code it explains actually is. What is left for this account is: put the files
  # somewhere agreed, then name the action.
  #
  # THE HANDOVER IS A DIRECTORY, NOT AN ARGUMENT LIST, and that is the whole trick. The
  # deploy cannot tell root WHICH files to install, so root does not have to trust a path
  # it was handed; it reads one fixed location and validates every name in it.

  local staged_conf="$NGINX_STAGING_ROOT/conf.d" staged_snippets="$NGINX_STAGING_ROOT/snippets"

  # Emptied first. The staging directories persist between deploys, and a file that a
  # previous deploy rendered and this one does not would otherwise be installed forever —
  # a config nothing in the repository produces any more, silently surviving the change
  # that removed it. `find -delete` on regular files at depth 1 only: never `rm -rf` on the
  # directory itself, which would take the ownership and mode that root checks.
  find "$staged_conf" "$staged_snippets" -maxdepth 1 -type f -delete

  cp "$NGINX_STAGING"/*.conf "$staged_conf/"
  cp "$ROOT"/infra/nginx/snippets/*.conf "$staged_snippets/"
  log "staged $(find "$staged_conf" "$staged_snippets" -maxdepth 1 -type f | wc -l) file(s) in $NGINX_STAGING_ROOT"

  # No arguments, by policy and by the script's own first refusal. A failure here reaches
  # the ERR trap with the script's own message already printed — it restores the previous
  # config before it exits, so a red banner at this step means the edge is unchanged.
  sudo -n "$NGINX_APPLY"
}

# --- 9. finish ------------------------------------------------------------------------

record_deploy() {
  step "record deploy"
  mkdir -p "$STATE_DIR"
  # `deployed-sha` means "EVERY component runs this commit", because it is the baseline the
  # next `--changed` run diffs from. A named-component deploy may only advance it when it
  # covered everything that changed since the pointer; otherwise `vps-deploy.sh
  # voice-runtime` on a commit that also changed apps/api would move the pointer past the
  # api change, and every later deploy would believe api was live at a commit it never ran.
  local component pending=()
  if [[ "$MODE" == explicit ]]; then
    while IFS= read -r component; do
      in_plan "$component" || pending+=("$component")
    done < <(components_since_last_deploy)
  fi
  if (( ${#pending[@]} == 0 )); then
    printf '%s\n' "$HEAD_SHA" > "$STATE_DIR/deployed-sha"
  else
    warn "deployed-sha NOT advanced: ${pending[*]} changed since the last full deploy and
     did not ship in this one. The next '--changed' deploy will include them."
  fi
  # Kept as history, not just a pointer: "what was live at 02:00 last Tuesday" is the
  # first question of every incident and the last thing anyone can reconstruct. The image
  # ref is on the line because it is the thing you can actually `docker run`, and the
  # migration verdict is on it because "did that deploy move the schema?" is the second
  # question and it now has three answers, not two.
  local migrations=none
  if (( MIGRATIONS_SKIPPED )); then
    migrations=skipped-rollback
  elif [[ -n "${DB_REVISION_AFTER:-}" ]]; then
    migrations=applied
  fi
  printf '%s %s image=%s migrations=%s %s\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$HEAD_SHA" "${IMAGE_REF:-unknown}" "$migrations" "${PLAN[*]}" \
    >> "$STATE_DIR/history"
}

post_deploy_prune() {
  step "prune"
  # Tier 0 of the shared ladder, plus the per-commit tag cap. Both live in
  # `scripts/deploy/docker-reclaim.sh` because the daily hygiene job runs exactly these two
  # and a second copy of either is a second thing to keep in step — including the
  # `--keep-storage` / `--reserved-space` question, which that file answers by asking the
  # binary rather than by pinning a flag that is wrong on some engine either way.
  #
  # Tiers 1-3 are deliberately NOT reached here. The deploy has already succeeded; there is
  # nothing to make room for, and tier 2 would throw away the rollback artefact this deploy
  # just created.
  reclaim_routine "$COMPOSE_PROJECT"
  reclaim_app_image_tags "$IMAGE_REPO" "$IMAGE_KEEP"
  if voice_worker_here; then reclaim_app_image_tags "$VOICE_IMAGE_REPO" "$IMAGE_KEEP"; fi
}

summary() {
  printf '\n\033[1;32m========================== DEPLOYED ==========================\033[0m\n'
  printf 'commit     : %s\n' "$HEAD_SHA"
  printf 'image      : %s\n' "${IMAGE_REF:-unknown}"
  printf 'components : %s\n' "${PLAN[*]}"
  if (( MIGRATIONS_SKIPPED )); then
    printf 'db revision: %s (UNCHANGED — rollback detected, see the banner above)\n' \
      "${DB_REVISION_BEFORE:-unknown}"
  else
    printf 'db revision: %s -> %s\n' "${DB_REVISION_BEFORE:-unchanged}" "${DB_REVISION_AFTER:-unchanged}"
  fi
  printf 'rollback   : %s/scripts/vps-deploy.sh --checkout <previous-sha> --all\n' "$ROOT"
  printf '             (code only — the database does NOT roll back with it, and the\n'
  printf '              deploy will SAY SO and skip the migration rather than failing on\n'
  printf '              a revision the older image has no script for. It reuses that\n'
  printf '              commit'"'"'s image if it is still on the host, so it is a swap and\n'
  printf '              not a rebuild. See runbooks/deploy-failed.md §4.)\n'
  printf '\033[1;32m==============================================================\033[0m\n'
}

# --- 3b. pre-build disk reclaim ---------------------------------------------------------

reclaim_disk() {
  step "reclaim disk"
  # The ladder is in `scripts/deploy/docker-reclaim.sh`, which argues both floors and what
  # each rung costs. Here is only the placement and the refusal.
  #
  # WHY HERE. After `sweep_tombstones`, because a Dead container holds an image and
  # reclaiming before the sweep would leave that image unreclaimable. Before `build_images`,
  # because that is the step disk kills — and because the reference host's own comment
  # (quoted in the library) records the deadlock of only reclaiming AFTER a successful
  # build: on a near-full host the build dies, the post-build prune never runs, and every
  # later deploy is wedged.
  #
  # UNCONDITIONAL, even when no image will be built. `next build` needs the same disk and
  # peaks over 2GB (DEPLOYMENT §2), and tier 0 is free.
  reclaim_for_build "$COMPOSE_PROJECT" "$IMAGE_REPO" "$ROOT" || die \
    "not enough free disk to build, after pruning, purging the build cache, dropping every
     per-commit image but the newest, and removing every unreferenced image. Docker has
     nothing left to give back on this host, so this is not a Docker problem any more.
     Find it — 'du -xhd1 / | sort -rh' — and re-run. Nothing has been built, migrated or
     swapped: the deploy stops here precisely so it is not discovered halfway through a
     layer extraction."
}

# --- main -----------------------------------------------------------------------------

# ONE LOCK ON THIS HOST, taken before anything is read, and held until this process exits
# however it exits (`scripts/deploy/host-lock.sh` argues flock over a pid file). The other
# holder is the daily hygiene timer, which prunes images and the build cache host-globally
# — a prune racing a `docker build` can remove the layer the build is about to reference,
# and the build then fails with a message about a missing parent layer that names neither
# the prune nor the timer. `docs/evidence/raghava-deploy-teardown.md` §8.6 is the reference
# host's version of this defect, discovered in production.
#
# The concurrency group in `.github/workflows/deploy.yml` already serialises DEPLOYS; this
# also covers a hand-run deploy during a CD run, and it is the only thing that covers the
# timer.
if ! take_host_lock vps-deploy; then
  die "another deploy or the daily hygiene job has held $WHYB_HOST_LOCK for
     ${WHYB_LOCK_WAIT_S}s. 'fuser -v $WHYB_HOST_LOCK' names the process. If it is a
     dead deploy the lock is already gone — flock releases on exit, so a stale lock file is
     never the problem."
fi

preflight
sync_checkout
resolve_plan
preflight_plan

if (( DRY_RUN )); then
  log "--dry-run: would deploy [${PLAN[*]}] at $HEAD_SHA and stop here"
  exit 0
fi

sweep_tombstones
reclaim_disk
build_images
if in_plan voice-worker; then build_voice_image; fi
if [[ -n "$(python_services_in_plan)" ]]; then
  verify_bootstrap_env
  run_migrations
fi

# Order within the swap: workers-bulk, workers, then api, then voice-runtime.
#
# Workers first because they are the only component with no reader waiting on them — a
# job that lands during their gap is queued in Redis, not lost. Both workers before api,
# so the bulk queue has a reader before a new api starts routing jobs onto it (D-929).
# workers-bulk BEFORE workers: the new main worker's outbox dispatcher runs at startup and
# publishes the bulk jobs this release added, and an old bulk worker reading `arq:bulk`
# fails such a job at once as "function not found" with no retry (arq 0.28
# `Worker.run_job`). The dispatcher also holds a bulk job until every live bulk worker
# advertises it (`core/queue.bulk_jobs_served`), so this order is the fast path, not the
# only guard.
# voice-runtime LAST
# because its gap is the only one that costs a call: a delivery arriving in that window
# gets no ack, and whether it is ever redelivered is the sender's policy, not ours. Making that window the shortest-lived and the last thing to happen is
# the cheapest mitigation available without a blue/green mechanism.
# REDIS FIRST, AND NOT WITH `--no-deps`.
#
# Every swap below passes `--no-deps`, which is correct for a SWAP — it is the flag that
# stops an api deploy from restarting redis and, through it, the service answering live
# calls. But it was also the ONLY way this stack was ever brought up, and `--no-deps` is
# precisely the flag that tells compose not to walk `depends_on`. So the redis container
# named by all three services' `depends_on: {condition: service_healthy}` was never
# created by anything: the first `--all` run started workers against no queue, then swapped
# api, whose `/healthz` PINGs redis and answers 503 — and the deploy died at `swap api`,
# AFTER migrations had already run.
#
# Bringing it up explicitly, once, before the loop is the whole fix. It is idempotent
# (`up -d` on a healthy container is a no-op) and it deliberately does NOT use `--no-deps`,
# because redis is the thing at the bottom of the graph rather than a thing with a graph.
if in_plan api || in_plan workers || in_plan workers-bulk || in_plan voice-runtime; then
  step "redis"
  compose up -d redis
fi

# The two workers are swapped in the order above, then watched TOGETHER: the 30s each must
# stay up is the same wait, and taking it one after the other cost 30s on every deploy that
# carried both. A worker that dies still stops the deploy before api is touched.
settle=()
for component in workers-bulk workers; do
  if in_plan "$component"; then
    step "swap $component"
    compose up -d --no-deps "$component"
    settle+=("$component")
  fi
done
if (( ${#settle[@]} )); then wait_settled "${settle[@]}"; fi
for component in api voice-runtime; do
  if in_plan "$component"; then swap_service "$component"; fi
done

# After the api and the receiver it talks to. Each side ignores what it does not know in what it
# is sent (`whyb_shared.voice_session`), so the order is a preference and not a need.
if in_plan voice-worker; then deploy_voice; fi

if in_plan web; then deploy_web; fi

if in_plan nginx; then
  render_nginx
  install_nginx
fi

# Recorded BEFORE the prune: the prune is housekeeping, and a failure in it must not leave a
# release that is fully live recorded as undeployed, so that the next `--changed` run
# rebuilds and re-swaps everything this one already shipped.
record_deploy
post_deploy_prune
summary
