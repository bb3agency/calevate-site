#!/usr/bin/env bash
# Make a fresh Ubuntu server the call loop's own: it runs apps/voice-worker and nothing else.
#
#   sudo scripts/deploy/voice-server-setup.sh check         say what is missing; change nothing
#   sudo scripts/deploy/voice-server-setup.sh               set the server up
#   sudo scripts/deploy/voice-server-setup.sh settings URL  our API's address and the loop's secret
#   sudo scripts/deploy/voice-server-setup.sh request       make the key and print the request that
#                                                           Cloudflare signs
#   sudo scripts/deploy/voice-server-setup.sh certificate   take the signed certificate
#   sudo scripts/deploy/voice-server-setup.sh origin-pull   take the CA that Cloudflare's own
#                                                           requests are checked against
#
# Run from the checkout at /var/www/whyb, in the order of runbooks/voice-worker.md, "A server of its
# own". Each may be run again at any time: it looks first, changes only what differs, prints each
# change, and the second run prints none. Nothing is ever deleted: a file it replaces is kept beside
# it. What ends up here: no database, no Redis, no key of ours but the loop's own secret.

set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HERE="$ROOT/infra/voice-server"
ACCOUNT=whyb
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TLS=/etc/ssl/whyb
LIVE="$TLS/live"
CA=/etc/nginx/certs/whyb-origin-pull-ca.pem
ROLE=/etc/whyb/server-role
#: The marker of the firewall rules this script owns, and may therefore take away again.
MARK=whyb-cloudflare
# The makers' keys, checked whenever they are fetched. nginx: nginx.org/en/linux_packages.html.
# Docker: download.docker.com/linux/ubuntu/gpg. Both read 19 Dec 2026.
NGINX_KEYS="573BFD6B3D8FBC641079A6ABABF5BD827BD9BF62 8540A6F18833A80E9C1653A42FD21310B49F6B46 9E9BE90EACBCDE69FE9B204CBCDCD8A38D88A2B3"
DOCKER_KEYS="9DC858229FC7DD38854AE2D88D81803C0EBFCD88"

LOOK=0
CHANGED=0

say()     { printf '%s\n' "$*"; }
ok()      { printf 'ok       %s\n' "$*"; }
todo()    { printf 'TODO     %s\n' "$*"; LEFT+=("$*"); }
die()     { printf '\n[stopped] %s\n' "$*" >&2; exit 1; }
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
trap 'printf "\n[stopped] line %s failed. What was printed above as changed is changed; run this again once the cause is gone.\n" "$LINENO" >&2' ERR
LEFT=()

# change <what, in words> <command...>: say it, and do it unless only looking.
change() {
  local what=$1; shift
  if (( LOOK )); then printf 'would    %s\n' "$what"; return 0; fi
  # Said here, because a caller that asks `if put ...` has switched errexit off for all of this.
  "$@" >/dev/null || die "could not: $what"
  CHANGED=$((CHANGED + 1))
  printf 'changed  %s\n' "$what"
}

# put <file here> <its place> <mode> [owner:group]: install it where it differs. Says with its status
# whether it did, for the service that has to read it again.
put() {
  local from="$WORK/put" to=$2 mode=$3 owner=${4:-root:root}
  # A copy first: what is handed over may be a pipe, which can be read once.
  (umask 077; cat "$1" > "$from")
  if [[ -f "$to" ]] && cmp -s "$from" "$to" \
     && [[ "$(stat -c '%a %U:%G' "$to")" == "$((10#$mode)) $owner" ]]; then
    ok "$to"; return 1
  fi
  if [[ -f "$to" ]]; then change "$to kept as $to.$STAMP" cp -p "$to" "$to.$STAMP"; fi
  change "$to" install -D -m "$mode" -o "${owner%:*}" -g "${owner#*:}" "$from" "$to"
}

folder() {
  local to=$1 mode=$2 owner=$3
  if [[ -d "$to" && "$(stat -c '%a %U:%G' "$to")" == "$((10#$mode)) $owner" ]]; then ok "$to"; return 0; fi
  change "$to" install -d -m "$mode" -o "${owner%:*}" -g "${owner#*:}" "$to"
}

service_on() {
  if systemctl is-enabled --quiet "$1" 2>/dev/null && systemctl is-active --quiet "$1"; then
    ok "$1 runs, and after a restart"
  else
    change "$1 runs, and after a restart" systemctl enable --now "$1"
  fi
}

value_of() { sed -n "s/^$1=//p" "$ROOT/.env.voice" 2>/dev/null | tail -n 1 | tr -d '\r'; }
#: whybvoice.com, from our API's address in .env.voice.
domain() { local api; api="$(value_of WORKER_API_BASE_URL)"; api="${api#*://}"; api="${api%%[/:]*}"; printf '%s' "${api#api.}"; }

# --- what must be true before anything is touched -------------------------------------------------

inspect() {
  (( EUID == 0 )) || die "run it as root: sudo $0"
  # shellcheck source=/dev/null
  . /etc/os-release
  [[ "${ID:-}" == ubuntu && " 24.04 26.04 " == *" ${VERSION_ID:-} "* ]] || die \
    "this is ${PRETTY_NAME:-not a system it knows}. It is written for Ubuntu 24.04 and 26.04 LTS."
  [[ "$ROOT" == /var/www/whyb ]] || die "the checkout is at $ROOT. Put it at /var/www/whyb: the deploy,
     the timers and the sudo rule all name that path."
  # The application's server must never become this one: the deploy would stop serving the site.
  if [[ ! -f "$ROLE" ]]; then
    local found
    for found in "$ROOT/apps/web/.env.local" /etc/nginx/conf.d/whyb-site.conf /etc/postgresql; do
      [[ ! -e "$found" ]] || die "$found is here, so this server runs the application. The call loop's
     own server is another machine."
    done
    if [[ -f "$ROOT/.env" ]] && grep -qE '^(DATABASE_URL|PLATFORM_KEK)=' "$ROOT/.env"; then
      die "$ROOT/.env holds the application's secrets, so this server runs it. The call loop's own
     server is another machine."
    fi
  fi
}

# --- programs --------------------------------------------------------------------------------------

installed() { dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q 'install ok installed'; }

packages() {
  local want=() name
  for name in "$@"; do if ! installed "$name"; then want+=("$name"); fi; done
  if (( ${#want[@]} == 0 )); then ok "installed: $*"; return 0; fi
  change "installed ${want[*]}" env DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l \
    apt-get install -y -qq -o Dpkg::Use-Pty=0 "${want[@]}"
}

# archive <name> <key address> <the keys it may hold> <its line>
archive() {
  local name=$1 address=$2 keys=$3 line=$4 ring="/etc/apt/keyrings/$1.gpg" work held
  if [[ -f "$ring" && -f "/etc/apt/sources.list.d/$name.list" ]] \
     && [[ "$(cat "/etc/apt/sources.list.d/$name.list")" == "$line" ]]; then
    ok "$name comes from its makers"; return 0
  fi
  if (( LOOK )); then printf 'would    take %s from its makers\n' "$name"; return 0; fi
  work="$(mktemp -d)"
  curl -fsSL "$address" | gpg --homedir "$work" --dearmor > "$work/key.gpg"
  held="$(gpg --homedir "$work" --show-keys --with-colons "$work/key.gpg" 2>/dev/null \
    | awk -F: '$1 == "pub" {want = 1} $1 == "fpr" && want {print $10; want = 0}')"
  [[ -n "$held" ]] || die "$address gave no key"
  local one
  for one in $held; do
    [[ " $keys " == *" $one "* ]] || die "$address holds a key we do not know ($one). Read the maker's page
     and, if they changed it, put the new one in this script."
  done
  install -D -m 0644 "$work/key.gpg" "$ring"
  rm -r "$work"
  printf '%s\n' "$line" > "/etc/apt/sources.list.d/$name.list"
  change "$name comes from its makers, its key checked" apt-get update -qq
}

programs() {
  local arch; arch="$(dpkg --print-architecture)"
  if [[ -z "$(find /var/lib/apt/lists -name '*Packages*' -print -quit 2>/dev/null)" ]]; then
    change "read what Ubuntu's archive holds" apt-get update -qq
  fi
  packages ca-certificates curl git gnupg gettext-base iproute2 jq openssl ufw fail2ban \
    unattended-upgrades needrestart
  archive nginx https://nginx.org/keys/nginx_signing.key "$NGINX_KEYS" \
    "deb [arch=$arch signed-by=/etc/apt/keyrings/nginx.gpg] https://nginx.org/packages/ubuntu $VERSION_CODENAME nginx"
  if put <(printf 'Package: *\nPin: origin nginx.org\nPin: release o=nginx\nPin-Priority: 900\n') \
       /etc/apt/preferences.d/99nginx 0644; then :; fi
  archive docker https://download.docker.com/linux/ubuntu/gpg "$DOCKER_KEYS" \
    "deb [arch=$arch signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $VERSION_CODENAME stable"
  # Before Docker is installed, so that it never starts without them.
  if put "$HERE/docker-daemon.json" /etc/docker/daemon.json 0644 && (( ! LOOK )); then
    if systemctl is-active --quiet docker 2>/dev/null; then docker_reads_again; fi
  fi
  packages nginx docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  service_on docker
}

# A restart of Docker ends the calls on a running loop: its port is held by Docker's own helper.
docker_reads_again() {
  if [[ -n "$(docker ps -q --filter label=com.docker.compose.project=whyb-voice)" ]]; then
    todo "Docker has new settings and the loop is running, so it was not restarted. When no call is on: sudo systemctl restart docker"
  else
    change "Docker read its settings again" systemctl restart docker
  fi
}

# --- the account, its folders and its one privilege -------------------------------------------------

account() {
  if id "$ACCOUNT" >/dev/null 2>&1; then ok "account $ACCOUNT"
  else change "account $ACCOUNT, with no password" adduser --disabled-password --gecos '' "$ACCOUNT"; fi
  if [[ " $(id -nG "$ACCOUNT" 2>/dev/null) " == *" docker "* ]]; then ok "$ACCOUNT may use Docker"
  else change "$ACCOUNT may use Docker" usermod -aG docker "$ACCOUNT"; fi
  if [[ "$(stat -c %U "$ROOT")" == "$ACCOUNT" ]]; then ok "$ROOT belongs to $ACCOUNT"
  else change "$ROOT belongs to $ACCOUNT" chown -R "$ACCOUNT:$ACCOUNT" "$ROOT"; fi
  # systemd opens it for the report before anything has been deployed.
  folder "$ROOT/.deploy-state" 0755 "$ACCOUNT:$ACCOUNT"
  folder /etc/whyb 0755 root:root
  if put <(echo voice) "$ROLE" 0644; then :; fi
  folder /var/lib/whyb 0755 root:root
  folder /var/lib/whyb/nginx-staging 0750 "$ACCOUNT:$ACCOUNT"
  folder /var/lib/whyb/nginx-staging/conf.d 0750 "$ACCOUNT:$ACCOUNT"
  folder /var/lib/whyb/nginx-staging/snippets 0750 "$ACCOUNT:$ACCOUNT"
  if put "$ROOT/infra/privileged/sbin/whyb-nginx-apply" /usr/local/sbin/whyb-nginx-apply 0755; then :; fi
  (( LOOK )) || visudo -cqf "$ROOT/infra/privileged/sudoers.d/whyb-deploy" || die "the sudo rule does not parse"
  if put "$ROOT/infra/privileged/sudoers.d/whyb-deploy" /etc/sudoers.d/whyb-deploy 0440; then :; fi
}

# --- who may reach it --------------------------------------------------------------------------------

has_login_key() {
  local home
  for home in /root $(getent group sudo | cut -d: -f4 | tr ',' '\n' | xargs -r -n1 getent passwd | cut -d: -f6); do
    if [[ -s "$home/.ssh/authorized_keys" ]]; then return 0; fi
  done
  return 1
}

ssh_by_key() {
  if ! has_login_key; then
    todo "no account that can become root holds an SSH key, so passwords stay on: switching them off now would lock you out. Add your key (the host's panel can), then run this again."
    return 0
  fi
  if put "$HERE/sshd.conf" /etc/ssh/sshd_config.d/00-whyb.conf 0644 && (( ! LOOK )); then
    mkdir -p /run/sshd
    sshd -t || die "sshd does not accept the new settings. Nothing was reloaded; remove
     /etc/ssh/sshd_config.d/00-whyb.conf"
    change "sshd read its settings again" systemctl reload-or-restart ssh
  fi
  (( LOOK )) && return 0
  mkdir -p /run/sshd
  [[ "$(sshd -T 2>/dev/null | awk '$1 == "passwordauthentication" {print $2}')" == no ]] \
    || die "sshd still takes passwords, though it was told not to: another file in /etc/ssh/sshd_config.d
     is read first. Look at: sudo sshd -T | grep password"
  ok "SSH by key only"
}

ssh_port() {
  local port
  mkdir -p /run/sshd
  port="$(sshd -T 2>/dev/null | awk '$1 == "port" && !said {print $2; said = 1}' || true)"
  printf '%s' "${port:-22}"
}

# The addresses the origin lock already trusts, so the two cannot differ.
cloudflare_ranges() {
  sed -nE 's#^[[:space:]]+([0-9a-fA-F:.]+/[0-9]+) 1;.*#\1#p' "$ROOT/infra/nginx/origin-trust.conf.template"
}

firewall() {
  local port range added wanted=() held stale
  port="$(ssh_port)"
  mapfile -t wanted < <(cloudflare_ranges)
  (( ${#wanted[@]} >= 15 )) || die "read only ${#wanted[@]} Cloudflare ranges from infra/nginx/origin-trust.conf.template"
  added="$(ufw show added 2>/dev/null || true)"
  if grep -qE "^ufw limit $port/tcp" <<<"$added"; then ok "firewall: SSH on $port, at most a few tries a minute"
  else change "firewall: SSH on $port, at most a few tries a minute" ufw limit "$port/tcp" comment whyb-ssh; fi
  for range in "${wanted[@]}"; do
    grep -qF "from $range to any port 443" <<<"$added" && continue
    change "firewall: 443 from Cloudflare's $range" \
      ufw allow proto tcp from "$range" to any port 443 comment "$MARK"
  done
  # A range Cloudflare gave up may belong to anybody now.
  while read -r held; do
    [[ -n "$held" ]] || continue
    stale=1
    for range in "${wanted[@]}"; do if [[ "$held" == "$range" ]]; then stale=0; fi; done
    if (( stale )); then
      change "firewall: 443 no longer from $held" ufw delete allow proto tcp from "$held" to any port 443
    fi
  done < <(sed -nE "s/^ufw allow from ([^ ]+) to any port 443 proto tcp comment '$MARK'.*/\1/p" <<<"$added")
  if ufw status verbose 2>/dev/null | grep -q '^Default: deny (incoming)'; then ok "firewall: on, all else refused"
  else
    change "firewall: everything else refused" ufw default deny incoming
    change "firewall: on" ufw --force enable
  fi
  service_on fail2ban
}

# --- how it behaves when nobody looks ------------------------------------------------------------------

housekeeping() {
  if put "$HERE/apt-unattended.conf" /etc/apt/apt.conf.d/52whyb-unattended 0644; then :; fi
  if put "$HERE/needrestart.conf" /etc/needrestart/conf.d/whyb.conf 0644; then :; fi
  if put "$ROOT/infra/hygiene/journald-cap.conf" /etc/systemd/journald.conf.d/whyb-cap.conf 0644; then
    change "the journal's size is capped" systemctl restart systemd-journald
  fi
  if [[ "$(timedatectl show -p Timezone --value)" == Asia/Kolkata ]]; then ok "clock: Asia/Kolkata"
  else change "clock: Asia/Kolkata" timedatectl set-timezone Asia/Kolkata; fi
  # Plivo's signatures and our claims are judged by time. Ubuntu 26.04 ships chrony, 24.04 timesyncd.
  if systemctl is-active --quiet chrony || systemctl is-active --quiet systemd-timesyncd; then
    ok "clock: kept right over the network"
  else
    packages chrony
    service_on chrony
  fi
  if [[ -n "$(swapon --noheadings --show)" ]]; then ok "swap: $(swapon --noheadings --show=SIZE | head -n 1 | tr -d ' ')"
  else change "2 GB of swap, for building a release" make_swap; fi
  local work; work="$(mktemp -d)"
  # The application server's unit, less its alarm: that mails through the application, which is not
  # here. This server's disk is judged by our API from its own report instead.
  sed -e '/^OnFailure=/d' -e 's#^Environment=HOME=.*#&\nEnvironment=COMPOSE_PROJECT=whyb-voice IMAGE_REPO=whyb/voice-worker#' \
    "$ROOT/infra/hygiene/systemd/whyb-hygiene.service" > "$work/whyb-hygiene.service"
  local unit again=0
  for unit in "$work/whyb-hygiene.service" "$ROOT/infra/hygiene/systemd/whyb-hygiene.timer" \
              "$HERE/whyb-voice-report.service" "$HERE/whyb-voice-report.timer"; do
    if put "$unit" "/etc/systemd/system/$(basename "$unit")" 0644; then again=1; fi
  done
  rm -r "$work"
  if (( again )); then change "systemd read the units again" systemctl daemon-reload; fi
  service_on whyb-hygiene.timer
  if [[ -f "$ROOT/.env.voice" ]]; then service_on whyb-voice-report.timer
  else todo "the loop's settings: sudo $0 settings https://api.<your domain>"; fi
}

make_swap() {
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap -q /swapfile
  swapon /swapfile || { rm /swapfile; say "note     this machine allows no swap file; continuing without"; return 0; }
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
}

# --- nginx, before the loop's own site ------------------------------------------------------------------

web_server() {
  folder /etc/nginx/conf.d 0755 root:root
  folder /etc/nginx/snippets 0755 root:root
  folder /etc/nginx/certs 0755 root:root
  folder "$TLS" 0755 root:root
  folder "$LIVE" 0755 root:root
  # The package's example site answers on port 80 beside our refusal of every unknown name.
  if [[ -f /etc/nginx/conf.d/default.conf ]]; then
    change "nginx's example site set aside as default.conf.off" mv /etc/nginx/conf.d/default.conf /etc/nginx/conf.d/default.conf.off
  fi
  service_on nginx
  if [[ -f "$LIVE/fullchain.pem" ]]; then ok "certificate until $(openssl x509 -noout -enddate -in "$LIVE/fullchain.pem" | cut -d= -f2)"
  else todo "the certificate: sudo $0 request, have Cloudflare sign it, then sudo $0 certificate"; fi
  if [[ -f "$CA" ]]; then ok "only our own Cloudflare zone may connect (origin pulls)"
  else todo "origin pulls: copy the application server's $CA, then sudo $0 origin-pull"; fi
}

# Ten until the load run has been made on this machine (docs/VOICE-WORKER.md, "A server of its own"):
# a host's shared processor may carry half of what a laptop's does. Written once: a figure changed by
# hand afterwards is the operator's.
sizes() {
  local file="$ROOT/.env"
  if [[ -f "$file" ]] && grep -q '^VOICE_MAX_CALLS=' "$file"; then
    ok "calls at once: $(sed -n 's/^VOICE_MAX_CALLS=//p' "$file")"; return 0
  fi
  change "calls at once: 10, until measured on this machine" sh -c \
    "umask 077; echo VOICE_MAX_CALLS=10 >> '$file'; chown $ACCOUNT:$ACCOUNT '$file'"
}

# --- proof ------------------------------------------------------------------------------------------------

prove() {
  say ""
  say "What can be reached from outside (firewall: SSH, and 443 from Cloudflare):"
  local open bad=""
  open="$(ss -Htln | awk '{print $4}' | grep -vE '^(127\.|\[::1\]|\[::ffff:127\.)' | sed 's/.*://' | sort -un | tr '\n' ' ' || true)"
  local port ssh; ssh="$(ssh_port)"
  for port in $open; do
    [[ " $ssh 80 443 " == *" $port "* ]] || bad+=" $port"
  done
  say "  listening beyond this machine: ${open:-nothing}"
  [[ -z "$bad" ]] || die "port(s)$bad listen beyond this machine and nothing here should. See: sudo ss -tlnp"
  say ""
  if (( LOOK )); then say "Nothing was changed."; else say "$CHANGED change(s) made."; fi
  if (( ${#LEFT[@]} )); then
    say "Still to do:"
    printf '  - %s\n' "${LEFT[@]}"
  elif (( ! LOOK )); then
    say "The server is ready. Next, as $ACCOUNT: scripts/vps-deploy.sh --no-pull voice-worker nginx"
  fi
}

set_up() {
  inspect
  programs
  account
  ssh_by_key
  firewall
  web_server
  sizes
  housekeeping
  prove
}

# --- the three things only a person can bring --------------------------------------------------------------

settings() {
  inspect
  local api=${1:-} token="" again
  [[ "$api" =~ ^https://api\.[a-z0-9.-]+$ ]] || die "give our API's address: sudo $0 settings https://api.<your domain>"
  say "Paste the call loop's secret. It is the one the application server's .env.voice.off holds, or"
  say "press Enter for a new one, to be saved in the console."
  read -rsp 'Secret (not shown): ' token; echo
  if [[ -z "$token" ]]; then
    token="$(openssl rand -hex 32)"
    printf '\n%s\n\n' "$token"
    say "Save that line in the console: Switch engine, our own call loop, Set up, the secret's own row."
    say "Saving it there also sends it to Pipecat Cloud and restarts the loop there, so do it between calls."
    read -rp 'Saved it? Press Enter: ' again; : "$again"
    clear 2>/dev/null || true
    sleep 15
  fi
  (( ${#token} >= 32 )) || die "that is under 32 characters, so it is not the secret"
  local answer
  answer="$(printf 'header = "Authorization: Bearer %s"\n' "$token" \
    | curl -sS -o /dev/null -w '%{http_code}' --max-time 15 --config - "$api/v1/worker/voice" || true)"
  case "$answer" in
    200) ok "our API takes the secret" ;;
    401|403) die "our API refuses that secret. Nothing was written." ;;
    *) die "our API does not answer at $api (${answer:-no answer}). Nothing was written." ;;
  esac
  if put <(printf 'WORKER_API_BASE_URL=%s\nWORKER_API_TOKEN=%s\n' "$api" "$token") \
       "$ROOT/.env.voice" 0600 "$ACCOUNT:$ACCOUNT"; then
    say "A loop that is running reads it at its next deploy."
  fi
}

request() {
  inspect
  local name; name="$(domain)"
  [[ -n "$name" ]] || die "first the settings, which say the domain: sudo $0 settings https://api.<your domain>"
  folder "$TLS" 0755 root:root
  local key="$TLS/next.key"
  if [[ -f "$key" ]]; then ok "the key made before is used again"
  else change "a private key, which never leaves this server" sh -c "umask 077; openssl ecparam -name prime256v1 -genkey -noout -out '$key'"; fi
  say ""
  openssl req -new -key "$key" -subj "/CN=$name" -addext "subjectAltName=DNS:$name,DNS:*.$name"
  say ""
  say "Cloudflare, $name, SSL/TLS, Origin Server, Create Certificate: choose \"Use my private key and"
  say "CSR\", paste the block above, names *.$name and $name, 15 years, Create. Copy the certificate it"
  say "shows, then: sudo $0 certificate"
}

# The pasted file on standard input, into $1. Ends at the last line of the last block or Ctrl+D.
pasted() {
  say "Paste it, then press Enter and Ctrl+D:"
  tr -d '\r' > "$1"
  openssl x509 -noout -in "$1" 2>/dev/null || die "that is not a certificate. Nothing was changed."
}

certificate() {
  inspect
  local name work key=""; name="$(domain)"; work="$(mktemp -d)"
  [[ -n "$name" ]] || die "first the settings: sudo $0 settings https://api.<your domain>"
  pasted "$work/cert.pem"
  local candidate
  for candidate in "$TLS/next.key" "$LIVE/privkey.pem"; do
    if [[ -f "$candidate" ]] && cmp -s <(openssl pkey -in "$candidate" -pubout) <(openssl x509 -in "$work/cert.pem" -noout -pubkey); then
      key="$candidate"; break
    fi
  done
  [[ -n "$key" ]] || die "it was not made from this server's request. Run: sudo $0 request"
  openssl x509 -noout -checkhost "voice.$name" -in "$work/cert.pem" | grep -q 'does match' \
    || die "it does not cover voice.$name. Create it again with the name *.$name."
  openssl x509 -noout -checkend 86400 -in "$work/cert.pem" >/dev/null || die "it has run out, or does within a day"
  cp "$key" "$work/key.pem"
  folder "$LIVE" 0755 root:root
  if put "$work/key.pem" "$LIVE/privkey.pem" 0600; then :; fi
  if put "$work/cert.pem" "$LIVE/fullchain.pem" 0644; then :; fi
  # The door that answers a connection naming no site shows the same one.
  if put "$work/key.pem" "$TLS/origin.key" 0600; then :; fi
  if put "$work/cert.pem" "$TLS/origin.pem" 0644; then :; fi
  if [[ -f "$TLS/next.key" ]]; then mv "$TLS/next.key" "$TLS/used.$STAMP.key"; fi
  rm -r "$work"
  if [[ -f /etc/nginx/conf.d/whyb-voice.conf ]]; then
    nginx -t || die "nginx does not accept it. The former files are beside the new ones (.$STAMP)."
    change "nginx reads it: new calls use it, those on are not cut" systemctl reload nginx
  fi
  ok "until $(openssl x509 -noout -enddate -in "$LIVE/fullchain.pem" | cut -d= -f2)"
}

origin_pull() {
  inspect
  local work; work="$(mktemp -d)"
  pasted "$work/ca.pem"
  openssl x509 -noout -text -in "$work/ca.pem" | grep -q 'CA:TRUE' || die "that is not a CA certificate. Nothing was changed."
  folder /etc/nginx/certs 0755 root:root
  if put "$work/ca.pem" "$CA" 0644; then :; fi
  rm -r "$work"
  say "The next deploy of nginx here asks every connection for Cloudflare's own certificate."
}

case "${1:-}" in
  "")          set_up ;;
  check)       LOOK=1; set_up ;;
  settings)    settings "${2:-}" ;;
  request)     request ;;
  certificate) certificate ;;
  origin-pull) origin_pull ;;
  -h|--help)   sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' ;;
  *)           echo "unknown: $1 (try --help)" >&2; exit 2 ;;
esac
