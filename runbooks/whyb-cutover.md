# Moving the production host to the WHYB Voice names (D-1127)

One sitting, about an hour, calls and dashboards down for most of it. Umesh runs the commands
as `d_user`; Claude reads each output before the next block. **Stop at the first thing that
does not match** and paste it. Nothing here deletes data: old folders, the old Redis volume
and the old dumps stay until step 12.

The host facts below come from this repository and from what was pasted on 28-29 Oct 2026.
Step 1 checks them. Anything that differs is settled there, before the first change.

## 0. Before the day

- [ ] 0.12.0 and the release that drops the retired engine's tables are live and settled.
- [ ] `whybvoice.com` is Active in Cloudflare, with its origin certificate and key on the host as
      `/etc/ssl/whyb/origin.pem` and `/etc/ssl/whyb/origin.key`, and the same pair as
      `/etc/ssl/whyb/live/fullchain.pem` and `privkey.pem` (D-1037). Check it names every host:
      `sudo openssl x509 -in /etc/ssl/whyb/origin.pem -noout -ext subjectAltName`.
- [ ] Resend shows `whybvoice.com` as Verified, or every email stops at the switch.
- [ ] The Udyam certificate shows WHYB Voice, its values are in
      `apps/web/src/lib/legal/placeholders.ts`, and `ENTITY_REGISTRATION_CONFIRMED` is `true`.
      The web build refuses otherwise.
- [ ] No client number is on the healer's hold (Ops shows no forwarded agents): a held number rings
      out through an address on the old domain.
- [ ] **The automatic deploy is paused BEFORE the rename is pushed to `production`:**

```sh
sudo -u calevate touch /var/www/calevate/.deploy-state/autodeploy.paused
systemctl list-unit-files 'actions.runner.*' 'calevate-autodeploy*'
```

If an Actions runner is listed too, set the GitHub variable `VPS_DEPLOY_ENABLED` to `false`.
Should a push reach the host anyway, the migration refuses while the old database role exists,
so nothing is swapped.

## 1. Look, change nothing

```sh
id calevate; ls -la /var/www /etc/calevate /etc/ssl/calevate /opt /var/backups /var/lib/calevate /var/log/calevate
systemctl list-unit-files 'calevate-*' 'pm2-*' 'actions.runner.*'
sudo -iu calevate pm2 ls
ls -l /etc/nginx/conf.d /etc/nginx/snippets /etc/nginx/certs /etc/sudoers.d /usr/local/sbin
docker ps -a --format '{{.Names}}  {{.Image}}  {{.Label "com.docker.compose.project"}}'; docker volume ls
sudo -u postgres psql -c "SELECT rolname, left(rolpassword,13) AS kind FROM pg_authid WHERE rolname LIKE 'calevate%'" -c "\l"
sudo grep -v '^\s*#' /etc/postgresql/16/main/pg_hba.conf | grep -v '^\s*$'
sudo grep -rln calevate /etc/systemd /etc/cron* /etc/logrotate.d /etc/environment /etc/postgresql /etc/wal-g /home/calevate/.profile 2>/dev/null
sudo -u calevate grep -oE '^[A-Z_]+=' /var/www/calevate/.env | sort; sudo -u calevate grep -nE 'calevate' /var/www/calevate/.env | grep -oE '^[0-9]+:[A-Z_]+='
```

The last line prints only the NAMES of the settings that mention the old name, never a value.
`kind` must read `SCRAM-SHA-256` for both roles: PostgreSQL clears an `md5` password when a role
is renamed, so one of those needs its password set again in step 4.

## 2. Back up, and prove the backup

```sh
S=$(date +%Y%m%d-%H%M)
sudo install -d -m 0700 /root/pre-whyb
sudo -u postgres pg_dump -Fc -d calevate -f /var/backups/calevate/pre-whyb-$S.dump
sudo -u postgres pg_restore -l /var/backups/calevate/pre-whyb-$S.dump | wc -l
sudo cp -a /etc/nginx /etc/sudoers.d /etc/calevate /etc/wal-g /usr/local/sbin /root/pre-whyb/
sudo cp -a /etc/systemd/system /root/pre-whyb/systemd
sudo cp -a /var/www/calevate/.env /root/pre-whyb/app.env
sudo cp -a /var/www/calevate/apps/web/.env.local /root/pre-whyb/web.env.local
test -f /var/www/calevate/.env.voice && sudo cp -a /var/www/calevate/.env.voice /root/pre-whyb/voice.env
sudo -u calevate cat /var/www/calevate/.deploy-state/deployed-sha | sudo tee /root/pre-whyb/live-sha
```

The second `pg_dump` line must print a count well over a thousand. This dump is the only way
back across the rename (step 11).

## 3. Stop everything that uses the old names

```sh
sudo systemctl stop calevate-autodeploy.timer calevate-hygiene.timer calevate-backup-health.timer calevate-basebackup.timer
sudo -iu calevate pm2 kill
cd /var/www/calevate && sudo -u calevate docker compose -p calevate -f compose.prod.yml stop
test -f .env.voice && sudo -u calevate docker compose -p calevate-voice -f compose.voice.yml --profile '*' stop
docker ps
pgrep -u calevate -a
```

`docker ps` and `pgrep` must both show nothing of ours. `stop`, never `down`.

## 4. The database

```sh
sudo -u postgres psql -c "SELECT pid, usename, application_name FROM pg_stat_activity WHERE datname='calevate'"
sudo -u postgres psql -v ON_ERROR_STOP=1 -c "ALTER DATABASE calevate RENAME TO whyb" -c "ALTER ROLE calevate RENAME TO whyb" -c "ALTER ROLE calevate_app RENAME TO whyb_app"
sudo -u postgres psql -c "\l whyb" -c "\du whyb*"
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
sudo sed -i 's#/opt/calevate-python#/opt/whyb-python#' /home/whyb/.profile
```

`id whyb` must still list `docker`. The link keeps anything that still says `/var/www/calevate`
working until step 12.

## 6. The settings files

```sh
sudo -u whyb sed -i -E 's#(postgresql[^@]*//)calevate_app:#\1whyb_app:#; s#(postgresql[^@]*//)calevate:#\1whyb:#; s#(^(ALEMBIC_)?DATABASE_URL=.*)/calevate(\?|$)#\1/whyb\3#' /var/www/whyb/.env
sudo -u whyb sed -i 's/calevate\.tech/whybvoice.com/g' /var/www/whyb/.env /var/www/whyb/apps/web/.env.local
sudo -u whyb grep -nE 'calevate' /var/www/whyb/.env /var/www/whyb/apps/web/.env.local | grep -oE '^[^:]+:[0-9]+:[A-Z_]+='
sudo sed -i 's/calevate\.tech/whybvoice.com/g' /etc/whyb/alerts.env
test -f /var/www/whyb/.env.voice && sudo -u whyb sed -i 's/calevate\.tech/whybvoice.com/g' /var/www/whyb/.env.voice
```

The third line may name only the storage bucket: a bucket cannot be renamed, so it keeps its
name. Anything else listed is looked at before going on.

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

`INFO keyspace` must list the databases step 1's `REDIS_URL` uses; for one other than `db0`, add
`-n <number>` to the three `redis-cli` lines after it. The scan must print 0. `--appendonly yes` matters: production keeps
its data in the append-only file, and a Redis started without it would read an older snapshot.

## 8. The code, the root-owned pieces, nginx

```sh
cd /var/www/whyb && sudo -u whyb git pull --ff-only && sudo -u whyb git rev-parse HEAD
sudo -iu whyb bash -lc 'cd /var/www/whyb && uv python install 3.12 && rm -rf .venv && uv sync --frozen --all-packages'
sudo -u postgres /var/www/whyb/.venv/bin/python -c "import whyb_shared; print('ok')"
sudo install -o root -g root -m 0755 infra/privileged/sbin/whyb-nginx-apply infra/privileged/sbin/whyb-predeploy-backup /usr/local/sbin/
sudo install -o root -g root -m 0440 infra/privileged/sudoers.d/whyb-deploy /etc/sudoers.d/whyb-deploy
sudo visudo -c && sudo -l -U whyb
sudo rm /etc/sudoers.d/calevate-deploy
sudo install -d -m 0700 /root/pre-whyb/conf.d-moved
sudo mv /etc/nginx/conf.d/*calevate*.conf /root/pre-whyb/conf.d-moved/
```

The commit printed must be the one Claude names. Moving the old nginx files out matters: the
installer never removes a file, and two copies would either clash or keep serving the old site.
nginx goes on serving from memory until the deploy reloads it. `.venv` holds no data and is
rebuilt from the lockfile.

## 9. Deploy

```sh
sudo -iu whyb bash -lc 'cd /var/www/whyb && export ROOT_DOMAIN=whybvoice.com TLS_LIVE_DIR=/etc/ssl/whyb/live ORIGIN_CERT_PATH=/etc/ssl/whyb/origin.pem ORIGIN_KEY_PATH=/etc/ssl/whyb/origin.key && scripts/vps-deploy.sh --dry-run --all'
sudo -iu whyb bash -lc 'cd /var/www/whyb && export ROOT_DOMAIN=whybvoice.com TLS_LIVE_DIR=/etc/ssl/whyb/live ORIGIN_CERT_PATH=/etc/ssl/whyb/origin.pem ORIGIN_KEY_PATH=/etc/ssl/whyb/origin.key && scripts/vps-deploy.sh --all --no-pull --expected-sha <sha>'
docker ps --format '{{.Names}} {{.Status}}'
sudo -iu whyb bash -lc 'pm2 ls && pm2 save'
sudo env PATH=$PATH:/opt/node22/bin pm2 startup systemd -u whyb --hp /home/whyb
sudo systemctl disable pm2-calevate.service
```

`--all` includes the call loop only where `.env.voice` is in place; then add `voice-worker` to the
hosts to check in step 11 (`https://voice.whybvoice.com/healthz`). If the deploy stops with `sudo install` lines for nginx, run them, then `sudo nginx -t && sudo
systemctl reload nginx`, then the deploy line again. Every container must be named `whyb-*`.

## 10. Timers and backups

```sh
cd /var/www/whyb
sudo install -o root -g root -m 0644 infra/backup/systemd/whyb-backup-alert@.service infra/backup/systemd/whyb-basebackup.* infra/backup/systemd/whyb-backup-health.* infra/hygiene/systemd/whyb-hygiene.* infra/autodeploy/systemd/whyb-autodeploy.* /etc/systemd/system/
for f in $(sudo ls -A /var/lib/postgresql | grep '^\.calevate-'); do sudo cp -p /var/lib/postgresql/$f /var/lib/postgresql/$(echo $f | sed 's/calevate/whyb/'); done
sudo systemctl daemon-reload
sudo systemctl enable --now whyb-basebackup.timer whyb-backup-health.timer whyb-hygiene.timer
sudo systemctl start whyb-basebackup.service && sudo systemctl start whyb-backup-health.service
sudo journalctl -u whyb-basebackup.service -u whyb-backup-health.service -n 25 --no-pager
sudo systemctl start 'whyb-backup-alert@test.service'
sudo systemctl disable calevate-basebackup.timer calevate-backup-health.timer calevate-hygiene.timer calevate-autodeploy.timer
sudo rm /etc/systemd/system/calevate-*.service /etc/systemd/system/calevate-*.timer && sudo systemctl daemon-reload
systemctl list-timers 'whyb-*' 'calevate-*' --all
```

Wanted: "backup health checks passed", the test alert email in the inbox, and only `whyb-*`
timers in the last list. The old unit files are in `/root/pre-whyb/systemd`.

Then resume the automatic deploy: `sudo rm -f /var/www/whyb/.deploy-state/autodeploy.paused && sudo
systemctl enable --now whyb-autodeploy.timer`.

## 11. Check, and the way back

```sh
for h in "" www. app. admin. status.; do curl -s -o /dev/null -w "https://${h}whybvoice.com %{http_code}\n" https://${h}whybvoice.com/; done
curl -s https://api.whybvoice.com/healthz/ready; echo; curl -s https://hooks.whybvoice.com/healthz/ready
sudo ss -tlnp | grep -v 127.0.0.1
sudo -u postgres psql -d whyb -c "SELECT version_num FROM alembic_version" -c "SELECT count(*) FROM pg_proc WHERE proname LIKE 'calevate%'"
```

The count must be 0. Then `MANUAL-TASKS.md` D3: the console settings. **No client can be called
until the two below are done**, because Plivo still sends every call to the old address.

1. Admin console: `webhook base address` is `https://hooks.whybvoice.com` and, in Ops > Switch
   engine > Set up, "Address of our call loop" is `wss://voice.whybvoice.com`. Press **Check now**.
2. Tell Plivo the new address, for our account and every client's:

```sh
sudo -iu whyb bash -lc 'cd /var/www/whyb && docker compose -p whyb -f compose.prod.yml exec -T workers python -m scripts.refresh_plivo_addresses'
```

Wanted: a count of one for our account plus one for each client that has a number. Then one real
call in and one out, and the rest of D4 to D6.

**Going back** means the old names everywhere, because the old release knows nothing else, and it
loses no data. If Plivo was already given the new address, first put both console addresses back to
`calevate.tech` and run the Plivo command above again, while the new release is still up. Then with the new containers and pm2 stopped, undo the one migration while the new image is
still here, then reverse steps 4 and 5, put the files back from `/root/pre-whyb`, and deploy the
commit in `/root/pre-whyb/live-sha`.

```sh
cd /var/www/whyb && sudo -u whyb docker compose -p whyb -f compose.prod.yml run --rm --no-deps --entrypoint alembic migrate downgrade b4e8d2a61c97
sudo -u postgres psql -v ON_ERROR_STOP=1 -c "ALTER DATABASE whyb RENAME TO calevate" -c "ALTER ROLE whyb RENAME TO calevate" -c "ALTER ROLE whyb_app RENAME TO calevate_app"
```

The step 2 dump is for the case where even that fails; restoring it loses what was written since
step 3, so the checks here come before anyone is told the new address. If a later migration has been
chained under this one, the revision to go down to is this migration's `down_revision`.

## 12. A week later, if all is quiet

Look at each before removing it: the `/var/www/calevate` link, `/etc/calevate`,
`/opt/calevate-python`, `/etc/nginx/snippets/calevate-*`, old `calevate/app` images, the
`calevate_redis-data` volume. Keep `/var/backups/calevate` and `/root/pre-whyb`.
