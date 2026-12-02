# Runbook: the call loop (`apps/voice-worker`)

The process that holds our own calls when `ENGINE=pipecat`. It keeps no database and no client
data. What it does and why is `docs/VOICE-WORKER.md`.

**Nothing here has run in production yet.** The commands were run against local doubles; the steps
that need a real account say so.

## Where it runs

| | Our own server | Pipecat Cloud, Mumbai |
|---|---|---|
| Files | `compose.voice.yml`, image target `server` | `apps/voice-worker/pcc-deploy.toml`, image target `cloud` |
| Calls in one process | `MAX_CALLS` | one |
| Console, "Call service address" (`VOICE_WORKER_STREAM_URL`) | `wss://<our name>` | `wss://ap-south.api.pipecat.daily.co` |
| `VOICE_WORKER_SERVICE_HOST` | empty | `calevate-voice-worker.<organization>` |

Both read two values: `WORKER_API_BASE_URL` (our API, `https://api.calevate.tech`) and
`WORKER_API_TOKEN` (the same value as the console's `VOICE_WORKER_API_TOKEN`). Moving calls between
the two is a change of address in the console, and it takes effect on the next call.

## Start it on our own server

```
cd /var/www/calevate
sudo -u calevate sh -c 'umask 077; printf "WORKER_API_BASE_URL=https://api.calevate.tech\nWORKER_API_TOKEN=%s\n" "<the console value>" > .env.voice'
sudo -u calevate docker compose -f compose.voice.yml up -d --build
curl -fsS http://127.0.0.1:8200/healthz
```

`healthz` answers `{"status": "ok", "calls": 0, "max_calls": 20, "full": false, ...}`.

nginx must pass the websocket through and not time a call out. In the server block of the name the
carriers are given:

```
location /ws/ {
    proxy_pass http://127.0.0.1:8200;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_read_timeout 120s;
    proxy_send_timeout 120s;
    proxy_buffering off;
    access_log off;    # the address holds the call's signed claim
}
```

Both carriers stream without a pause, so 120 seconds of silence on the socket is a dead line.

## Start it on Pipecat Cloud

Needs our account there. From the repository root:

```
pipecat cloud secrets set calevate-voice-worker-secrets --region ap-south WORKER_API_BASE_URL=https://api.calevate.tech WORKER_API_TOKEN=<the console value>
pipecat cloud deploy --config-file apps/voice-worker/pcc-deploy.toml
```

## Deploy a new version without cutting a call

Our own server: `docker compose -f compose.voice.yml up -d --build`. The old container is told to
stop: it refuses new calls at once, lets the ones on finish for `VOICE_DRAIN_SECONDS` (600), says a
short goodbye to any still on, delivers their reports and leaves. **New calls are refused while it
does**, because one container owns the port. To take calls all through a deploy, run a second one
first and point nginx at it:

```
VOICE_PORT=8201 docker compose -p calevate-voice-b -f compose.voice.yml up -d --build
```

then change `proxy_pass` to 8201, `nginx -s reload`, and stop the first. Never `docker kill` it and
never shorten `VOICE_STOP_GRACE` below the drain: the calls on it end mid-word and their transcripts
are lost.

Roll back by deploying the previous image tag: `CALEVATE_IMAGE_TAG=<sha> docker compose -f
compose.voice.yml up -d`. Agents and numbers are unaffected.

## More calls at once

One process uses one CPU and no more. Raise `VOICE_MAX_CALLS` only up to the measured figure
(`docs/VOICE-WORKER.md`, "How many calls"); past it, run another container as above and share calls
between them with an nginx `upstream` using `least_conn`. `PIPECAT_MAX_CONCURRENT_CALLS` in the
console is the total, and the carrier account has a limit of its own.

## Something is wrong

Logs are one JSON line each and hold ids, never words or numbers:
`docker compose -f compose.voice.yml logs --since 1h voice-worker`.

| What you see | What it means | What to do |
|---|---|---|
| Calls connect and drop at once; `call_not_opened` | Our API did not answer, or answered something the loop cannot read | Is the API up? Were the API and the loop deployed from different versions of `voice_session.py`? |
| `call_refused`, reason `http_401` | The two tokens differ | Set `WORKER_API_TOKEN` to the console's value and restart |
| `call_refused`, reason `claim_not_ours`, `claim_expired` or `call_over` | The stream address had no claim of ours, or one for a call that is over | One: somebody found the address, nothing to do. All: the API and the loop disagree; check `VOICE_WORKER_STREAM_URL` |
| `call_refused` with any other reason | Our API's own answer (`number_unknown`, `no_agent`, `agent_off`, `not_published`, `not_set_up`) | Nothing is wrong with the loop. Where something of ours is, the API raised an alarm that says what to do |
| `call_refused_full` | `MAX_CALLS` reached | "More calls at once" |
| `not_a_call` | Something opened the socket and did not speak as a carrier | A few are scanners. Every call: the carrier changed its first message |
| `provider_failed`, `part=hearing` or `speaking`, `usable=false` | Sarvam or Cartesia refused us or stayed down | Check that key in the console and the provider's status page. The caller was told and let go |
| `provider_failed`, `part=thinking`; calls end `provider_failed` | Gemini failed twice in a row, twice | The Gemini key, its quota, then Google's status page |
| `recording_failed`, then `gave_up` for `recording` | The store did not take the audio | The signed address has expired or the store is down. The call is billed and its transcript kept |
| `report_failed`, then `report_lost` | Our API was down for over five minutes | The API settles the call from the carrier's facts; its transcript is gone |
| `stream_lost` | The carrier sent no audio for 20 seconds and did not close | The carrier's own status. The call was closed |
| `call_clock_failed`, `call_failed` | A defect of ours | Find the `engine_call_id` and the `exception` in the line and open an issue. Other calls are unaffected |

To hear a call for yourself with no provider and no carrier, run the tests: from `apps/voice-worker`,
`uv sync && uv run pytest -q`.
