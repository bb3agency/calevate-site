# Moving the production host to the WHYB Voice names (D-1127)

One sitting, about an hour and a half, calls and dashboards down for most of it. Umesh runs the
commands as `d_user`; Claude reads each output before the next block. **Stop at the first thing
that does not match** and paste it. Nothing here deletes data: old folders, the old Redis volume
and the old dumps stay until step 12.

**This was run on 18 Dec 2026.** What it left, and where it differed from these steps, is in
"Record of the 18 Dec 2026 run" at the end.

The host facts below come from this repository and from what was pasted on 28-29 Oct 2026.
Step 1 checks them. Anything that differs is settled there, before the first change.

## 0. Before the day

Claude does not start step 1 until every box is ticked.

- [ ] 0.12.0 and the release that drops the retired engine's tables are live and settled.
- [ ] Resend shows `whybvoice.com` as Verified, or every email stops at the switch.
- [ ] The Udyam certificate shows WHYB Voice, its values are in
      `apps/web/src/lib/legal/placeholders.ts`, and `ENTITY_REGISTRATION_CONFIRMED` is `true`.
      The web build refuses otherwise.
- [ ] `MANUAL-TASKS.md` B5, B6 and B7 are ticked: Google, Zoho, HubSpot and Meta already hold the
      `app.whybvoice.com` return addresses. From the deploy on, every sign-in with Google and every
      CRM connection sends people back to `app.whybvoice.com`, whatever the console says
      (`core/console_links.client_console_redirect`), and a provider that does not know that
      address refuses it.
- [ ] `MANUAL-TASKS.md` B9 is ticked: Meta has approved our own WhatsApp templates under their
      `whyb_` names, or the console pins the approved old names (B9 lists both).
- [ ] No client number is on the healer's hold (Ops shows no forwarded agents): a held number rings
      out through an address on the old domain.
- [ ] **Both automatic deployers are paused BEFORE the rename is pushed to `production`:**

```sh
systemctl list-unit-files 'actions.runner.*' 'calevate-autodeploy*'
sudo -u calevate touch /var/www/calevate/.deploy-state/autodeploy.paused
```

If an `actions.runner.*` unit is listed, Umesh also sets the GitHub variable `VPS_DEPLOY_ENABLED`
to `false` (github.com, the repository, Settings > Secrets and variables > Actions > Variables tab
> `VPS_DEPLOY_ENABLED` > pencil > `false` > Update variable). Then Claude pushes the release to
`production` and names its commit. Should a push reach the host anyway, the migration refuses
while the old database role exists, so nothing is swapped.

## 1. Look, change nothing

```sh
id calevate; ls -la /var/www /etc/calevate /etc/ssl/calevate /opt /var/backups /var/lib/calevate /var/log/calevate
systemctl list-unit-files 'calevate-*' 'pm2-*' 'actions.runner.*'
sudo ls -d /home/calevate/actions-runner* 2>/dev/null
ls -d /etc/systemd/system/*calevate*.d 2>/dev/null
sudo -iu calevate pm2 ls
sudo crontab -u calevate -l
ls -l /etc/nginx/conf.d /etc/nginx/snippets /etc/nginx/certs /etc/sudoers.d /usr/local/sbin
docker ps -a --format '{{.Names}}  {{.Image}}  {{.Label "com.docker.compose.project"}}'; docker volume ls
sudo -u postgres psql -c "SELECT rolname, left(rolpassword,13) AS kind FROM pg_authid WHERE rolname LIKE 'calevate%'" -c "\l"
sudo -u postgres psql -d calevate -Atc "SELECT version_num FROM alembic_version"
sudo -u calevate git -C /var/www/calevate fetch -q origin production && sudo -u calevate git -C /var/www/calevate rev-parse origin/production && sudo -u calevate git -C /var/www/calevate show origin/production:alembic/versions/d1f7b3e95a20_the_product_is_whyb_voice.py | grep '^down_revision'
sudo grep -v '^\s*#' /etc/postgresql/16/main/pg_hba.conf | grep -v '^\s*$'
sudo grep -rlni calevate /etc/systemd /etc/cron* /etc/logrotate.d /etc/environment /etc/postgresql /etc/wal-g /home/calevate/.profile 2>/dev/null
sudo grep -rnoE '\b[A-Z_]*CALEVATE[A-Z_]*=' /etc/calevate /etc/systemd/system/*.d /home/calevate/.profile 2>/dev/null
sudo -u calevate grep -oE '^[A-Z_]+=' /var/www/calevate/.env | sort; sudo -u calevate grep -niE 'calevate' /var/www/calevate/.env | grep -oE '^[0-9]+:[A-Z_]+='
sudo -u calevate grep -m1 -oE '^REDIS_URL=\S*/[0-9]+' /var/www/calevate/.env | grep -oE '[0-9]+$'
sudo grep -ho 'origin-pull-[a-z]*\.conf' /etc/nginx/conf.d/*.conf | sort | uniq -c
systemctl show calevate-dump-offsite.service -p Environment --no-pager 2>/dev/null; sudo grep -n '^\[' /etc/calevate/rclone.conf 2>/dev/null
```

What each answer decides:

- `kind` must read `SCRAM-SHA-256` for both roles: PostgreSQL clears an `md5` password when a role
  is renamed, so one of those needs its password set again in step 4.
- The `alembic_version` line must equal the `down_revision` printed after it, and the commit before
  it must be the one Claude named. If they differ, a migration is missing or extra: stop. Step 2
  records this value, and going back goes down to exactly it.
- A runner folder or an `actions.runner.*` unit means GitHub deploys this host: step 3 stops it,
  step 10 registers it again under the new name, and the pull timer stays off. With neither, step 10
  turns the pull timer on.
- The `*.d` folders and the `CALEVATE_` names are what steps 6 and 10 rename. The `grep` lines on
  settings files print names only, never a value.
- The number after `REDIS_URL` is the Redis database (`0` when nothing prints). Use it as `-n` in
  steps 3 and 7.
- `origin-pull-off`, `-optional` or `-on` is the live origin-pull mode. Umesh also reads the GitHub
  variables (Settings > Secrets and variables > Actions > Variables tab) and tells Claude
  `CF_ORIGIN_PULL`, `ROOT_DOMAIN`, `TLS_LIVE_DIR`, `ORIGIN_CERT_PATH` and `ORIGIN_KEY_PATH`. Where the
  nginx file and the variable disagree, the nginx file is what runs; step 9 deploys with that.
- `calevate-dump-offsite` in the unit list, with its `OFFSITE_REMOTE` and the rclone section name,
  means the nightly offsite copy runs: steps 3, 6 and 10 carry it over. The part of
  `OFFSITE_REMOTE` after the colon is the bucket, which keeps its name.
- A crontab line is rewritten with Claude in step 5.

## 2. Back up, and prove the backup

```sh
S=$(date +%Y%m%d-%H%M)
sudo install -d -m 0700 /root/pre-whyb
sudo cp -a /etc/nginx /etc/sudoers.d /etc/calevate /etc/wal-g /usr/local/sbin /root/pre-whyb/
sudo cp -a /etc/systemd/system /root/pre-whyb/systemd
sudo cp -a /var/www/calevate/.env /root/pre-whyb/app.env
sudo cp -a /var/www/calevate/apps/web/.env.local /root/pre-whyb/web.env.local
test -f /var/www/calevate/.env.voice && sudo cp -a /var/www/calevate/.env.voice /root/pre-whyb/voice.env
sudo cp -a /home/calevate/.profile /root/pre-whyb/profile
sudo crontab -u calevate -l 2>/dev/null | sudo tee /root/pre-whyb/crontab >/dev/null
sudo -u calevate cat /var/www/calevate/.deploy-state/deployed-sha | sudo tee /root/pre-whyb/live-sha
sudo -u postgres psql -d calevate -Atc "SELECT version_num FROM alembic_version" | sudo tee /root/pre-whyb/alembic-head
```

The database dump comes at the end of step 3, once nothing writes to it any more.

## 3. Stop everything that uses the old names

First let the job queue settle. Run these two lines every minute or so (`-n` from step 1, and the
Redis container name step 1 printed if it differs):

```sh
docker exec calevate-redis-1 redis-cli -n 0 EVAL "local t=redis.call('TIME') local now=string.format('%d', t[1]*1000) local r={} for _,q in ipairs(KEYS) do r[#r+1]=q..' due='..redis.call('ZCOUNT',q,'-inf',now)..' later='..redis.call('ZCOUNT',q,'('..now,'+inf') end return r" 2 arq:queue arq:bulk
docker exec calevate-redis-1 redis-cli -n 0 --scan --pattern 'arq:in-progress:*' | wc -l
```

Go on when the second line reads 0 (a scheduled job's mark stays a minute after it ends) and `due`
is 0 or close to it. `later` counts jobs booked for a later time; they are copied with the data in
step 7 and run under the new release, so they need not reach 0, only be few. The queue stores a
job's arguments with Python's pickle; the jobs we queue pass text, numbers and plain mappings, but
that has not been proved for every one. If a job fails after the switch with `No module named
'calevate_shared'`, it was one that did not, and it is queued again by hand.

Then stop:

```sh
sudo systemctl stop calevate-autodeploy.timer calevate-hygiene.timer calevate-backup-health.timer calevate-basebackup.timer
systemctl list-unit-files calevate-dump-offsite.timer >/dev/null && sudo systemctl stop calevate-dump-offsite.timer
sudo bash -c 'cd /home/calevate/actions-runner-calevate && ./svc.sh status && ./svc.sh stop && ./svc.sh uninstall'
sudo systemctl stop pm2-calevate.service; sudo -iu calevate pm2 kill
cd /var/www/calevate && sudo -u calevate docker compose -p calevate -f compose.prod.yml stop
test -f .env.voice && sudo -u calevate docker compose -p calevate-voice -f compose.voice.yml --profile '*' stop
docker ps
pgrep -u calevate -a
```

When `pgrep` prints nothing, the dump. This is the last way back across the rename (see "Going
back"):

```sh
S=$(date +%Y%m%d-%H%M)
sudo -u postgres pg_dump -Fc -d calevate -f /var/backups/calevate/pre-whyb-$S.dump
sudo -u postgres pg_restore -l /var/backups/calevate/pre-whyb-$S.dump | wc -l
```

The `pg_restore` line must print a count well over a thousand.

Run the runner line only if step 1 found a runner, with the folder name it printed. `svc.sh
uninstall` removes only the systemd unit: the registration and the folder stay, and step 10
replaces them.

The call loop's stop lets the calls on it finish, so it can take up to `stop_grace_period` in
`compose.voice.yml`: 1380 seconds (23 minutes) unless `.env` sets `VOICE_STOP_GRACE`. Then:

```sh
docker run --rm -v calevate-voice_recordings-a:/a:ro -v calevate-voice_recordings-b:/b:ro alpine sh -c 'ls -la /a /b'
```

Each should be empty: the loop uploads a call's audio before it exits. Files left there are
recordings that were not uploaded. Leave both volumes as they are (the new loop uses volumes of
its own and clears what it finds in them), tell Claude, and go on; step 12 decides what to do with
them.

`docker ps` and `pgrep` must both show nothing of ours. `stop`, never `down`.

## 4. The database

```sh
sudo -u postgres psql -c "SELECT pid, usename, application_name FROM pg_stat_activity WHERE datname='calevate'"
sudo -u postgres psql -v ON_ERROR_STOP=1 -c "ALTER DATABASE calevate RENAME TO whyb" -c "ALTER ROLE calevate RENAME TO whyb" -c "ALTER ROLE calevate_app RENAME TO whyb_app"
sudo -u postgres psql -c "\l whyb" -c "\du whyb*"
sudo grep -n PGDATABASE /etc/wal-g/walg.json
sudo sed -i 's/"PGDATABASE": *"calevate"/"PGDATABASE": "whyb"/' /etc/wal-g/walg.json && sudo grep -c '"whyb"' /etc/wal-g/walg.json
```

The first command must list no rows. Edit `pg_hba.conf` only if step 1 showed a line naming
`calevate`, then `sudo -u postgres psql -c "SELECT pg_reload_conf()"`. Passwords do not change.

## 5. The account and the folders

```sh
sudo usermod -l whyb -d /home/whyb -m calevate && sudo groupmod -n whyb calevate && id whyb
sudo mv /var/www/calevate /var/www/whyb && sudo ln -s /var/www/whyb /var/www/calevate
sudo install -d -o whyb -g whyb -m 0755 /var/log/whyb
sudo install -d -o whyb -g whyb -m 0750 /var/lib/whyb /var/lib/whyb/nginx-staging /var/lib/whyb/nginx-staging/conf.d /var/lib/whyb/nginx-staging/snippets
sudo install -d -o postgres -g postgres -m 0700 /var/backups/whyb
sudo cp -a /etc/calevate /etc/whyb
sudo install -d -o whyb -g whyb -m 0755 /opt/whyb-python
sudo grep -nE 'calevate|CALEVATE' /home/whyb/.profile
sudo sed -i 's#/opt/calevate-python#/opt/whyb-python#; s/CALEVATE_/WHYB_/g; s#/home/calevate#/home/whyb#g; s#/var/www/calevate#/var/www/whyb#g' /home/whyb/.profile
sudo grep -rn /home/calevate /home/whyb/.ssh/config /home/whyb/.npmrc /home/whyb/.bashrc /var/www/whyb/node_modules/.modules.yaml 2>/dev/null
sudo test -f /var/spool/cron/crontabs/calevate && sudo mv /var/spool/cron/crontabs/calevate /var/spool/cron/crontabs/whyb
sudo crontab -u whyb -l 2>/dev/null | grep -niE 'calevate'
```

`id whyb` must still list `docker`. A file the second `grep` lists in `.ssh` or a dotfile is fixed
with Claude, line by line. If it lists `node_modules/.modules.yaml`, remove the installed packages
(they hold no data and step 9 installs them again):
`sudo rm -rf /var/www/whyb/node_modules /var/www/whyb/apps/web/node_modules`. The link keeps anything that still says `/var/www/calevate`
working until step 12. A crontab line the last command prints is changed with Claude in
`sudo crontab -u whyb -e`, one line at a time.

## 6. The settings files

```sh
sudo -u whyb sed -i -E 's#(postgresql[^@]*//)calevate_app:#\1whyb_app:#; s#(postgresql[^@]*//)calevate:#\1whyb:#; s#(^(ALEMBIC_)?DATABASE_URL=.*)/calevate(\?|$)#\1/whyb\3#' /var/www/whyb/.env
sudo -u whyb sed -i 's/calevate\.tech/whybvoice.com/g; s/^CALEVATE_/WHYB_/' /var/www/whyb/.env /var/www/whyb/apps/web/.env.local
sudo -u whyb grep -niE 'calevate' /var/www/whyb/.env /var/www/whyb/apps/web/.env.local | grep -oE '^[^:]+:[0-9]+:[A-Za-z_]+='
sudo sh -c "grep -niE 'calevate' /etc/whyb/*.env" | grep -oE '^[^:]+:[0-9]+:[A-Za-z_]+='
sudo sh -c "sed -i 's/calevate\.tech/whybvoice.com/g; s/^CALEVATE_/WHYB_/; s#/etc/calevate#/etc/whyb#g; s#/var/www/calevate#/var/www/whyb#g' /etc/whyb/*.env"
sudo sh -c "grep -niE 'calevate' /etc/whyb/*.env" | grep -oE '^[^:]+:[0-9]+:[A-Za-z_]+='
test -f /var/www/whyb/.env.voice && sudo -u whyb sed -i 's/calevate\.tech/whybvoice.com/g' /var/www/whyb/.env.voice
sudo test -f /etc/whyb/rclone.conf && sudo grep -n '^\[' /etc/whyb/rclone.conf && sudo sed -i 's/^\[calevate-offsite\]$/[whyb-offsite]/' /etc/whyb/rclone.conf && sudo grep -n '^\[' /etc/whyb/rclone.conf
```

Then the mail key. The old Resend key may only send from `calevate.tech`, so Umesh puts the
`whyb-vps-prod` key (`MANUAL-TASKS.md` B4) in place of the old one, typing it into the file himself:
`sudo -u whyb nano /var/www/whyb/.env`, the `RESEND_API_KEY=` line. Nobody pastes it anywhere else.
Without this every email after the switch is refused.

The third line may name only the storage bucket: a bucket cannot be renamed, so it keeps its
name. Anything else listed is looked at before going on. The fourth line prints, before the
change, which settings in `/etc/whyb/*.env` mention the old name, and the sixth what is left after
it; the same rule applies. Names that began `CALEVATE_` now begin `WHYB_`: `WHYB_PYTHON` and
`WHYB_ALERT_STATE_DIR` are read under their new names only.

The rclone line prints the section names before and after: the new unit asks for the remote
`whyb-offsite` (`infra/backup/systemd/whyb-dump-offsite.service`). If step 1 printed a different
section name, rename that one instead.

## 7. Redis: copy the data to the new name

```sh
docker volume create whyb_redis-data
docker run --rm -v calevate_redis-data:/from:ro -v whyb_redis-data:/to alpine sh -c 'cp -a /from/. /to/ && ls -la /to'
```

Use the volume name step 1 printed if it differs. The old volume is not touched.

Our own keys start with `calevate:`, and the new release reads `whyb:`: counters, day ledgers, sweep
positions and the records that stop a webhook being handled twice. Rename them in the copy, so none
of that starts again from nothing (a rename keeps each key's expiry; queued jobs carry no prefix).

```sh
docker run -d --name whyb-redis-rename -v whyb_redis-data:/data redis:7.4.11-alpine@sha256:d9436322172a5b482c187bf1f363d3c4fea086fcca6b9c8a94de8f0f39ed3193 redis-server --appendonly yes --maxmemory-policy noeviction && sleep 3
docker exec whyb-redis-rename redis-cli INFO keyspace
docker exec whyb-redis-rename redis-cli EVAL "local n=0 for _,k in ipairs(redis.call('KEYS','calevate:*')) do redis.call('RENAME',k,'whyb:'..string.sub(k,10)) n=n+1 end return n" 0
docker exec whyb-redis-rename redis-cli --scan --pattern 'calevate:*' | wc -l
docker stop whyb-redis-rename && docker rm whyb-redis-rename
```

`INFO keyspace` must list the database step 1 found; for one other than `db0`, add `-n <number>` to
the three `redis-cli` lines after it. The scan must print 0. `--appendonly yes` matters: production
keeps its data in the append-only file, and a Redis started without it would read an older snapshot.

## 8. The code, the root-owned pieces, nginx

```sh
cd /var/www/whyb && sudo -u whyb git pull --ff-only && sudo -u whyb git rev-parse HEAD
sudo -iu whyb bash -lc 'cd /var/www/whyb && uv python install 3.12 && rm -rf .venv && uv sync --frozen --all-packages'
sudo -u postgres /var/www/whyb/.venv/bin/python -c "import whyb_shared; print('ok')"
sudo install -o root -g root -m 0755 infra/privileged/sbin/whyb-nginx-apply infra/privileged/sbin/whyb-predeploy-backup /usr/local/sbin/
sudo visudo -cf infra/privileged/sudoers.d/whyb-deploy && sudo install -o root -g root -m 0440 infra/privileged/sudoers.d/whyb-deploy /etc/sudoers.d/whyb-deploy
sudo visudo -c && sudo -l -U whyb
sudo rm /etc/sudoers.d/calevate-deploy
test -f /etc/nginx/certs/calevate-origin-pull-ca.pem && sudo cp -a /etc/nginx/certs/calevate-origin-pull-ca.pem /etc/nginx/certs/whyb-origin-pull-ca.pem; ls -l /etc/nginx/certs
sudo install -d -m 0700 /root/pre-whyb/conf.d-moved
ls /etc/nginx/conf.d/*calevate*.conf
sudo find /etc/nginx/conf.d -maxdepth 1 -name '*calevate*.conf' ! -name '00-calevate-log-format.conf' -exec mv -t /root/pre-whyb/conf.d-moved/ {} +
sudo grep -rln 'calevate_redacted' /etc/nginx
sudo nginx -t
```

The commit printed must be the one Claude named. Moving the old nginx files out matters: the
installer never removes a file, and two copies would either clash or keep serving the old site.
`00-calevate-log-format.conf` stays for now: it only defines the old log format, which clashes with
nothing, and a file still naming `calevate_redacted` (the `grep` line lists them) needs it for
`nginx -t` to pass. Step 9 moves it once nothing else names it. `nginx -t` must pass here. nginx
goes on serving from memory until the deploy reloads it. `.venv` holds no data and is rebuilt from
the lockfile. The deploy refuses `optional` or `on` without `whyb-origin-pull-ca.pem`, which is why
it is copied here.

## 8a. Cloudflare: the new names reach this server

Claude, in the Cloudflare dashboard:

1. On `calevate.tech`, DNS > Records: note the address the `app` record points at, and whether the
   zone has AAAA records.
2. On `whybvoice.com`, DNS > Records > Add record, once for each of `@`, `www`, `app`, `admin`,
   `api`, `hooks`, `voice`: type A, that address, Proxied (orange cloud). The same with
   type AAAA if `calevate.tech` has them.
3. On `whybvoice.com`, SSL/TLS > Origin Server > Create Certificate: RSA, hostnames
   `whybvoice.com` and `*.whybvoice.com`, 15 years. Claude leaves the page showing the certificate
   and the private key, and never copies, reads out or repeats the key. If such a certificate is
   already on the server (`/etc/ssl/whyb/origin.pem`), skip this and the server commands below
   except the last two lines.
4. If step 1 found origin-pull `optional` or `on`: on `whybvoice.com`, SSL/TLS > Origin Server >
   Authenticated Origin Pulls > On. Without it nginx refuses every request to the new names.
5. If `calevate.tech` has an Access policy, the same on `whybvoice.com`.

Umesh, on the server, pasting each box from that page into the file named, then saving:

```sh
sudo install -d -m 0755 /etc/ssl/whyb /etc/ssl/whyb/live
sudo install -m 0600 /dev/null /etc/ssl/whyb/origin.pem && sudo install -m 0600 /dev/null /etc/ssl/whyb/origin.key
sudo nano /etc/ssl/whyb/origin.pem
sudo nano /etc/ssl/whyb/origin.key
sudo install -m 0600 /etc/ssl/whyb/origin.pem /etc/ssl/whyb/live/fullchain.pem
sudo install -m 0600 /etc/ssl/whyb/origin.key /etc/ssl/whyb/live/privkey.pem
sudo openssl x509 -in /etc/ssl/whyb/live/fullchain.pem -noout -subject -enddate -ext subjectAltName
sudo openssl x509 -in /etc/ssl/whyb/origin.pem -noout -pubkey | sha256sum; sudo openssl pkey -in /etc/ssl/whyb/origin.key -pubout | sha256sum
```

The names must list `whybvoice.com` and `*.whybvoice.com`, and the two sums must match (the key
belongs to the certificate). The live pair is the same certificate under the names nginx reads
(D-1037). Step 11's checks prove the records and the certificate together.

## 9. Deploy

`<mode>` is the origin-pull mode step 1 found (`off`, `optional` or `on`). Never leave it out: unset
renders `off` over a live `on`.

```sh
sudo -iu whyb bash -lc 'cd /var/www/whyb && export ROOT_DOMAIN=whybvoice.com TLS_LIVE_DIR=/etc/ssl/whyb/live ORIGIN_CERT_PATH=/etc/ssl/whyb/origin.pem ORIGIN_KEY_PATH=/etc/ssl/whyb/origin.key CF_ORIGIN_PULL=<mode> && scripts/vps-deploy.sh --dry-run --all'
sudo -iu whyb bash -lc 'cd /var/www/whyb && export ROOT_DOMAIN=whybvoice.com TLS_LIVE_DIR=/etc/ssl/whyb/live ORIGIN_CERT_PATH=/etc/ssl/whyb/origin.pem ORIGIN_KEY_PATH=/etc/ssl/whyb/origin.key CF_ORIGIN_PULL=<mode> && scripts/vps-deploy.sh --all --no-pull --expected-sha <sha>'
docker ps --format '{{.Names}} {{.Status}}'
sudo -iu whyb bash -lc 'pm2 ls && pm2 save'
sudo env PATH=$PATH:/opt/node22/bin pm2 startup systemd -u whyb --hp /home/whyb
sudo systemctl disable pm2-calevate.service
```

`--all` includes the call loop only where `.env.voice` is in place; then add `voice-worker` to the
hosts to check in step 11 (`https://voice.whybvoice.com/healthz`). If the deploy stops with `sudo
install` lines for nginx, run them, then `sudo nginx -t && sudo systemctl reload nginx`, then the
deploy line again. Every container must be named `whyb-*`.

Then the old log format:

```sh
sudo grep -rln 'calevate_redacted' /etc/nginx/conf.d /etc/nginx/snippets /etc/nginx/nginx.conf
sudo mv /etc/nginx/conf.d/00-calevate-log-format.conf /root/pre-whyb/conf.d-moved/ && sudo nginx -t && sudo systemctl reload nginx
```

Run the second line only when the first names no file but `00-calevate-log-format.conf` itself.
Any other file it names is shown to Claude first.

## 10. Timers, backups and the deployer

The old drop-in folders first, printed before they are copied:

```sh
cd /etc/systemd/system && for d in $(ls -d calevate-*.d 2>/dev/null); do echo "$d -> whyb-${d#calevate-}"; done
cd /etc/systemd/system && for d in $(ls -d calevate-*.d 2>/dev/null); do n=whyb-${d#calevate-}; sudo cp -a "$d" "$n" && sudo sed -i 's/CALEVATE_/WHYB_/g; s#/etc/calevate#/etc/whyb#g; s#/var/www/calevate#/var/www/whyb#g; s/calevate-\(basebackup\|backup-health\|dump-offsite\)\.timer/whyb-\1.timer/g; s/calevate-offsite:/whyb-offsite:/g' "$n"/*.conf; done
sudo grep -rniE 'calevate' /etc/systemd/system/whyb-*.d 2>/dev/null
```

The last line must print nothing. Then the units:

```sh
cd /var/www/whyb
sudo install -o root -g root -m 0644 infra/backup/systemd/whyb-backup-alert@.service infra/backup/systemd/whyb-basebackup.* infra/backup/systemd/whyb-backup-health.* infra/hygiene/systemd/whyb-hygiene.* infra/autodeploy/systemd/whyb-autodeploy.* /etc/systemd/system/
sudo ls -A /var/lib/postgresql | grep '^\.calevate-'
for f in $(sudo ls -A /var/lib/postgresql | grep '^\.calevate-'); do sudo cp -a /var/lib/postgresql/$f /var/lib/postgresql/$(echo $f | sed 's/calevate/whyb/'); done
sudo systemctl daemon-reload
sudo systemctl enable --now whyb-basebackup.timer whyb-backup-health.timer whyb-hygiene.timer
sudo systemctl start whyb-basebackup.service && sudo systemctl start whyb-backup-health.service
sudo journalctl -u whyb-basebackup.service -u whyb-backup-health.service -n 25 --no-pager
sudo systemctl start 'whyb-backup-alert@test.service'
```

Wanted: "backup health checks passed" and the test alert email in the inbox. `cp -a` because
`.calevate-alert-state` is a folder.

If step 1 found `calevate-dump-offsite`, the offsite copy. `<bucket>` is the part after the colon of
the `OFFSITE_REMOTE` step 1 printed; it keeps its name, so the new unit is told it:

```sh
sudo install -o root -g root -m 0644 infra/backup/systemd/whyb-dump-offsite.* /etc/systemd/system/
sudo install -d -m 0755 /etc/systemd/system/whyb-dump-offsite.service.d
printf '[Service]\nEnvironment=OFFSITE_REMOTE=whyb-offsite:%s\n' '<bucket>' | sudo tee /etc/systemd/system/whyb-dump-offsite.service.d/bucket.conf
sudo systemctl daemon-reload && systemctl show whyb-dump-offsite.service -p Environment --no-pager
sudo systemctl enable --now whyb-dump-offsite.timer && sudo systemctl start whyb-dump-offsite.service
sudo journalctl -u whyb-dump-offsite.service -n 25 --no-pager
```

Skip the `bucket.conf` lines if a drop-in copied above already sets `OFFSITE_REMOTE`.

Then the old units go (all of them are in `/root/pre-whyb/systemd`):

```sh
systemctl list-unit-files 'calevate-*' --no-legend; ls -d /etc/systemd/system/calevate-*.d 2>/dev/null
sudo systemctl disable $(systemctl list-unit-files 'calevate-*.timer' --no-legend | awk '{print $1}')
sudo rm /etc/systemd/system/calevate-*.service /etc/systemd/system/calevate-*.timer && sudo rm -rf /etc/systemd/system/calevate-*.d && sudo systemctl daemon-reload
systemctl list-timers 'whyb-*' 'calevate-*' --all
```

Wanted: only `whyb-*` timers in the last list.

**The deployer: exactly one, never both.**

If step 1 found a runner, register it again under the new name (DEPLOYMENT §3a). Umesh: GitHub,
the repository, Settings > Actions > Runners > New self-hosted runner > Linux, x64. Keep that page
open: it shows the download address and a token that lasts one hour. Then:

```sh
sudo -iu whyb bash -lc 'mkdir -p ~/actions-runner-whyb && cd ~/actions-runner-whyb && curl -o runner.tar.gz -L <download address from the page> && tar xzf runner.tar.gz && rm runner.tar.gz'
sudo -iu whyb bash -lc 'cd ~/actions-runner-whyb && ./config.sh --url <the https://github.com/... address shown on the page> --token <token from the page> --name whyb-vps --labels self-hosted,whyb-vps --unattended --replace'
sudo bash -c 'cd /home/whyb/actions-runner-whyb && ./svc.sh install whyb && ./svc.sh start && ./svc.sh status'
systemctl is-enabled actions.runner.*.service
```

`svc.sh status` must say active (running) and the last line `enabled`. The folder must be
`~/actions-runner-whyb`: the daily hygiene job cleans that one. Then in GitHub, in this order:

1. Settings > Actions > Runners: `whyb-vps` is Idle, with the label `whyb-vps`. The old runner
   shows Offline: open it > Remove, and copy the token the page shows; Umesh runs
   `sudo -iu whyb bash -lc 'cd ~/actions-runner-calevate && ./config.sh remove --token <token>'`.
2. Settings > Secrets and variables > Actions > Secrets tab > `VPS_CLIENT_PATH` > pencil >
   `/var/www/whyb` > Update secret.
3. Variables tab, each by its pencil: `ROOT_DOMAIN` `whybvoice.com`; `TLS_LIVE_DIR`
   `/etc/ssl/whyb/live`; `ORIGIN_CERT_PATH` `/etc/ssl/whyb/origin.pem`; `ORIGIN_KEY_PATH`
   `/etc/ssl/whyb/origin.key`; `CF_ORIGIN_PULL` the mode step 1 found (left unset if it was unset
   and the mode is `off`).
4. Last, `VPS_DEPLOY_ENABLED` `true`.

The pull timer stays off on this path, and its pause file can stay.

If step 1 found no runner, resume the pull timer instead:

```sh
sudo install -d -m 0755 /etc/systemd/system/whyb-autodeploy.service.d
printf '[Service]\nEnvironment=CF_ORIGIN_PULL=%s\n' '<the mode step 1 found>' | sudo tee /etc/systemd/system/whyb-autodeploy.service.d/origin-pull.conf
sudo systemctl daemon-reload && systemctl show whyb-autodeploy.service -p Environment --no-pager
sudo rm -f /var/www/whyb/.deploy-state/autodeploy.paused && sudo systemctl enable --now whyb-autodeploy.timer
```

Skip the first three lines if the mode is `off`, or if a drop-in copied above already sets
`CF_ORIGIN_PULL`: the deploy reads `off` when nothing says otherwise.

## 11. Check

```sh
for h in "" www. app. admin.; do curl -s -o /dev/null -w "https://${h}whybvoice.com %{http_code}\n" https://${h}whybvoice.com/; done
curl -s https://api.whybvoice.com/healthz/ready; echo; curl -s https://hooks.whybvoice.com/healthz/ready
sudo ss -tlnp | grep -v 127.0.0.1
sudo -u postgres psql -d whyb -c "SELECT version_num FROM alembic_version" -c "SELECT count(*) FROM pg_proc WHERE proname LIKE 'calevate%'"
```

The count must be 0. A 52x answer from Cloudflare means step 8a is not right yet (a record, the
certificate or origin pulls), and that is settled before anything on the host is suspected.

## 11a. The old addresses keep arriving

Lead-source addresses clients pasted into forms and portals, Meta lead-ad subscriptions, and
Razorpay, KYC, Bolna and Plivo callbacks, and public-API integrations still name `calevate.tech`.
A redirect does not carry a POST, so a Worker on the old zone forwards them unchanged
(`infra/cloudflare/legacy-hooks-worker.js`). The same Worker answers the old consoles' `sw.js` with
one that switches off old phone-alert subscriptions, so nobody gets every alert twice.

Claude, in the Cloudflare dashboard: Workers & Pages > Create > Worker, named `legacy-hooks`, with
that file as its code > Deploy. Then on `calevate.tech`: Workers Routes > Add route, five times,
each to `legacy-hooks`: `hooks.calevate.tech/*`, `api.calevate.tech/hooks/*`,
`api.calevate.tech/api/v1/*`, `app.calevate.tech/sw.js` and `admin.calevate.tech/sw.js`.

```sh
curl -s -o /dev/null -w '%{http_code} %{content_type}\n' -X POST -H 'Content-Type: application/json' -d '{}' https://api.calevate.tech/hooks/v1/ingest/00000000-0000-7000-8000-000000000000
curl -s https://hooks.calevate.tech/healthz/ready; echo
curl -s https://app.calevate.tech/sw.js | head -3
```

Wanted: `application/problem+json` on the first line (our own answer about an unknown lead
source), not an HTML page from Cloudflare, and the second the same as `hooks.whybvoice.com` gave in
step 11, and the third the start of the small worker that unsubscribes. The browser redirect for
the rest of the old domain (`MANUAL-TASKS.md` E1) leaves these five routes out.

Mail filters: alert emails now start `[whyb/` and `[WHYB Voice` instead of `[calevate/`. Change any
Gmail filter that sorts them.

## 11b. Stored settings, then Plivo

```sh
sudo -u postgres psql -d whyb -c "SELECT key, value FROM platform_settings WHERE value::text ILIKE '%calevate%' ORDER BY key" | sudo tee /root/pre-whyb/settings-before.txt
```

Every key listed is changed in the admin console (Ops > Config) before anyone is told the new
address; `MANUAL-TASKS.md` D3 says to what. The ones known to hold the old name:
`webhook_base_url`, `engine_actions_base_url` (in-call actions stop working while it names the old
host), `alerts_email`, `vapid_subject`, `gst_supplier_legal_name` and `gst_supplier_address` (the
supplier on every invoice), `notifications_from`, `notifications_reply_to`, the four `sender_*`
(cleared, not changed), `google_oauth_redirect_uri`, `google_signin_redirect_uri`,
`zoho_oauth_redirect_uri`, `hubspot_oauth_redirect_uri` and `voice_worker_stream_url`. The
`whatsapp_template_*` rows B9 pinned stay as they are. Run the query again afterwards: it lists
only those.

**No client can be called until the two below are done**, because Plivo still sends every call to
the old address.

1. Admin console: "Webhook base URL" is `https://hooks.whybvoice.com`, "In-call actions base URL"
   is `https://api.whybvoice.com`, and in Ops > Switch engine > Set up, "Address of our call loop"
   is `wss://voice.whybvoice.com`. Press **Check now**.

   Saving either base URL republishes every live agent (`agents/live_apply`): those on the
   selected engine, and those on every other engine whose key is in the console and that is not
   marked closed (`engine.engines_holding_credentials`). Bolna agents are covered while the Bolna
   key is installed. Ops shows the run and any agent it could not update; republish those by hand.
2. Tell Plivo the new address, for our account and every client's:

```sh
sudo -iu whyb bash -lc 'cd /var/www/whyb && docker compose -p whyb -f compose.prod.yml exec -T workers python -m scripts.refresh_plivo_addresses'
```

Wanted: a count of one for our account plus one for each client that has a number. Then one real
call in and one out, and the rest of D4 to D6.

Number-paper applications filed with Plivo before the switch keep their status address on the old
host: Plivo takes it only at first filing (`engine/number_papers._plivo_callback`). Those reports
reach the Worker of step 11a, but Plivo signs the full address, so the new host may refuse them.
Nothing is lost either way: the quarter-hourly check reads every open application's status itself.

## Going back

Going back means the old names everywhere, because the old release knows nothing else, and it loses
no data. In this order:

1. Stop new deploys: `sudo -u whyb touch /var/www/whyb/.deploy-state/autodeploy.paused`, and Umesh
   sets `VPS_DEPLOY_ENABLED` to `false` in GitHub (step 0's click path). Then Claude, from the PC,
   puts `production` back on the old commit (`git push --force-with-lease origin <live-sha>:production`,
   the commit in `/root/pre-whyb/live-sha`), so no deployer can bring the rename back.
2. If step 11b was started, put every setting listed in `/root/pre-whyb/settings-before.txt` back
   to the value shown there (the cleared senders too), then run the Plivo command again, while the
   new release is still up.
3. Claude removes the Worker routes of step 11a on `calevate.tech`.
4. Stop everything under the new names, printed first:

```sh
systemctl list-unit-files 'whyb-*' 'pm2-whyb*' 'actions.runner.*' --no-legend
sudo systemctl disable --now $(systemctl list-unit-files 'whyb-*.timer' 'pm2-whyb.service' --no-legend | awk '{print $1}')
test -d /home/whyb/actions-runner-whyb && sudo bash -c 'cd /home/whyb/actions-runner-whyb && ./svc.sh stop && ./svc.sh uninstall'
sudo -iu whyb pm2 kill
cd /var/www/whyb && sudo -u whyb docker compose -p whyb -f compose.prod.yml stop
test -f .env.voice && sudo -u whyb docker compose -p whyb-voice -f compose.voice.yml --profile '*' stop
docker ps; pgrep -u whyb -a
```

5. Undo the migrations while the new image is still here, down to the value step 2 recorded, then
   the database names. The second command runs only if the first line printed two different
   values (step 9 migrated); if they are the same, skip it. If step 4 never ran, skip this whole
   step: the database still has its old name.

```sh
sudo cat /root/pre-whyb/alembic-head; sudo -u postgres psql -d whyb -Atc "SELECT version_num FROM alembic_version"
cd /var/www/whyb && sudo -u whyb env WHYB_IMAGE_TAG="$(sudo -u whyb git rev-parse HEAD | cut -c1-12)" docker compose -p whyb -f compose.prod.yml run --rm --no-deps --no-build --entrypoint alembic migrate downgrade "$(sudo cat /root/pre-whyb/alembic-head)"
sudo -u postgres psql -v ON_ERROR_STOP=1 -c "ALTER DATABASE whyb RENAME TO calevate" -c "ALTER ROLE whyb RENAME TO calevate" -c "ALTER ROLE whyb_app RENAME TO calevate_app"
sudo sed -i 's/"PGDATABASE": *"whyb"/"PGDATABASE": "calevate"/' /etc/wal-g/walg.json && sudo grep -n PGDATABASE /etc/wal-g/walg.json
```

6. Redis back to the old volume, keeping a copy of what that volume held, then the keys back to
   `calevate:` (step 7 the other way; `-n <number>` as there). Only if the new release ran:

```sh
docker ps -a --format '{{.Names}}' | grep -x whyb-redis-1 && echo "the new release ran: do this step" || echo "the new release never started: skip this step"
```

   If it never started, the old volume still holds everything and nothing below is run:

```sh
docker volume create calevate_redis-pre-back
docker run --rm -v calevate_redis-data:/from:ro -v calevate_redis-pre-back:/to alpine sh -c 'cp -a /from/. /to/ && ls -la /to'
docker run --rm -v whyb_redis-data:/from:ro -v calevate_redis-data:/to alpine sh -c 'find /to -mindepth 1 -delete && cp -a /from/. /to/ && ls -la /to'
docker run -d --name calevate-redis-rename -v calevate_redis-data:/data redis:7.4.11-alpine@sha256:d9436322172a5b482c187bf1f363d3c4fea086fcca6b9c8a94de8f0f39ed3193 redis-server --appendonly yes --maxmemory-policy noeviction && sleep 3
docker exec calevate-redis-rename redis-cli EVAL "local n=0 for _,k in ipairs(redis.call('KEYS','whyb:*')) do redis.call('RENAME',k,'calevate:'..string.sub(k,6)) n=n+1 end return n" 0
docker exec calevate-redis-rename redis-cli --scan --pattern 'whyb:*' | wc -l
docker stop calevate-redis-rename && docker rm calevate-redis-rename
```

   The scan must print 0.

7. The account and the folders back, the link removed first:

```sh
ls -ld /var/www/calevate /var/www/whyb
test -L /var/www/calevate && sudo rm /var/www/calevate
sudo mv /var/www/whyb /var/www/calevate
sudo usermod -l calevate -d /home/calevate -m whyb && sudo groupmod -n calevate whyb && id calevate
sudo test -f /var/spool/cron/crontabs/whyb && sudo mv /var/spool/cron/crontabs/whyb /var/spool/cron/crontabs/calevate
sudo cp -a /root/pre-whyb/profile /home/calevate/.profile
```

8. The files back from `/root/pre-whyb`: `app.env` to `/var/www/calevate/.env`, `web.env.local` to
   `apps/web/.env.local`, `voice.env` to `.env.voice` if it exists, `sudoers.d/calevate-deploy`,
   the files in `conf.d-moved` back to `/etc/nginx/conf.d` (and the `whyb-*.conf` there moved out),
   and the `calevate-*` units and `*.d` folders from `/root/pre-whyb/systemd`. Claude gives each
   `cp -a` line after reading `sudo ls -la /root/pre-whyb /root/pre-whyb/systemd`.
9. The old code and its Python packages, so the backup relay imports `calevate_shared` again:

```sh
cd /var/www/calevate && sudo -u calevate git status --short && sudo -u calevate git fetch origin production && sudo -u calevate git reset --hard "$(sudo cat /root/pre-whyb/live-sha)" && sudo -u calevate git rev-parse HEAD
sudo -iu calevate bash -lc 'cd /var/www/calevate && rm -rf .venv && uv sync --frozen --all-packages'
sudo -u postgres /var/www/calevate/.venv/bin/python -c "import calevate_shared; print('ok')"
```

   `git status` must list only untracked files; the reset does not touch them (`.env` among them).

10. Deploy the old commit with the old values step 1 recorded (`ROOT_DOMAIN=calevate.tech`, the
    `/etc/ssl/calevate` paths, the same `CF_ORIGIN_PULL`), as in step 9 with
    `--expected-sha <live-sha>`. Then `sudo systemctl daemon-reload`, `sudo systemctl enable
    pm2-calevate.service`, `sudo crontab -u calevate /root/pre-whyb/crontab`, and `sudo systemctl
    enable --now` each `calevate-*` timer step 1 listed. Last, if the pull timer was the deployer:
    `sudo -u calevate rm -f /var/www/calevate/.deploy-state/autodeploy.paused`.
    If a runner deployed before, it is registered again as DEPLOYMENT §3a on the old commit says
    (folder `actions-runner-calevate`, label `calevate-vps`) and the old GitHub values are put back;
    until then deploys are by hand.

The step 3 dump is for the case where even that fails; restoring it loses what was written since
step 3, so the checks here come before anyone is told the new address.

## 12. A week later, if all is quiet

Look at each before removing it: the `/var/www/calevate` link, `/etc/calevate`,
`/opt/calevate-python`, `/etc/nginx/snippets/calevate-*`, `/etc/nginx/certs/calevate-origin-pull-ca.pem`,
old `calevate/app` images, the `calevate_redis-data` volume, `/home/whyb/actions-runner-calevate`.
If step 3 found files in the `calevate-voice_recordings-a` or `-b` volume, Claude reads which calls
they belong to and whether those calls have a recording, before either volume is removed.
Keep `/var/backups/calevate` and `/root/pre-whyb`. The Worker of step 11a stays for as long as
`calevate.tech` is renewed (`MANUAL-TASKS.md` A3).

## Record of the 18 Dec 2026 run

The switch was made on 18 Dec 2026, before any client was live. Read this before touching the host:
it is the state the steps above left, and where the run did not follow them.

**Live:** commit `84416235b` on `main` and `production`, image `whyb/app`, database `whyb` at
`d1f7b3e95a20`. The host runs as user `whyb` from `/var/www/whyb` (`/var/www/calevate` is a link to
it until step 12); containers `whyb-*`, the web app under pm2 as `whyb-web` (`pm2-whyb.service`),
timers `whyb-*` only, Redis volume `whyb_redis-data`. From outside: `whybvoice.com` 200, `www` 301,
`app` and `admin` 302 to sign-in, `api.whybvoice.com/healthz` 200. `/healthz/ready` answers 503
until the call-loop keys under "Still open" are in.

### Where the run differed from the steps

- **Step 0.** The release that drops the retired engine's tables (migration `b09d73b61bbc`) was
  NOT shipped first. Nothing was live, so ThinnestAI was switched off outright instead: `.env` has
  `ENGINE=pipecat` and no `THINNEST_API_KEY`, and the platform setting `closed_engines` is
  `thinnest`. That release still has to be put on top of the rename: its migration re-pointed at
  `d1f7b3e95a20`, the full suite and the ratchet run, then deployed. B9 (our WhatsApp templates)
  was not done: it waits on the WhatsApp number being added to the Meta app.
- **Step 5.** After the account rename the links in `/home/whyb/.local/bin` still pointed into
  `/home/calevate`, so `uv` was "not found". `uv`, `uvx`, `pc` and `pipecat` were re-pointed into
  `/home/whyb`, `python3.12` at `/opt/whyb-python`, and `.venv` was rebuilt (Python 3.12.14).
  `~/.ssh/config` now names `/home/whyb/.ssh/id_whyb_deploy`; the key files were renamed to match.
- **Step 6.** `/etc/whyb/alerts.env` kept the old Resend key, which may only send from
  `calevate.tech`, and every alarm mail failed with `email_sender_rejected`. Its `RESEND_API_KEY`
  line was copied from `/var/www/whyb/.env`. Check: both files give the same key fingerprint, and
  a test alert arrived as "WHYB Voice Ops [whyb/prod/api]". **Whenever the Resend key changes,
  change it in both files.**
- **Step 8a.** On `whybvoice.com`: proxied A records for `@`, `www`, `app`, `admin`, `api`, `hooks`
  and `voice`, all to the server. SSL Full (strict). The rule "Machine traffic - never challenge"
  covers `hooks.` and `voice.`, and not yet `api.`'s `/v1/worker/` and `/hooks/v1/`, which the old
  zone's plan had: the call loop on Pipecat Cloud asks the first about every call. The whole expression
  to put there is in `founder-go-live.md`, step 8a. On `calevate.tech` a proxied `voice` record was added and the same
  rule there covers `voice.calevate.tech`.
- **Step 9.** The first deploy stopped at the 13 `sudo install` lines for nginx. They were run by
  hand, `nginx -t` passed, and the second deploy finished.
- **Step 10.** The GitHub runner is `whyb-vps` (label `whyb-vps`, folder
  `/home/whyb/actions-runner-whyb`). Its registration token came from
  `gh api -X POST repos/bb3agency/whyb-voice/actions/runners/registration-token --jq .token`
  rather than the web page. The old runner `calevate-vps` was deleted from GitHub. GitHub
  variables: `ROOT_DOMAIN=whybvoice.com`, `TLS_LIVE_DIR=/etc/ssl/whyb/live`,
  `ORIGIN_CERT_PATH=/etc/ssl/whyb/origin.pem`, `ORIGIN_KEY_PATH=/etc/ssl/whyb/origin.key`,
  `VPS_DEPLOY_ENABLED=true`; secret `VPS_CLIENT_PATH=/var/www/whyb`. A push to `production`
  deploys again. The final dump is `/var/backups/whyb/pre-whyb-*.dump`; base backup and backup
  health ran green under the `whyb-*` units.
- **Step 11a.** Worker `legacy-hooks` (the file in `infra/cloudflare/`, pasted as is) with the five
  routes the step names. Then E1, the browser redirect on `calevate.tech`: Rules > Redirect Rules,
  rule `old-domain-to-whybvoice`, dynamic, 301, query string kept by the target itself:

  ```
  (http.host in {"calevate.tech" "www.calevate.tech" "app.calevate.tech" "admin.calevate.tech" "api.calevate.tech"}
   and not starts_with(http.request.uri.path, "/hooks/")
   and not starts_with(http.request.uri.path, "/api/v1/")
   and http.request.uri.path ne "/sw.js")
  target: wildcard_replace(http.request.full_uri, "http*://*calevate.tech/*", "https://${2}whybvoice.com/${3}")
  ```

  Checked: `calevate.tech/pricing?x=1` goes to `whybvoice.com/pricing?x=1`; `www`, `app`, `admin`
  and `api` each go to the same host on `whybvoice.com`; a POST to `api.calevate.tech/hooks/...`
  still gets our own `application/problem+json`; `sw.js` serves the unsubscribing worker.
- **Step 11b.** Changed in the admin console by Claude: Webhook base URL
  (`https://hooks.whybvoice.com`), In-call actions base URL (`https://api.whybvoice.com`), the
  Google OAuth and sign-in return addresses, the Zoho and HubSpot return addresses
  (`https://app.whybvoice.com/oauth/callback/zoho` and `/hubspot`), Zoho and HubSpot client IDs,
  Meta app ID `2421617778451023`, Embedded Signup configuration `3363034750548253`, Phone alerts
  contact `mailto:support@whybvoice.com`, Supplier legal name `WHYB Voice`, and (Ops > Switch
  engine > our own call loop) Address of our call loop `wss://voice.whybvoice.com`. The senders
  were already `support@whybvoice.com`. Left on purpose: Operator alert email
  (calevate.voice@gmail.com is the inbox that reads alerts; `founder@whybvoice.com` forwards there
  if a whybvoice address is wanted) and the two storage buckets (`calevate-call-recordings`,
  `calevate-pip-uploads`; E8). `refresh_plivo_addresses` was not run: no account has a number yet.

### Still open

- Supplier registered address: unset. The Udyam address is a home address; it waits on a business
  address (D-532).
- Secrets the founder types in Ops > Config > Credentials and keys: `zoho_oauth_client_secret`,
  `hubspot_oauth_client_secret`, `meta_app_secret`, `whatsapp_webhook_verify_token` (the same
  value goes into the Meta app's webhook). Until then the Zoho, HubSpot and WhatsApp connect
  buttons say the service is not available.
- Call-loop keys (Ops > Switch engine > our own call loop): Plivo Auth ID and Auth Token (after the
  Plivo KYC, C1), Sarvam voice key, Gemini key, the voice worker token, the per-minute price and
  the Clear voices. `/healthz/ready` stays 503 until they are in.
- D4 callbacks held by others (Razorpay, Meta WhatsApp, Plivo). The step 11a Worker carries them
  until then.
- `scripts.refresh_plivo_addresses` (step 11b, item 2), with the call-loop keys in: Plivo signs the
  full address, so an application still naming `calevate.tech` may be refused at the new host.
- The retired-engine drop release, re-chained onto `d1f7b3e95a20` (Step 0 above).
- Step 12, after a quiet week: the leftovers listed there and the old runner folder; keep
  `/root/pre-whyb`. Leave `.deploy-state/autodeploy.paused` in place: it stops only the
  pull timer (`scripts/deploy/auto-deploy.sh`), and the runner is the deployer now.

### 19 Dec 2026: five minutes of 526 on the first deploy after the switch

GitHub keeps variables and secrets in two places, and the `production` environment's beat the
repository's. Step 10 changed the repository's only, so the 09:24 deploy rendered nginx for
`calevate.tech` with `/etc/ssl/calevate` and Cloudflare answered 526 on every page until 09:29.
The environment's `ROOT_DOMAIN`, `TLS_LIVE_DIR`, `ORIGIN_CERT_PATH`, `ORIGIN_KEY_PATH` and the secret
`VPS_CLIENT_PATH` now hold the new values, and `vps-deploy.sh` refuses a `ROOT_DOMAIN` the web is
not built for (`assert_site_domain`).
