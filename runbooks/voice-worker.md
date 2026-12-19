# Runbook: the call loop (`apps/voice-worker`)

The process that holds our own calls when `ENGINE=pipecat`. It keeps no database and no client
data. What it does and why is `docs/VOICE-WORKER.md`.

**Nothing here has run in production yet.** The commands were run against local doubles; the steps
that need a real account say so.

## Where it runs

**Production runs on Pipecat Cloud, Mumbai (D-1133, founder, 19 Dec 2026).** The organisation is `whyb-voice`,
its default region is Mumbai, and the console's three settings were set that day. It was first deployed there
on 19 Dec 2026, from GitHub: the project follows the branch `production`, and a push there that changes
`apps/voice-worker` or `packages/shared` deploys it. No call has been taken yet. **Calls move to a server of the
loop's own before going live** (founder, 19 Dec 2026): "A server of its own" below. On the application's
server keep `.env.voice` out of `/var/www/whyb` (rename it `.env.voice.off`), or a deploy starts a second loop.

| | Our own server | Pipecat Cloud, Mumbai |
|---|---|---|
| Files | `compose.voice.yml`, `infra/nginx/voice.conf.template`, image target `server` | `apps/voice-worker/pcc-deploy.toml`, image target `cloud` |
| Calls in one process | `MAX_CALLS` | one |
| Console, its address: `VOICE_WORKER_STREAM_URL` while in use, `VOICE_WORKER_STANDBY_URL` while not | `wss://voice.whybvoice.com` | `wss://ap-south.api.pipecat.daily.co` |
| `VOICE_WORKER_SERVICE_HOST` | not read | `whyb-voice-worker.<organization>` |
| Console, "Where the call loop runs" (`VOICE_WORKER_RUNS_ON`) | `own_server` | `pipecat_cloud` |
| Plivo streams to | `/ws/plivo` | `/ws/generic/<agent>.<organization>` |
| What our API asks | the loop's `/healthz` | Pipecat Cloud's API, with `PIPECAT_CLOUD_PRIVATE_KEY` |

Both read two values: `WORKER_API_BASE_URL` (our API, `https://api.whybvoice.com`) and
`WORKER_API_TOKEN` (the same value as the console's `VOICE_WORKER_API_TOKEN`). **Move calls here**, on the
console's "Where our call loop runs", moves new calls between the two (D-1140). It tries a call nobody is on
first, changes the settings together or not at all, and takes effect on the next call. While calls run on our
own server and Pipecat Cloud's address is kept, Pipecat Cloud is asked how it stands only when ours takes no
calls; with no address kept, it is asked nothing.

### What the loop is given, and from where

| Value | Held in | Reaches a running loop |
|---|---|---|
| `WORKER_API_BASE_URL`, `WORKER_API_TOKEN` | `/var/www/whyb/.env.voice` (mode 600, never in git or an image), made by step 2; the token's twin is the console's `voice_worker_api_token` | Only by a deploy of `voice-worker` after the file is changed: a container reads it when it is created. Our API takes only the current token, so change both sides between calls |
| `VOICE_MAX_CALLS` (10), `VOICE_DRAIN_SECONDS` (600), `VOICE_MEM_LIMIT` (512m), `VOICE_STOP_GRACE` (1380s) | `/var/www/whyb/.env`, read by `compose.voice.yml`; the defaults are in brackets | The next deploy of `voice-worker` |
| Sarvam, Google and Cartesia keys, the recording's upload address | Not on the loop: our API sends them with each call (`whyb_shared.voice_session`), from Credentials and keys | The next call |
| Plivo's Auth Token | Not on the loop: the loop passes Plivo's signature headers to our API, which checks them | Our API, within a minute (`reliability/carrier_signing`) |

The image holds none of these (`.dockerignore` keeps `.env*` out of the build, and the Dockerfile
copies named folders only). Its logs are JSON lines holding ids only (`voice_worker/logs.py`; the
one plain line before them is Pipecat's version banner), in Docker's `json-file` on the server, ten
files of 10 MB.

## A server of its own

A machine that runs the call loop and nothing else (D-1140). **Nobody has bought one yet**: production
runs on Pipecat Cloud until the last step below. What to buy and how many calls it carries:
`docs/VOICE-WORKER.md`, "A server of its own".

It holds no database, no Redis and no key but the loop's own secret. SSH takes a key only, port 443 takes
Cloudflare only, and nothing else can be reached. One script sets it up. It looks first, prints what it
changes, keeps every file it replaces, and run again it changes nothing.

**1. Reach it.** In the host's panel: Mumbai, Ubuntu 24.04 or 26.04 LTS with nothing added, your SSH key.
Then, as `root` on it:

```
apt-get update -qq && apt-get install -y -qq git && adduser --disabled-password --gecos '' whyb && install -d -o whyb -g whyb /var/www/whyb && sudo -iu whyb ssh-keygen -q -t ed25519 -N '' -f /home/whyb/.ssh/id_ed25519 && cat /home/whyb/.ssh/id_ed25519.pub
```

**2. Let it read the code.** GitHub, the repository, Settings, Deploy keys, Add deploy key: paste the line
it printed, name it `call loop server`, leave **Allow write access** off. Then (the long line is GitHub's
own key, from api.github.com/meta):

```
sudo -iu whyb sh -c 'echo "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl" > ~/.ssh/known_hosts && git clone -q -b production git@github.com:bb3agency/whyb-voice.git /var/www/whyb && git -C /var/www/whyb log --oneline -1'
```

**3. Set it up.** `check` in place of nothing says what it would do:

```
/var/www/whyb/scripts/deploy/voice-server-setup.sh
```

**4. Its settings.** It asks for the loop's secret. The application server has it, in `.env.voice.off`
(`sudo grep TOKEN /var/www/whyb/.env.voice.off` there). It is tried on our API before it is written:

```
/var/www/whyb/scripts/deploy/voice-server-setup.sh settings https://api.whybvoice.com
```

**5. The certificate.** The private key is made here and never leaves. This prints a request, and says
where in Cloudflare to paste it:

```
/var/www/whyb/scripts/deploy/voice-server-setup.sh request
```

Then paste the certificate Cloudflare shows into:

```
/var/www/whyb/scripts/deploy/voice-server-setup.sh certificate
```

**6. Only our own Cloudflare.** On the application server, `cat /etc/nginx/certs/whyb-origin-pull-ca.pem`.
If it prints a certificate, paste it into this. If there is no such file, skip this step:

```
/var/www/whyb/scripts/deploy/voice-server-setup.sh origin-pull
```

**7. The name.** Cloudflare, DNS: change the `voice` record to this server's address. Keep it **Proxied**.

**8. Start it.**

```
sudo -iu whyb /var/www/whyb/scripts/vps-deploy.sh --no-pull voice-worker nginx
```

Run step 3 once more: it starts the server's five-minute report. Then this must end with
`Nothing is missing.`:

```
sudo -iu whyb /var/www/whyb/scripts/voice-loop-check.sh
```

**9. Releases reach it by themselves.** GitHub, Settings, Actions, Runners, New self-hosted runner, Linux
x64: run its download lines as `whyb` in `/home/whyb/actions-runner-whyb`, and its `config.sh` line with
`--name whyb-voice --labels whyb-voice --unattended` added. Then as `root`, in that folder:

```
./svc.sh install whyb && ./svc.sh start
```

Last, Settings, Secrets and variables, Actions, Variables: `VOICE_SERVER_ENABLED` = `true`. From then each
push to `production` reaches it through `.github/workflows/deploy-voice.yml`, and deploys only when the loop
or its nginx site changed. That run is apart from the application's: it can neither slow nor fail it.

**10. Prove it, with no caller.** Console, Switch engine, Our own call loop, **Where our call loop runs**:
save `wss://voice.whybvoice.com` as the address of the other place, then press **Check** beside Our own
server. It opens a call nobody is on, signed as Plivo signs. All six lines must pass. Then
"Before the first real call" below, steps 1 to 4 and 7.

**11. Move the calls.** On the same page, **Move calls here** beside Our own server. New calls go there at
once; calls in progress finish where they are. **Move calls here** beside Pipecat Cloud takes them back.

**12. The costs, the same day.** In Per-minute rates record **Our call loop's own server, per month** from the
invoice, GST included, and the Clear and Studio minutes again **without** Pipecat Cloud. On 19 Dec 2026 they
held ₹0.95 of it (₹3.15 and ₹1.98), so without it they are ₹2.20 and ₹1.02
(`docs/evidence/cost-per-minute-2026-12-19.md`, section 5). Pipecat Cloud's minute is then added by itself
to a call that ran there, and to no other.

### When our server is down

| What fails | What a caller hears | What we hear |
|---|---|---|
| The loop's process dies | Those on it: two seconds of quiet, then the agent says sorry and goes on. If it does not come back, the second try is Pipecat Cloud | `voice_loop_lost_call` |
| The server is down or full, stand-in ready | New callers go to Pipecat Cloud. A copy is started there within about ten seconds of our server going, and knocked for every four minutes so that one stays ready. Who rings before it is up hears quiet until it is (its docs say about ten seconds at best) | `voice_loop_stood_in`, once, closed when ours answers |
| The same, and Pipecat Cloud is down or full too | The business's backup phone, or a busy line | `voice_loop_down` or `voice_loop_full` |
| Our API is down | Quiet, then the business's phone or one sentence, wherever the loop runs | The API's own alarms |
| A deploy | Nothing | Nothing |
| The certificate runs out | As "down": the stand-in takes them | `voice_server_certificate`, 21 days before |

The stand-in is on once Pipecat Cloud's address and name are saved and calls run on our server
(**Pipecat Cloud stands in for our own server**). A caller in the first seconds, before anything has noticed,
is sent on when their stream to our server fails. People we ring go the same way, and are not rung before a
copy is up. Keeping it ready costs at most 15 knocks an hour: a second or two each while the copy is there, and
never more than 30 minutes of Pipecat Cloud's minute in an hour ($0.30 at $0.01, read 19 Dec 2026). To spare
also the first callers the quiet: Ops > Pipecat Cloud > Save instances, **Kept warm** 1, at the price shown there.

### Looking after the server

- **Security updates** are taken each night by themselves and never restart Docker or nginx, because either
  ends the calls on this server. After moving the calls to Pipecat Cloud, or with 0 calls on, once a month:
  `sudo apt-get update && sudo apt-get -y upgrade && sudo reboot`
- **The certificate**: step 5 again. New calls use the new one at once and those on are not cut.
- **Cloudflare's addresses** change rarely. After a release that changes them, run step 3 again: it opens the
  new ones and closes the old.
- **Roll back**: GitHub, Actions, "Deploy call loop server", Run workflow with the former commit. Or on the
  server, `sudo -iu whyb /var/www/whyb/scripts/vps-deploy.sh --checkout <sha> voice-worker`. It took
  7 seconds where the image was still there.
- **How many calls**: `VOICE_MAX_CALLS` in `/var/www/whyb/.env` there (the set-up wrote it), then a deploy of
  `voice-worker`. "Moving up" is in `docs/VOICE-WORKER.md`.

### Proving the set-up

It was run on a stand-in of a fresh server on 19 Dec 2026: a container of Ubuntu 26.04 with systemd, Docker
inside it and our API's double beside it. 68 changes the first time, none the second; from outside only SSH
answered; a deploy from nothing took 63 seconds and one that changed the loop 50; one caller was held through
it and 45 others rang, one a second: all 45 were answered within 1.6 seconds and the first was not cut. Restarted, it took calls again by itself,
11 seconds after it was up.
What it cannot show is in `docs/VOICE-WORKER.md`, "What only the real server shows".

## Start it beside the application

On the server that runs everything else. It was prepared on 18 Dec 2026 and is not to be used: that machine
has one processor. "A server of its own" above is the way.

A server runs the loop when `.env.voice` is in the checkout. Without it, `scripts/vps-deploy.sh`
leaves the loop and its public name alone.

What is still missing, one line each, and the next thing to do. It changes nothing and can be run
between any two of the steps below, and whenever the loop is in doubt:

```
cd /var/www/whyb
sudo -u whyb env ROOT_DOMAIN=whybvoice.com scripts/voice-loop-check.sh
```

**1. The name.** Add `voice` in Cloudflare as a proxied record with the same target as `api`. With
"Full (strict)" the certificate on the server must hold it. The Cloudflare Origin certificate nginx
serves is for `*.whybvoice.com` (D-1037), so it does already; this prints `does match certificate`:

```
sudo openssl x509 -checkhost voice.whybvoice.com -noout -in /etc/ssl/whyb/live/fullchain.pem
```

**2. The settings.** The loop and our API share one secret, `voice_worker_api_token`. The server makes it
and shows it once, so that only one side has to be pasted:

```
cd /var/www/whyb && T=$(openssl rand -hex 32) && printf 'WORKER_API_BASE_URL=https://api.whybvoice.com\nWORKER_API_TOKEN=%s\n' "$T" | sudo -u whyb sh -c 'umask 077; cat > .env.voice' && printf '\n%s\n\n' "$T" && read -rp 'Saved it in the console? Press Enter: ' _; unset T; clear; sleep 15; sudo -u whyb scripts/voice-loop-check.sh
```

While it waits, copy the line of 64 characters (Ctrl+Shift+C: Ctrl+C would stop it) into the console's
Ops, Switch engine, Set up, the secret's own row, and save; do not press **Make one**. Then press Enter.
`our API takes the loop's secret` says both sides match. With a loop already running, deploy
`voice-worker` again after it, between calls.

**3. The loop, then its vhost.** From GitHub, where the deploy may install nginx files by itself:
Actions, Deploy, Run workflow, components `voice-worker nginx`. Or on the server, where the second
command prints the `sudo install` lines for the new file: run them and then the command again.

```
sudo -u whyb scripts/vps-deploy.sh --no-pull voice-worker
sudo -u whyb env ROOT_DOMAIN=whybvoice.com TLS_LIVE_DIR=/etc/ssl/whyb/live ORIGIN_CERT_PATH=/etc/ssl/whyb/origin.pem ORIGIN_KEY_PATH=/etc/ssl/whyb/origin.key CF_ORIGIN_PULL=$(grep -om1 'origin-pull-[a-z]*' /etc/nginx/conf.d/whyb-site.conf | cut -d- -f3) scripts/vps-deploy.sh --no-pull nginx
curl -fsS https://voice.whybvoice.com/healthz
```

`CF_ORIGIN_PULL` keeps Cloudflare's origin pulls as they are installed: 0.11.0 and earlier turn them off
when it is left out.

`healthz` answers `{"status": "ok", "api": "ok"}`. How many calls are on is told only to whoever sends the
loop's own secret, which `scripts/voice-loop-check.sh` does.
`api` is what our API said to the loop's secret: `refused` is a wrong one, `unreachable` no answer.

**4. The console.** Ops, Switch engine, Our own call loop, **Set up**: set "Address of our call loop" to
`wss://voice.whybvoice.com` and press Check now.

Nothing of it needs a backup: it stores nothing, and `.env.voice` is written again from the console.
From then on every deploy includes it when its code changed, and three alarms watch it while calls use
it: `voice_loop_down`, `voice_loop_secret_refused` and `voice_loop_full` (`runbooks/alarm-index.md`).
Outgoing calls stop by themselves meanwhile (`engine_dial_hold`) and go on when it answers: nobody is rung
to hear silence. People who ring in are put through to the business's backup phone (the client's
Settings, Line protection), or hear a busy line. They are on the client's call list.

To stop using this server: point the console somewhere else, wait until
`scripts/voice-loop-check.sh` says 0 calls on, then

```
sudo -u whyb docker compose -f compose.voice.yml kill -s SIGTERM voice-a voice-b
sudo rm /etc/nginx/conf.d/whyb-voice.conf && sudo nginx -t && sudo systemctl reload nginx
sudo -u whyb mv .env.voice .env.voice.off
```

## Before the first real call

Prove each layer from the bottom, on the server as `d_user`, and fix a layer before looking at the
next. The path a call takes: Plivo, Cloudflare's edge (its public certificate), the origin
certificate on nginx, `voice.conf`, then `voice-a` on 8200 or `voice-b` on 8201.

1. **Cloudflare**, in its dashboard (nothing on the server can read these):
   - `voice` is **Proxied**. Never make it DNS only: the server's certificate is a Cloudflare
     Origin certificate, which only Cloudflare trusts, so Plivo would refuse it.
   - Network: **WebSockets** on.
   - Security, Bots: **Bot Fight Mode off**. On our Free plan no rule can skip it ("Skip, Bypass,
     and Allow actions have no effect", developers.cloudflare.com/bots/get-started/bot-fight-mode,
     modified 3 Aug 2026), so with it on a carrier's connection can be challenged. The zone copied
     `calevate.tech`'s bot settings, where it was off on 28 Oct 2026; read it on `whybvoice.com`.
   - The rule **Machine traffic - never challenge** names `voice.whybvoice.com`
     (the whole of it: `founder-go-live.md`, step 8a).
2. **DNS**: `getent ahosts voice.whybvoice.com` lists Cloudflare's addresses, not the server's.
3. **Certificates.** At the edge, this prints `200 verify=0`:
   ```
   curl -sS -o /dev/null -w '%{http_code} verify=%{ssl_verify_result}\n' https://voice.whybvoice.com/healthz
   ```
   On the server, this prints `does match certificate`:
   ```
   sudo openssl x509 -checkhost voice.whybvoice.com -noout -in /etc/ssl/whyb/live/fullchain.pem
   ```
4. **The WebSocket opening**, through Cloudflare and nginx to the loop. It prints `101`, then curl
   gives up after 4 seconds with exit 28, which is expected; the loop logs `not_a_call` for it:
   ```
   curl -sS -o /dev/null -w '%{http_code}\n' --http1.1 --max-time 4 -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' -H 'Sec-WebSocket-Key: d2h5Yi12b2ljZS1jaGVjaw==' https://voice.whybvoice.com/ws/plivo
   ```
5. **Everything above and the loop itself.** The last line must be `Nothing is missing.`:
   ```
   cd /var/www/whyb && sudo -u whyb scripts/voice-loop-check.sh
   ```
6. **Room.** What the loop takes on this server has not been measured (the figures in
   `docs/VOICE-WORKER.md`, "How many calls", are from a laptop). Read it idle now and again during
   the first calls:
   ```
   free -m && sudo -u whyb docker stats --no-stream whyb-voice-voice-a-1 whyb-voice-voice-b-1
   ```
7. **A measured call with no carrier**: "Measure the delay" below, steps 1 to 4. It runs the real
   call in the loop's own container with our real keys, and spends on them.
8. **The console**: Switch engine, our own call loop, **Check now** says "It is running: 0 of 10
   calls in use."

**What only a real Plivo call shows**, so the first one is listened to with these in mind:

- Plivo's connection passes Cloudflare (no challenge) and its `X-Plivo-Signature-V3*` headers
  arrive whole. If not, every call logs `call_refused` with reason `carrier_unsigned`.
- Plivo streams through silence. Stay quiet for 25 seconds: a call that ends `stream_lost` means it
  does not, and the loop's 20 seconds (`manners.STREAM_LOST_S`) ends quiet calls.
- The audio ends in India (Plivo's hang-up cause 2070 if not, `carriers.md`).
- The delay at the caller's ear, which the measure cannot see.
- A call of several minutes is not cut. Cloudflare may restart its servers when it releases code,
  which ends WebSockets (developers.cloudflare.com/network/websockets, modified 14 Aug 2026); a
  Plivo caller whose stream is cut is connected to the agent once more (D-1122).
- The CPU a call takes on this server's one shared CPU (step 6, during the call).

## Start it on Pipecat Cloud

Needs our account there (gates P-1..P-6 in `docs/OPERATIONS.md`).

1. Secrets: save Pipecat Cloud's private API key as `pipecat_cloud_private_key` and press Test.
2. Console: "Where the call loop runs" `pipecat_cloud`, "Address of our call loop"
   `wss://ap-south.api.pipecat.daily.co`, "Pipecat Cloud name" `whyb-voice-worker.<organization>`,
   and `ENGINE_ACTIONS_BASE_URL` our API's `https://` address.
3. Ops > Pipecat Cloud > Check the account: make `ap-south` the default region if it is not, so no
   secret set lands in `us-west`.
4. Ops > Pipecat Cloud > Sync secret: writes `WORKER_API_BASE_URL` and `WORKER_API_TOKEN` into the
   set in `ap-south` and waits for it to be ready. (By hand instead:
   `pipecat cloud secrets set whyb-voice-worker-secrets --region ap-south WORKER_API_BASE_URL=https://api.whybvoice.com WORKER_API_TOKEN=<the console value>`.)
5. From the repository root: `pipecat cloud deploy --config-file apps/voice-worker/pcc-deploy.toml`.
   The panel then shows the agent, its instances and the calls on it.

**Instances.** One instance carries one call. Ops > Pipecat Cloud > Save instances sets "Kept warm"
(each one billed 1,440 warm minutes a day) and "Most at once"; the dial gate stops dialling when the
calls on it reach the most, and an inbound caller then gets the business's backup line. A deploy from
`pcc-deploy.toml` sets both back to its `[scaling]` (0 warm while we test); one from GitHub leaves them.

**A resting loop.** With none kept warm and no call for five minutes there is no instance, and one takes ten
seconds at the very best to start (their figure; ours is not measured yet). So:

- *A call out* on a resting loop starts one first and waits up to **Wait for a resting call service** (25 s).
  Not ready by then, nobody is rung, no attempt is spent, and it goes out a minute later. People rung at the
  same moment each get an instance.
- *An owner's test call*: the loop starts when their number is typed.
- *A caller who rings in* waits in silence. Only **Kept warm** 1 avoids it, so set it before a client is live.
  What they said meanwhile is left out of the call, and its length is on the call's report (`stale_audio_ms`).
- **Test the call service**, on the same panel, starts it with no call and says how long that took and whether
  our API let it in. The instance stays four to five minutes, so ring then.

| It says | What to do |
|---|---|
| It did not answer at its address | The address, the name, and the last deploy on the panel |
| It holds another secret | **Sync secret** |
| Something in front of our own service turned it away | Cloudflare: `founder-go-live.md`, step 8a |
| It is awake and cannot reach our own service | Is our API up? Then Cloudflare, the same step |
| Still starting after 50 seconds | Press again. Every time: the image or its start is too heavy |

**Rotating the loop's secret.** Saving a new `voice_worker_api_token` in Credentials and keys writes it into the
set and redeploys the loop (`push_pipecat_cloud_secrets`). Two alarms if it gives up:
`pipecat_cloud_secret_not_synced` when the set was not written, `pipecat_cloud_loop_not_restarted`
when it was and the loop was not restarted to read it. With no agent made yet the set is written,
nothing is alarmed, and the panel says "Saved. It takes effect when the loop is created." Our API takes only the current secret, so a call on the loop during the rotation
cannot report its end: rotate between calls.

**A stuck session.** Ops > Pipecat Cloud > Look at it > Stop this session ends it at Pipecat Cloud.
A call still on it ends with no goodbye; the phone side is hung up by Plivo as usual.

**What reaches their store.** The image sets `PCC_WITHHOLD_CONTENT=true` and
`PIPECAT_LOG_LEVEL=INFO`, so transcripts, tool arguments and error text are not published to
Pipecat Cloud and no DEBUG line is written (gate P-3). The panel's log lines mask phone-shaped digits.

## Deploy a new version without cutting a call

**Our own server.** `scripts/vps-deploy.sh` does it: the usual `api voice-runtime workers web`
includes the loop when `apps/voice-worker`, `packages/shared` or `compose.voice.yml` changed, and
`voice-worker` names it alone. `compose.voice.yml` has two services, `voice-a` and `voice-b`, and one
runs. The script builds the image under the commit's tag, starts the one that is not running, waits
until it takes calls, and then sends the other SIGTERM. That one refuses new calls, lets its own
finish for `VOICE_DRAIN_SECONDS` (600), says a short goodbye to any still on, delivers their reports
and leaves. A report is tried for up to seven minutes while our API is down, and the loop waits for
it, so a deploy of the API at the same moment loses no transcript. nginx gives each new call to the
one that takes it.

Both being up for some minutes after a deploy is right. A second deploy inside that time waits for
the older one to leave before it starts its replacement: its SIGTERM changes nothing for a loop
that is already draining, and `VOICE_STOP_GRACE` (1380 seconds) is the most it waits.

**Pipecat Cloud.** The script cannot deploy it and says so in one line when the loop changed:

```
pipecat cloud deploy --config-file apps/voice-worker/pcc-deploy.toml
```

Never `docker kill` a loop without `-s TERM` and never set `VOICE_STOP_GRACE` below the drain plus
about 750 seconds of goodbye and reports after it: the calls on it end mid-word and their transcripts
are lost.

## Roll back

Every commit has an image of its own (`whyb/voice-worker:<first 12 of the commit>`), and the
server keeps the last few:

```
docker images whyb/voice-worker
sudo -u whyb scripts/vps-deploy.sh --checkout <sha> voice-worker
```

It starts the image that is there and builds only where it has been cleared away. The old loop goes on
answering until the new one does. If the script itself cannot run, do the same by hand, where `voice-a`
is the one that is **not** running:

```
sudo -u whyb env WHYB_IMAGE_TAG=<first 12 of the commit> docker compose -f compose.voice.yml up -d --no-build voice-a
curl -fsS http://127.0.0.1:8200/healthz
sudo -u whyb docker compose -f compose.voice.yml kill -s SIGTERM voice-b
```

`voice-a` is port 8200 and `voice-b` is 8201. `--no-build` is what makes it a rollback: without it
Compose builds the code in the checkout and gives it the older tag.

Agents and numbers are unaffected, and an older loop works with a newer API.

## More calls at once

On a server of the loop's own, start with `docs/VOICE-WORKER.md`, "Moving up".

One process uses one CPU and no more. It takes 10 calls unless `.env` says otherwise, which is for a
server whose one CPU runs everything; with a CPU to itself set `VOICE_MAX_CALLS=20` there and deploy
`voice-worker` (`docs/VOICE-WORKER.md`, "How many calls"). Past that, start the other service as well,
with the tag the running one has; nginx shares calls between them and a deploy then replaces one after
the other, each waiting for its calls to end. `PIPECAT_MAX_CONCURRENT_CALLS` in the console is the total, and the
carrier account has a limit of its own.

## Walk whole calls before a release

```
docker compose build minio          # once: the object store's image is made here
python scripts/walk_own_loop.py     # about 25 minutes, longer the first time
```

It starts Postgres, Redis, the object store, the API, voice-runtime, both workers and two loop
processes in containers of their own (`whyb-walk-*`), with stand-ins for Plivo, Exotel, Sarvam,
Gemini and Cartesia at those companies' own host names. The network they are on has no way out, so it
can ring nobody and cost nothing, and it does not touch the development database. Everything is
removed at the end.

It publishes an agent and checks, from the client's own screens and the ledger: a call in, a call
out, a campaign, somebody who cuts in, a question looked up, a call-back booked, "do not call me
again", silence, the time limit, each provider failing, a person put through, a caller who comes back when
nobody picks up, a free trial running
out, both phone companies, a loop stopped during a call and the API away at each end of one. It kills the
loop in the middle of a call in, a call out and a call on Exotel, and stops one for longer than it lets a call
finish (`--only lost-caller,lost-exotel,lost-person,long-drain`). The cost
and the charge of each call are worked out again from its length and compared.

| To | Run |
|---|---|
| Name the parts | `--list` |
| Walk some of them | `--only inbound,campaign` |
| Keep it up to read its logs, then walk again | `--keep`, then `--again --only ...`; `docker restart whyb-walk-api` picks up changed code |
| Take it down | `--down` |

Parts that ring somebody are walked between 09:00 and 21:00 IST only, as for a client; at another hour
the last lines name them as not walked. What it cannot
show is in `docs/VOICE-WORKER.md`, "What only a real account can show".

## Gnani voices

Gnani speaks more voices on the Clear level, on our own call loop only. They are off until you switch
them on. Sarvam still hears every caller and speaks if Gnani fails, so its key stays needed.

1. **Key.** Platform configuration, Keys: save `gnani_api_key`, then Test. Nothing goes to Pipecat
   Cloud: the loop is sent the key with each call.
2. **Price.** Billing and pricing, engine minute prices: record Gnani's voice per 1,000 characters,
   GST on their bill included. Their page said ₹18 per 10,000 characters before GST on 19 Dec 2026.
   The Clear and Studio minutes of our own call loop must be recorded too.
3. **Voices.** Voices: Refresh, Add voices, press play, switch on the ones to sell. A client sees only
   the name.
4. **Compare.** Voice comparison: Gnani beside Sarvam, blind, before choosing.
5. **Make real test calls, before clients are told.** On the Gnani card of the Voices page, **Test on
   chosen accounts**, Choose accounts: pick them by name. Only accounts we own or that agreed, because
   their agents' words go to Gnani. Within a few seconds those accounts can choose and hear the Gnani
   voices, and no other client sees them. Give one agent a Gnani voice, publish it, and ring it.
   Listen for: a phone number, an amount, a date and a name; cutting in while it talks; and whether
   the voice ever changes part-way.
   Taking an account off is safe at any time: its next call speaks in Sarvam, and the card lists the
   agents whose voice to change.
6. **Tell clients.** A new company that receives agents' words needs 30 days' notice by email (data
   agreement) and the legal pages changed. Then turn on **Clients have been told about Gnani**.
7. **Measure**, from where the loop runs, with the line in "Measure the delay" and
   `--voice engine:gnani-v3-lakshmi`. It also times both companies side by side: connecting, first
   sound (median and worst), a run of sentences, and reopening after an interruption. This works
   before the switch is on.
8. **Switch on** for every client. The Gnani card says **Switch on** when nothing is missing.

| What you see | What it means | What to do |
|---|---|---|
| Alarm `gnani_voice_stood_in` | A call changed to the Sarvam voice. Once a day for each reason | `key`: save a working key. `busy`: the next row. `slow`, `lost`, `error`: Gnani's side; if it goes on, switch Gnani off |
| Alarm `gnani_places_short` | Calls at once are close to, or past, the connections our Gnani account has | Ask Gnani for more, then raise **Gnani connections at once**. Calls past it speak in Sarvam meanwhile |
| Every Gnani call speaks in Sarvam | The switch is off and the account is not a test account, the key is gone, or the loop running is older than this release | The Gnani card; then deploy the loop |

**To stop using Gnani at once**, turn the switch off and take every test account off. The next call speaks in Sarvam; nothing is
republished. Set another voice on the agents when there is time.

## Measure the delay

How long the loop takes to answer, measured on the machine it runs on, with the providers, models,
settings and instructions a real call gets. It runs the loop's own call in the loop's own process
image; only the far end is a stand-in: a phone on the same machine streams Plivo's 8 kHz mu-law
frames in real time, saying a few fixed lines (`apps/voice-worker/voice_worker/measure_lines.json`)
in the agent's own voice. The agent belongs to a made-up business (`apps/api/worker/voice_measure.json`)
and is composed by the publish's own code. Nothing is stored: no call, no report, no charge to a
client. It does spend on our Sarvam, Google, Cartesia and Gnani keys, and says how much at the most before
it runs.

**1. Let it use the keys.** Platform configuration, Voice engine, Our own call loop: turn on **Let
the delay measure use our provider keys**. Turn it off again when the measure is done (step 4);
while it is on, whoever holds the loop's secret can read our provider keys without a call.

**2. See what it will spend.** Without `--yes` it fetches the session, counts the instructions'
tokens with Google and prints the most each provider can be paid for, and spends nothing else.

On our own server (the Mumbai VPS), inside the running loop's container:

```
cd /var/www/whyb && S=$(sudo -u whyb docker compose -f compose.voice.yml ps --services --filter status=running | grep '^voice-' | head -n1) && sudo -u whyb docker compose -f compose.voice.yml exec -T "$S" python -m voice_worker.measure --where "Mumbai VPS"
```

**3. Run it.** The same line with `--yes`, the report kept in your home directory:

```
cd /var/www/whyb && S=$(sudo -u whyb docker compose -f compose.voice.yml ps --services --filter status=running | grep '^voice-' | head -n1) && sudo -u whyb docker compose -f compose.voice.yml exec -T "$S" python -m voice_worker.measure --where "Mumbai VPS" --yes > ~/voice-latency-vps.json
```

On Pipecat Cloud, Mumbai (`ap-south`): the measure runs inside a session there, started on the
generic WebSocket with a `measure` body; the session's first message must carry the loop's secret,
so a stranger who finds the address spends nothing. The image deployed there must be this build or
later. Start it from the VPS container above (it holds the secret), naming our organisation:

```
cd /var/www/whyb && S=$(sudo -u whyb docker compose -f compose.voice.yml ps --services --filter status=running | grep '^voice-' | head -n1) && sudo -u whyb docker compose -f compose.voice.yml exec -T "$S" python -m voice_worker.measure --remote "wss://ap-south.api.pipecat.daily.co/ws/generic/whyb-voice-worker.<organization>" --where "Pipecat Cloud ap-south" --yes > ~/voice-latency-pcc.json
```

With no loop on the VPS, from a checkout instead (it asks for the secret, so it is not left in the
shell's history):

```
cd apps/voice-worker && read -rsp 'WORKER_API_TOKEN: ' T; echo; WORKER_API_BASE_URL=https://api.whybvoice.com WORKER_API_TOKEN="$T" uv run python -m voice_worker.measure --remote "wss://ap-south.api.pipecat.daily.co/ws/generic/whyb-voice-worker.<organization>" --where "Pipecat Cloud ap-south" --yes > voice-latency-pcc.json; unset T
```

**Check the requests before a first call, or after changing the model or the tools.** No call, no
voice, no hearing: it sends the model each tool an agent can hold and each order the turns of a call
can stand in, about 25 short questions, and says which Google refuses. Any of the lines above with
`--shapes --yes` in place of `--yes`. It needs the same switch (step 1). It ends with "All 24
accepted." or names each refusal in Google's words; a call that makes a refused request ends there, so
do not go on until none is.

| Option | What it does |
|---|---|
| `--shapes` | Only the check above |
| `--turns 10` | Caller lines, 1 to 30 |
| `--rung studio` or `--rung clear`, `--voice <id>` | The voice measured; left out, the one a new agent gets |
| `--language te-IN` | The agent's language; left out, the platform default |
| `--no-network` | Skips the connection times |
| `--out <file>` | The JSON to a file inside the container instead of standard output |

**4. Turn the switch off** (step 1).

**Reading it.** The table goes to the terminal, the JSON to the file. Each row is one leg over the
turns that reached it: n, median, 90th percentile (nearest rank), least and most, in milliseconds.

- `caller stop -> ...` rows are the ledger's own per-turn timing (`TurnTiming`), the same figures a
  real call stores: the recogniser's final words, the turn taken as over, the model asked (earlier
  than the turn when it was asked early), its first words, the first sentence sent to the voice, the
  first sound (a filler counts) and the answer's first sound.
- `model:` and `voice:` rows are each provider's own share: Gemini from request to first words, and
  the voice from the first sentence to the answer's first sound.
- `TOTAL at the phone` is from the frame carrying the caller's last audible sound to the agent's
  first sound arriving back at the phone. It is the loop's whole share of the wait.
- `loop's caller stop less the real one` is how far the loop's idea of when the caller stopped (the
  recogniser's end of speech less the quiet it waits for) is from when they did. A real call's
  figures are short by this much, because only the measure knows when its caller stopped.
- `connection` rows: name lookup, TCP and TLS times to Sarvam, Google and Cartesia at the addresses
  the loop uses, to `api.plivo.com`, and TCP only to Plivo's Mumbai SIP hosts, which stand in for the
  distance to Plivo's Mumbai region: Plivo publishes no address for audio streams, and its media
  answers no TCP.
- The JSON also holds each turn, the models and voice, what each service is configured to send
  (`providers.sent`: the recogniser's query, the model's generation settings, the voice's message,
  keys left out), the instructions' token count and what the run spent.

**The first word** is on the same page, apart from the turns: from Plivo's audio reaching the loop to
the agent's first sound, with the part our API, the pipeline and the voice each took; the time to
connect before it, to within a second; and how many calls had a copy of the loop started for them.
A call that waits for the person's hello is left out. Each call keeps its own in
`calls.engine_quality` (`first_word_ms`, `connect_s`, `cold_start`, `opening_made_ahead`).

**What it cannot measure** (also printed): the phone company's own path, the caller's phone and
network and Plivo's media servers, both ways; a real caller's voice and line; several calls at once;
a client's own script and facts (compare input tokens per request with a real call's). The first real
calls store the same timing: Running the platform, **Voice response time** (`/admin/ops/reply-times`) across
calls, step by step, and **How the call went** on one call's page when an operator views the call as
the client. Those are timed inside the loop too. The phone company's share shows only at the caller's
end: record a test call on the calling handset, measure the quiet from the end of your words to the
agent's first sound, and take away that turn's answer time from the call's page.

| Refusal | What to do |
|---|---|
| `our API answered 403: ... switched off` | Step 1 |
| `our API refused the loop's secret` | `WORKER_API_TOKEN` differs from the console's (`voice-loop-check.sh`) |
| `No voice clients are offered matches` | Leave out `--voice`/`--rung`, or enable that voice on the Voices page |
| `the session answered: refused` | The secret given to `--remote` is not the one the Pipecat Cloud secret set holds |
| `the agent never said its opening` | The loop's own log lines (`provider_failed`, the part named) say which provider |

## Pipecat's own parts in the loop

Pipecat 1.18.0 is pinned exactly (`apps/voice-worker/pyproject.toml`). These parts of it run in
every call; each is tuned in Platform configuration, Voice engine, Our own call loop, and a change
reaches the next call.

- **Person or mailbox.** On a call we place, for an agent whose call handling hangs up on a
  mailbox, the opening (and the notices in it) is held until Pipecat's mailbox check, on the agent's
  own Gemini, says a person answered. A mailbox hears nothing; the line closes and the call ends
  `voicemail` with `answered_by: machine` on its report. **Hold the opening until a person
  answers** off: the opening plays at once and only the agent's model can hang up. **Leave a
  message on a mailbox** on (off by default): after the greeting goes quiet the agent says its
  opening and a short reason for calling, then hangs up. **Quiet before deciding** (1 s, Pipecat's
  default) is the price a person pays in silence after their "hello?": raise it only if greetings
  with pauses are taken for people.
- **Keys pressed.** Keys on the caller's keypad are one answer once no key comes for **Wait for
  more keys** (2 s) or at `#`, and the model reads them like words. The report counts them
  (`keypad_entries`); no log line ever holds them. The count is on the call screen an operator sees
  viewing as the client ("Keys the caller pressed").
- **What the providers measured.** Each report carries `service_timings` (Pipecat's own time to
  first byte and processing time for the hearing, the model and the voice: median, p90, most) and
  `service_spend` (Pipecat's count of what `spend` counts). The model's and the voice's first byte
  and the hearing's processing are on **Ops → Reply times** ("Model's own first token", "Voice's
  own first audio"): beside the call's own steps, a slow turn with a quick provider is our
  handling. Each part's `spend` is checked against its `service_spend` as it is reported, less
  its `side_spend`: what the loop asked of a provider directly, which Pipecat never counts (the turn
  check, the mailbox check, a last line said over plain HTTP). The call is still costed on the
  whole of `spend`. A count more than **How far our call counts may differ from the providers'**
  (10%) apart raises `voice_count_variance`; a count a provider did not make is not compared. A failed call also says
  why: `failure_category` (`authentication`, `quota`, `connectivity`, ...), which
  `voice_provider_failed` names in its detail and splits its episodes by.
- **A call in parts** (the caller came back from a hand-over, or their stream broke) is one report:
  counts and keys pressed are added, the first provider that failed keeps its own reason, and
  `answered_by` is the part that checked. A provider's timings across parts are its parts' medians
  weighted by how many requests each timed, and the highest part's p90, which the call's own p90
  cannot exceed.
- **A Studio voice that fails** is replaced for the rest of the call by the stand-in Sarvam voice
  (**Stand in for a failed Studio voice**). What the stand-in says is counted apart
  (`spend.stand_in_characters`, never in `spoken_characters`) and metered as a Sarvam backup leg,
  at **Sarvam voice (the stand-in), per 1,000 characters** on the ops attested-rates panel, never
  at Cartesia's price. While nobody has attested it the row carries no cost (never ₹0) and raises
  `backup_voice_unpriced`. The hearing and Gemini have no second provider we hold
  a key for, so their failure still ends the call with the apology.
- **Backstops.** **End a call where nothing is said** (300 s; 0 never) ends a call with no speech
  either way, ending `silence`. **Report a stalled call** (10 s; 0 never) logs `call_stalled` when a
  call's frames stop moving. **Longest an early answer is held** (5 s) drops an answer begun before
  the caller finished when their turn never ended.

## Upgrading Pipecat

`voice_worker/providers.py` overrides Pipecat's methods by name (`_send_config`,
`_handle_interruption`, `_build_msg`, `append_to_audio_context`, `run_tts`, `run_stt`,
`_send_audio_chunk`), reads its private state (`_websocket`, `_receive_task`,
`_reconnect_in_progress`, `_audio_buffer`, `_tts_contexts`), and `call.early_stop` passes `timeout`
through to a base class. A changelog does not list these. Before moving the pin:

1. Move `exclude-newer-package` for `pipecat-ai` (and any package it pins exactly that is newer than
   `exclude-newer`) just past the release's upload, `uv lock`, and list every package the lock
   adds or changes; a new one is read before it is taken (hard rule 9).
2. `uv sync`, then diff each overridden file of the new release against the old one
   (`services/sarvam/{stt,tts}.py`, `services/cartesia/tts.py`, `services/google/llm.py`,
   `services/tts_service.py`, `services/websocket_service.py`, `turns/user_stop/*`,
   `extensions/voicemail/voicemail_detector.py`, `processors/aggregators/dtmf_aggregator.py`) and
   compare the signatures of the methods named above.
3. Run the whole suite in `voice_worker_tests`; `voice_worker_pipecat_test.py` pins the parts used
   by name.

## Something is wrong

Logs are one JSON line each and hold ids, never words or numbers:
`docker compose -f compose.voice.yml logs --since 1h voice-a voice-b`.

On Pipecat Cloud the same lines are in Ops > Pipecat Cloud > Show recent log lines: search for the
call's `engine_call_id`, or an event's name from the table below. Their own dashboard (Sessions, the session,
Logs) keeps them 30 days, and so does `pipecat cloud project logs whyb-voice-worker --session-id <id>`.
Do not filter by level there: our lines reach it as plain output, with no level of their own.

Start from the call, not the log: open its page as an operator and read **How it ended**.

| What you see | What it means | What to do |
|---|---|---|
| Calls connect and drop at once; `call_not_opened` | Our API did not answer, or answered something the loop cannot read | Is the API up? Did a release remove or rename a field in `voice_session.py`? Adding one is safe |
| `call_refused`, reason `http_401` | The two tokens differ | Set `WORKER_API_TOKEN` to the console's value and restart |
| `call_refused`, reason `claim_not_ours`, `claim_expired` or `call_over` | The stream address had no claim of ours, or one for a call that is over | One: somebody found the address, nothing to do. All: the API and the loop disagree; check `VOICE_WORKER_STREAM_URL` |
| `call_refused`, reason `carrier_unsigned` | On our own server: the stream did not carry Plivo's signature over its address, or our Plivo Auth Token does not make it | One: somebody found the address, nothing to do. All: `PLIVO_AUTH_TOKEN` is not a current token of the account, `VOICE_WORKER_STREAM_URL` is not exactly the address Plivo opens, or the proxy in front of the loop drops the `X-Plivo-Signature-*` headers |
| `call_refused` with any other reason | Our API's own answer (`number_unknown`, `no_agent`, `agent_off`, `not_published`, `not_set_up`) | Nothing is wrong with the loop. Where something of ours is, the API raised an alarm that says what to do |
| `call_refused_full` | `MAX_CALLS` reached | "More calls at once" |
| `loop_stuck`, then a start | The process stopped turning for half a minute and ended itself so Docker would start it again. The calls on it were lost | Keep the lines above it and open an issue |
| `api_standing`, `said=refused` or `unreachable` | What our API said to the loop's secret has changed | `scripts/voice-loop-check.sh` |
| `not_a_call` | Something opened the socket and did not speak as a carrier | A few are scanners. Every call: the carrier changed its first message |
| `provider_failed`, `part=hearing` or `speaking`, `usable=false` | Sarvam, Cartesia or Gnani refused us or stayed down | Check that key in the console and the provider's status page. The caller was told and let go |
| `provider_failed`, `part=thinking`; calls end `provider_failed` | Gemini failed twice in a row, twice | The Gemini key, its quota, then Google's status page. With `category=invalid_request` Google refused the request itself: `--shapes` under "Measure the delay" says what |
| `model_asked_beside`, often | Gemini is slow to begin, and the question is asked again beside it. `why` is `slow`, `late`, or what it failed with | Nothing: the caller did not wait. On most turns for hours: Google's status page |
| `recording_failed`, then `gave_up` for `recording` | The store did not take the audio | The signed address has expired or the store is down. The call is billed and its transcript kept |
| `report_failed`, then `report_lost` | Our API was down for over five minutes | The API settles the call from the carrier's facts; its transcript is gone |
| `own_voice_heard`, more than now and then | The agent's voice is coming back down the line | The carrier's echo cancelling. Nothing was lost: the words were the agent's and were dropped |
| `caller_taken_as_finished`, often | A noise goes on behind callers, and they are answered late | **How sure it must be that a sound is speech** in Platform configuration, a little higher |
| `turn_not_checked` | The check of whether a caller had finished took over a second or failed. They were answered without it | Gemini's status. **Ear** instead of **Silence + check** does without it |
| `number_question_unreadable` | The phone-number list on Ops > How agents speak is not a pattern | Put that entry back |
| `stream_lost` | The carrier sent no audio for 20 seconds and did not close | The carrier's own status. The call was closed |
| `machine_answered`, on calls a person picked up | The mailbox check took a person for a mailbox | Raise **Quiet before deciding** a little; the person was hung up on |
| `person_answered`, then the agent talks over a greeting | The check took a mailbox for a person. The agent's model hangs up when it hears the greeting | Raise **Quiet before deciding** a little |
| `call_stalled` | A call's frames stopped moving for **Report a stalled call** seconds | One: note its `engine_call_id`. Many: the process is overloaded, see "More calls at once" |
| `call_idle` | Nothing was said either way for **End a call where nothing is said** | Nothing; the call ended `silence` |
| `call_clock_failed`, `call_failed` | A defect of ours | Find the `engine_call_id` and the `exception` in the line and open an issue. Other calls are unaffected |

To hear a call for yourself with no provider and no carrier, run the tests: from `apps/voice-worker`,
`uv sync && uv run pytest -q`.
