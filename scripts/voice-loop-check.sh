#!/usr/bin/env bash
# What our own call loop still needs on this server. One line each, and nothing is changed.
#
#   sudo -u calevate scripts/voice-loop-check.sh
#
# Run it before the first start (runbooks/voice-worker.md) and when `voice_loop_down` pages. The
# last line is the next thing to do, and it exits 0 only when the loop takes calls at its public
# address. Values are read and never printed.
#
# The domain comes from `WORKER_API_BASE_URL` in `.env.voice`, or from ROOT_DOMAIN where that
# file is not there yet.

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VHOST="${NGINX_CONF_DIR:-/etc/nginx/conf.d}/calevate-voice.conf"
RUNBOOK="runbooks/voice-worker.md"
DEPLOY="sudo -u calevate scripts/vps-deploy.sh --no-pull"
# What building its image takes (673 MB kept, and the layers of the build).
BUILD_MIB=3000
# Two loops at ten calls, as during a deploy.
ROOM_MIB=300

case "${1:-}" in
  "") ;;
  -h|--help) sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) echo "unknown option: $1 (try --help)" >&2; exit 2 ;;
esac

cd "$ROOT" || exit 2

NEXT=""
ok()   { printf 'ok       %s\n' "$*"; }
note() { printf 'note     %s\n' "$*"; }
# missing <what is wrong> <what to do>
missing() {
  printf 'MISSING  %s\n' "$1"
  [[ -n "$NEXT" ]] || NEXT="$2"
}

# asked <address> <seconds>: what it answers us. The loop gives its counts to our secret only, which
# goes by standard input, so it is not on a command line other accounts can list.
asked() {
  printf '%s' "${token:+header = \"Authorization: Bearer $token\"}" \
    | curl -sS --max-time "$2" --config - "$1" 2>/dev/null
}
value_of() { sed -n "s/^$1=//p" .env.voice 2>/dev/null | tail -n 1 | tr -d '\r'; }
field_of() { sed -n "s/.*\"$2\": *\"\{0,1\}\([a-z0-9_]*\).*/\1/p" <<<"$1"; }

# --- the server ---------------------------------------------------------------------

if docker compose version >/dev/null 2>&1; then
  ok "Docker Compose"
else
  missing "Docker Compose does not run for this account" \
    "run this as the account that deploys: sudo -u calevate scripts/voice-loop-check.sh"
fi

free_mib="$(df -Pm "$ROOT" | awk 'NR == 2 {print $4}')"
if (( free_mib >= BUILD_MIB )); then
  ok "disk: $free_mib MB free"
else
  missing "disk: $free_mib MB free, and building the loop takes about $BUILD_MIB MB" \
    "see what holds it: df -h / and docker system df"
fi

memory_mib="$(awk '/^MemAvailable:/ {print int($2 / 1024)}' /proc/meminfo)"
if (( memory_mib >= ROOM_MIB )); then
  ok "memory: $memory_mib MB available"
else
  note "memory: $memory_mib MB available, and two loops during a deploy take about $ROOM_MIB MB"
fi

# --- the settings -------------------------------------------------------------------

api="" token=""
if [[ ! -f .env.voice ]]; then
  missing ".env.voice is not in $ROOT, so a deploy leaves the loop alone" "$RUNBOOK, step 2"
elif [[ ! -r .env.voice ]]; then
  missing ".env.voice cannot be read by $(id -un)" \
    "run this as the account that deploys: sudo -u calevate scripts/voice-loop-check.sh"
else
  api="$(value_of WORKER_API_BASE_URL)" token="$(value_of WORKER_API_TOKEN)"
  case "$(stat -c %a .env.voice)" in
    600|400) ok ".env.voice is there and private" ;;
    *) missing ".env.voice can be read by other accounts" "sudo chmod 600 $ROOT/.env.voice" ;;
  esac
  [[ -n "$api" ]] || missing "WORKER_API_BASE_URL is not in .env.voice" "$RUNBOOK, step 2"
  if (( ${#token} < 32 )); then
    missing "WORKER_API_TOKEN in .env.voice is missing or under 32 characters" "$RUNBOOK, step 2"
    token=""
  fi
fi

if [[ -n "$api" && -n "$token" ]]; then
  # By standard input, so the secret is not on a command line other accounts can list.
  said="$(printf 'header = "Authorization: Bearer %s"\n' "$token" \
    | curl -sS -o /dev/null -w '%{http_code}' --max-time 10 --config - "$api/v1/worker/voice" 2>/dev/null)"
  case "$said" in
    200) ok "our API takes the loop's secret" ;;
    401|403) missing "our API refuses WORKER_API_TOKEN" \
      "put the console's VOICE_WORKER_API_TOKEN in .env.voice ($RUNBOOK, step 2), then: $DEPLOY voice-worker" ;;
    404|405) missing "our API is older than this check" \
      "sudo -u calevate scripts/vps-deploy.sh api voice-runtime workers web" ;;
    *) missing "our API does not answer at $api (${said:-no answer})" \
      "docker compose -p calevate -f compose.prod.yml ps" ;;
  esac
fi

# --- the public name ----------------------------------------------------------------

domain="${ROOT_DOMAIN:-}"
if [[ -z "$domain" ]]; then
  domain="${api#*://}"; domain="${domain%%[/:]*}"; domain="${domain#api.}"
fi
if [[ -z "$domain" ]]; then
  note "the public name is not checked: .env.voice does not say the domain, and ROOT_DOMAIN is not set"
else
  name="voice.$domain"
  if getent ahosts "$name" >/dev/null; then
    ok "$name is in DNS"
  else
    missing "$name is not in DNS" "add it in Cloudflare with the same target as api.$domain ($RUNBOOK, step 1)"
  fi

  # The one nginx serves, because the file belongs to root.
  served="$(openssl s_client -connect 127.0.0.1:443 -servername "$name" </dev/null 2>/dev/null)"
  if [[ "$served" != *"BEGIN CERTIFICATE"* ]]; then
    missing "nginx does not answer on port 443" "sudo nginx -t && sudo systemctl status nginx"
  elif openssl x509 -checkhost "$name" -noout <<<"$served" 2>/dev/null | grep -q 'does match'; then
    ok "the certificate holds $name"
  else
    missing "the certificate nginx serves does not hold $name" "$RUNBOOK, step 1"
  fi
fi

# --- the loop -----------------------------------------------------------------------

running=0
for service in voice-a:8200 voice-b:8201; do
  answer="$(asked "http://127.0.0.1:${service#*:}/healthz" 5)"
  case "$(field_of "$answer" status)" in
    ok)
      running=$((running + 1))
      most="$(field_of "$answer" max_calls)"
      if [[ -n "$most" ]]; then
        ok "${service%:*} takes calls: $(field_of "$answer" calls) on now, $most at most"
      else
        ok "${service%:*} takes calls (it runs with another WORKER_API_TOKEN than .env.voice, so it does not say how many)"
      fi
      # A CPU of its own carries 20. Several programs on one carry ten.
      if (( $(nproc) == 1 && ${most:-0} > 10 )); then
        note "this server has one CPU for everything: above 10 calls speech may break up (VOICE_MAX_CALLS in .env)"
      fi ;;
    "") ;;
    *) note "${service%:*} is finishing $(field_of "$answer" calls) calls and takes no new ones" ;;
  esac
done
if (( running == 0 )); then
  if [[ -n "$(docker compose -f compose.voice.yml ps -aq voice-a voice-b 2>/dev/null)" ]]; then
    missing "the loop does not take calls, though it was started here" \
      "docker compose -f compose.voice.yml logs --tail 50 voice-a voice-b   (then: $DEPLOY voice-worker)"
  else
    missing "the loop has not been started" "$DEPLOY voice-worker"
  fi
fi

if [[ -f "$VHOST" ]]; then
  ok "nginx has the loop's site"
else
  missing "nginx does not have the loop's site ($VHOST)" "$RUNBOOK, step 3 (the nginx line, with its settings)"
fi

if [[ -z "$NEXT" && -n "$domain" ]]; then
  answer="$(asked "https://$name/healthz" 10)"
  if [[ "$(field_of "$answer" status)" == ok ]]; then
    ok "https://$name/healthz answers"
  else
    missing "https://$name/healthz does not answer, though the loop does on this server" \
      "sudo nginx -t && sudo systemctl reload nginx, then the proxied record and SSL mode in Cloudflare"
  fi
fi

echo
if [[ -n "$NEXT" ]]; then
  echo "Next: $NEXT"
  exit 1
fi
echo "Nothing is missing. In the console, \"Address of our call loop\" is wss://${name:-voice.<domain>}; press Check now."
