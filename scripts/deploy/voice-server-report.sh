#!/usr/bin/env bash
# Tell our API how this server stands: disk, processor time lost to the host, memory, certificate.
#
# Run every five minutes by whyb-voice-report.timer on the call loop's own server. That machine can
# send no mail and holds no key but the loop's, so our API raises the alarms
# (`apps/workers/voice_server_watch.py`). Values of .env.voice are read and never printed.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
STATE="${WHYB_DEPLOY_STATE:-$ROOT/.deploy-state}"
LAST="$STATE/voice-report.stat"

value_of() { sed -n "s/^$1=//p" "$ROOT/.env.voice" | tail -n 1 | tr -d '\r'; }

# "busy and idle together" and "steal", in ticks since the machine started (proc(5), `cpu` line).
ticks() { awk '$1 == "cpu" {for (i = 2; i <= 9; i++) all += $i; print all, $9; exit}' /proc/stat; }

steal_percent() {
  local all stolen all_before=0 stolen_before=0
  read -r all stolen < <(ticks)
  if [[ -r "$LAST" ]]; then read -r all_before stolen_before < "$LAST"; fi
  # A machine that restarted counts from nothing again.
  if (( all < all_before )); then all_before=0 stolen_before=0; fi
  printf '%s %s\n' "$all" "$stolen" > "$LAST"
  if (( all == all_before )); then echo 0; return; fi
  echo $(( (stolen - stolen_before) * 100 / (all - all_before) ))
}

# The one nginx serves, as Cloudflare meets it; nothing when it serves none.
certificate_until() {
  local end
  end="$(openssl s_client -connect 127.0.0.1:443 </dev/null 2>/dev/null \
    | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2)" || return 0
  [[ -z "$end" ]] || date -u -d "$end" +%Y-%m-%dT%H:%M:%SZ
}

mkdir -p "$STATE"
api="$(value_of WORKER_API_BASE_URL)" token="$(value_of WORKER_API_TOKEN)"
[[ -n "$api" && -n "$token" ]] || { echo ".env.voice does not hold both its settings" >&2; exit 1; }

steal="$(steal_percent)"
disk="$(df -P "$ROOT" | awk 'NR == 2 {print int($5)}')"
memory="$(awk '/^MemAvailable:/ {print int($2 / 1024)}' /proc/meminfo)"
until="$(certificate_until)"
version=""
if [[ -r "$STATE/deployed-sha" ]]; then version="$(cut -c1-40 "$STATE/deployed-sha")"; fi

body="$(jq -nc --argjson disk "$disk" --argjson steal "$steal" --argjson memory "$memory" \
  --argjson cpus "$(nproc)" --arg until "$until" --arg version "$version" \
  '{disk_percent: $disk, steal_percent: $steal, memory_free_mb: $memory, cpus: $cpus,
    version: $version, certificate_until: (if $until == "" then null else $until end)}')"

# The secret by standard input, so it is not on a command line other accounts can list.
printf 'header = "Authorization: Bearer %s"\n' "$token" \
  | curl -fsS --max-time 20 --retry 2 -o /dev/null --config - \
      -H 'Content-Type: application/json' -d "$body" "${api%/}/v1/worker/voice/server"
echo "told our API: $body"
