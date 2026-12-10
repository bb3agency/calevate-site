# Runbook: the call loop (`apps/voice-worker`)

The process that holds our own calls when `ENGINE=pipecat`. It keeps no database and no client
data. What it does and why is `docs/VOICE-WORKER.md`.

**Nothing here has run in production yet.** The commands were run against local doubles; the steps
that need a real account say so.

## Where it runs

| | Our own server | Pipecat Cloud, Mumbai |
|---|---|---|
| Files | `compose.voice.yml`, `infra/nginx/voice.conf.template`, image target `server` | `apps/voice-worker/pcc-deploy.toml`, image target `cloud` |
| Calls in one process | `MAX_CALLS` | one |
| Console, "Address of our call loop" (`VOICE_WORKER_STREAM_URL`) | `wss://voice.calevate.tech` | `wss://ap-south.api.pipecat.daily.co` |
| `VOICE_WORKER_SERVICE_HOST` | empty | `calevate-voice-worker.<organization>` |

Both read two values: `WORKER_API_BASE_URL` (our API, `https://api.calevate.tech`) and
`WORKER_API_TOKEN` (the same value as the console's `VOICE_WORKER_API_TOKEN`). Moving calls between
the two is a change of address in the console, and it takes effect on the next call.

## Start it on our own server

A server runs the loop when `.env.voice` is in the checkout. Without it, `scripts/vps-deploy.sh`
leaves the loop and its public name alone.

What is still missing, one line each, and the next thing to do. It changes nothing and can be run
between any two of the steps below, and whenever the loop is in doubt:

```
cd /var/www/calevate
sudo -u calevate env ROOT_DOMAIN=calevate.tech scripts/voice-loop-check.sh
```

**1. The name.** Add `voice` in Cloudflare as a proxied record with the same target as `api`. With
"Full (strict)" the certificate on the server must hold it. Where certbot issued it, name every host
again, with the new one at the end:

```
sudo certbot certonly --webroot -w /var/www/certbot --cert-name calevate.tech --expand -d calevate.tech -d www.calevate.tech -d admin.calevate.tech -d app.calevate.tech -d api.calevate.tech -d hooks.calevate.tech -d voice.calevate.tech --deploy-hook "systemctl reload nginx"
```

A Cloudflare origin certificate for `*.calevate.tech` holds it already. Either way:

```
sudo openssl x509 -checkhost voice.calevate.tech -noout -in "$TLS_LIVE_DIR/fullchain.pem"
```

**2. The settings.** The token is one you make (`openssl rand -hex 32`) and save in our console as
`voice_worker_api_token`, under Credentials and keys. This asks for it, so the value is not left in the
shell's history:

```
cd /var/www/calevate
read -rsp 'VOICE_WORKER_API_TOKEN: ' T; echo; printf 'WORKER_API_BASE_URL=https://api.calevate.tech\nWORKER_API_TOKEN=%s\n' "$T" | sudo -u calevate sh -c 'umask 077; cat > .env.voice'; unset T
```

**3. The loop, then its vhost.** From GitHub, where the deploy may install nginx files by itself:
Actions, Deploy, Run workflow, components `voice-worker nginx`. Or on the server, where the second
command prints the `sudo install` lines for the new file: run them and then the command again.

```
sudo -u calevate scripts/vps-deploy.sh --no-pull voice-worker
sudo -u calevate scripts/vps-deploy.sh --no-pull nginx
curl -fsS https://voice.calevate.tech/healthz
```

`healthz` answers `{"status": "ok", "api": "ok"}`. How many calls are on is told only to whoever sends the
loop's own secret, which `scripts/voice-loop-check.sh` does.
`api` is what our API said to the loop's secret: `refused` is a wrong one, `unreachable` no answer.

**4. The console.** Ops, Switch engine, Our own call loop, **Set up**: set "Address of our call loop" to
`wss://voice.calevate.tech` and press Check now.

Nothing of it needs a backup: it stores nothing, and `.env.voice` is written again from the console.
From then on every deploy includes it when its code changed, and three alarms watch it while calls use
it: `voice_loop_down`, `voice_loop_secret_refused` and `voice_loop_full` (`runbooks/alarm-index.md`).
Outgoing calls stop by themselves meanwhile (`engine_dial_hold`) and go on when it answers: nobody is rung
to hear silence. People who ring in are put through to the business's backup phone (the client's
Settings, Line protection), or hear a busy line. They are on the client's call list.

To stop using this server: point the console somewhere else, wait until
`scripts/voice-loop-check.sh` says 0 calls on, then

```
sudo -u calevate docker compose -f compose.voice.yml kill -s SIGTERM voice-a voice-b
sudo rm /etc/nginx/conf.d/calevate-voice.conf && sudo nginx -t && sudo systemctl reload nginx
sudo -u calevate mv .env.voice .env.voice.off
```

## Start it on Pipecat Cloud

Needs our account there. From the repository root:

```
pipecat cloud secrets set calevate-voice-worker-secrets --region ap-south WORKER_API_BASE_URL=https://api.calevate.tech WORKER_API_TOKEN=<the console value>
pipecat cloud deploy --config-file apps/voice-worker/pcc-deploy.toml
```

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

Every commit has an image of its own (`calevate/voice-worker:<first 12 of the commit>`), and the
server keeps the last few:

```
docker images calevate/voice-worker
sudo -u calevate scripts/vps-deploy.sh --checkout <sha> voice-worker
```

It starts the image that is there and builds only where it has been cleared away. The old loop goes on
answering until the new one does. If the script itself cannot run, do the same by hand, where `voice-a`
is the one that is **not** running:

```
sudo -u calevate env CALEVATE_IMAGE_TAG=<first 12 of the commit> docker compose -f compose.voice.yml up -d --no-build voice-a
curl -fsS http://127.0.0.1:8200/healthz
sudo -u calevate docker compose -f compose.voice.yml kill -s SIGTERM voice-b
```

`voice-a` is port 8200 and `voice-b` is 8201. `--no-build` is what makes it a rollback: without it
Compose builds the code in the checkout and gives it the older tag.

Agents and numbers are unaffected, and an older loop works with a newer API.

## More calls at once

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
processes in containers of their own (`calevate-walk-*`), with stand-ins for Plivo, Exotel, Sarvam,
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
| Keep it up to read its logs, then walk again | `--keep`, then `--again --only ...`; `docker restart calevate-walk-api` picks up changed code |
| Take it down | `--down` |

Parts that ring somebody are walked between 09:00 and 21:00 IST only, as for a client; at another hour
the last lines name them as not walked. What it cannot
show is in `docs/VOICE-WORKER.md`, "What only a real account can show".

## Something is wrong

Logs are one JSON line each and hold ids, never words or numbers:
`docker compose -f compose.voice.yml logs --since 1h voice-a voice-b`.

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
| `provider_failed`, `part=hearing` or `speaking`, `usable=false` | Sarvam or Cartesia refused us or stayed down | Check that key in the console and the provider's status page. The caller was told and let go |
| `provider_failed`, `part=thinking`; calls end `provider_failed` | Gemini failed twice in a row, twice | The Gemini key, its quota, then Google's status page |
| `recording_failed`, then `gave_up` for `recording` | The store did not take the audio | The signed address has expired or the store is down. The call is billed and its transcript kept |
| `report_failed`, then `report_lost` | Our API was down for over five minutes | The API settles the call from the carrier's facts; its transcript is gone |
| `own_voice_heard`, more than now and then | The agent's voice is coming back down the line | The carrier's echo cancelling. Nothing was lost: the words were the agent's and were dropped |
| `caller_taken_as_finished`, often | A noise goes on behind callers, and they are answered late | **How sure it must be that a sound is speech** in Platform configuration, a little higher |
| `turn_not_checked` | The check of whether a caller had finished took over a second or failed. They were answered without it | Gemini's status. **Ear** instead of **Silence + check** does without it |
| `number_question_unreadable` | The phone-number list on Ops > Call words is not a pattern | Put that entry back |
| `stream_lost` | The carrier sent no audio for 20 seconds and did not close | The carrier's own status. The call was closed |
| `call_clock_failed`, `call_failed` | A defect of ours | Find the `engine_call_id` and the `exception` in the line and open an issue. Other calls are unaffected |

To hear a call for yourself with no provider and no carrier, run the tests: from `apps/voice-worker`,
`uv sync && uv run pytest -q`.
