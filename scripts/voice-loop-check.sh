#!/usr/bin/env bash
# What our own call loop still needs on this server. One line each, and nothing is changed.
#
#   sudo -u whyb scripts/voice-loop-check.sh
#
# Run it before the first start (runbooks/voice-worker.md) and when `voice_loop_down` pages. The
# last line is the next thing to do, and it exits 0 only when the loop takes calls at its public
# address. Values are read and never printed.
#
# The domain comes from `WORKER_API_BASE_URL` in `.env.voice`, or from ROOT_DOMAIN where that
# file is not there yet.

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VHOST="${NGINX_CONF_DIR:-/etc/nginx/conf.d}/whyb-voice.conf"
RUNBOOK="runbooks/voice-worker.md"
DEPLOY="sudo -u whyb scripts/vps-deploy.sh --no-pull"
STEPS="$RUNBOOK, \"Start it beside the application\""
SETTINGS="$STEPS, step 2" CERTIFICATE="$STEPS, step 1"
SITE="$STEPS, step 3 (the nginx line, with its settings)"
TARGET="the same target as api"
API_SERVER="docker compose -p whyb -f compose.prod.yml ps"
# On a server of the loop's own the set-up makes all three, and the application is elsewhere.
if [[ "$(cat "${SERVER_ROLE_FILE:-/etc/whyb/server-role}" 2>/dev/null)" == voice ]]; then
  SETTINGS="sudo scripts/deploy/voice-server-setup.sh settings https://api.<your domain>"
  CERTIFICATE="sudo scripts/deploy/voice-server-setup.sh request"
  SITE="$DEPLOY nginx"
  TARGET="this server's own address"
  API_SERVER="open that address in a browser, then look at the application's server"
fi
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
    "run this as the account that deploys: sudo -u whyb scripts/voice-loop-check.sh"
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
  missing ".env.voice is not in $ROOT, so a deploy leaves the loop alone" "$SETTINGS"
elif [[ ! -r .env.voice ]]; then
  missing ".env.voice cannot be read by $(id -un)" \
    "run this as the account that deploys: sudo -u whyb scripts/voice-loop-check.sh"
else
  api="$(value_of WORKER_API_BASE_URL)" token="$(value_of WORKER_API_TOKEN)"
  case "$(stat -c %a .env.voice)" in
    600|400) ok ".env.voice is there and private" ;;
    *) missing ".env.voice can be read by other accounts" "sudo chmod 600 $ROOT/.env.voice" ;;
  esac
  [[ -n "$api" ]] || missing "WORKER_API_BASE_URL is not in .env.voice" "$SETTINGS"
  if (( ${#token} < 32 )); then
    missing "WORKER_API_TOKEN in .env.voice is missing or under 32 characters" "$SETTINGS"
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
      "put the console's VOICE_WORKER_API_TOKEN in .env.voice ($SETTINGS), then: $DEPLOY voice-worker" ;;
    404|405) missing "our API is older than this check" \
      "sudo -u whyb scripts/vps-deploy.sh api voice-runtime workers web" ;;
    *) missing "our API does not answer at $api (${said:-no answer})" \
      "$API_SERVER" ;;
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
    missing "$name is not in DNS" "add it in Cloudflare, proxied, to $TARGET"
  fi

  # The one nginx serves, because the file belongs to root.
  served="$(openssl s_client -connect 127.0.0.1:443 -servername "$name" </dev/null 2>/dev/null)"
  if [[ "$served" != *"BEGIN CERTIFICATE"* ]]; then
    missing "nginx does not answer on port 443" "sudo nginx -t && sudo systemctl status nginx"
  elif openssl x509 -checkhost "$name" -noout <<<"$served" 2>/dev/null | grep -q 'does match'; then
    ok "the certificate holds $name"
  else
    missing "the certificate nginx serves does not hold $name" "$CERTIFICATE"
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
  missing "nginx does not have the loop's site ($VHOST)" "$SITE"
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

# A carrier opens a WebSocket, which a plain GET of /healthz does not prove: Cloudflare can
# challenge or refuse the upgrade, and nginx can fail to pass it on. 101 is the loop accepting it;
# with no carrier's first words it closes the socket after a few seconds and logs `not_a_call`.
opens() {
  curl -sS -o /dev/null -w '%{http_code}' --http1.1 --max-time 4 \
    -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
    -H 'Sec-WebSocket-Key: d2h5Yi12b2ljZS1jaGVjaw==' "$@" 2>/dev/null
}
if [[ -z "$NEXT" && -n "$domain" ]]; then
  public="$(opens "https://$name/ws/plivo")"
  if [[ "$public" == 101 ]]; then
    ok "a call's WebSocket opens at wss://$name/ws/plivo"
  else
    # The same opening through nginx alone says which side refuses it. `-k`: the certificate was
    # checked above, and the origin certificate is not one curl trusts.
    origin="$(opens -k --resolve "$name:443:127.0.0.1" "https://$name/ws/plivo")"
    # With origin pulls on, 400 is nginx asking for Cloudflare's certificate, which is not here to show.
    asks=""
    if grep -qs 'whyb-origin-pull-on\.conf' "$VHOST"; then asks=400; fi
    if [[ "$origin" == 101 || ( -n "$asks" && "$origin" == "$asks" ) ]]; then
      missing "wss://$name/ws/plivo does not open through Cloudflare (HTTP ${public:-none}); nginx here is not what refuses it" \
        "in Cloudflare: Network, WebSockets on; Security, Bots, Bot Fight Mode off; the rule \"Machine traffic - never challenge\" covers $name ($RUNBOOK, \"Before the first real call\")"
    else
      missing "wss://$name/ws/plivo does not open (HTTP ${public:-none}), nor through nginx here (HTTP ${origin:-none})" \
        "sudo nginx -t, then $SITE"
    fi
  fi
fi

echo
if [[ -n "$NEXT" ]]; then
  echo "Next: $NEXT"
  exit 1
fi
echo "Nothing is missing. In the console, \"Address of our call loop\" is wss://${name:-voice.<domain>}; press Check now."
