# Pipecat Cloud: every REST operation, what we do with it, and the runtime contract

Read 11 Dec 2026. Research only: no call was made to Pipecat Cloud's API, and no code was changed.

**Sources, and nothing else.**

| Short name | Path | Evidence class |
| - | - | - |
| SPEC | `own-loop-findings/2026-12-11/pipecat-docs/pipecat-cloud-openapi.json`, OpenAPI 3.0.0, `info.version` 1.0.0, 191,311 bytes, sha256 `62282bd0…6911e`. The hash was recomputed here and matches `MANIFEST.json` (`openapi.sha256`). | VERIFIED-VENDOR-DOCS (mirror fetched 2026-12-11T17:41:29Z from `docs.pipecat.ai/api-reference/pipecat-cloud/rest-reference/openapi.json`) |
| D | `own-loop-findings/2026-12-11/pipecat-docs/`: the docs mirror. EP means `D/api-reference/pipecat-cloud/rest-reference/endpoint/`. | VERIFIED-VENDOR-DOCS |
| OLD | `own-loop-findings/2026-12-02/pipecat/`: the older pinned mirror, 12 Pipecat Cloud pages. | VERIFIED-VENDOR-DOCS, 2 Dec 2026 |
| CODE | this worktree, `bolna/int` at `7d018a673`. | our code |

Line numbers in D are those of the 11 Dec files. Those files carry an 8-line front-matter block that the OLD files do not have, so the same sentence sits 8 lines lower in D than in OLD.

**How the spec was checked against the docs.** Each of the 28 endpoint pages under EP embeds a YAML copy of one operation. A script parsed each copy, resolved every `$ref` and compared it field by field with SPEC, ignoring `example(s)`. All 28 were identical: no field differed, and no field was present on one side only. The script lives in the session scratchpad and is not part of the repository.

**OLD compared with D.** The 12 Pipecat Cloud pages in OLD (`pipecat-cloud_fundamentals_{agent-images,deploy,scaling,secrets}`, `pipecat-cloud_guides_{capacity-planning,generic-websocket,regions,telephony_exotel-websocket,telephony_plivo-websocket,websocket-authentication}`, and `pipecat_{deployment_telephony-in-production,telephony_plivo-websockets,telephony_exotel-websockets}`) match their D counterparts byte for byte once the front-matter block is removed. So every OLD citation in our code (`pcc-deploy.toml:5-6`, `bot.py:4`, `call_claims.py:268-269`) still points at text that is current.
- Only three OLD pages changed: `api-reference_server_services_llm_google` (the Gemini 4 thinking list), `…stt_sarvam` (which errors are treated as permanent) and `…tts_sarvam` (`dict_id`; the v3/v4-flash parameters). None of them concerns Pipecat Cloud.
- OLD held no OpenAPI spec, no REST endpoint pages and no CLI pages. `architecture`, `[build]` and `websocket_auth` in our `pcc-deploy.toml` are documented in D's CLI deploy page and are confirmed there (§4).

---

## 1. Base URLs and authentication

- **Private API.** SPEC `servers[0]` is `https://api.pipecat.daily.co/v1`, "Private API server". It is the default for every operation that has no path-level `servers`. `info.description` and `D/api-reference/pipecat-cloud/rest-reference/overview.md:28-31` say the same thing.
- **Public API.** Two path items override the base with `https://api.pipecat.daily.co/v1/public`, "Public API server":
  - `paths./{agentName}/start.servers`;
  - `paths./{serviceName}/sessions/{sessionId}/{path}.servers`.
  - Docs: `overview.md:30`; `D/pipecat-cloud/guides/session-api.md:48`.
- **Security schemes** (`components.securitySchemes`). All three are HTTP bearer tokens. The spec has no top-level `security`; it is set per operation.
  - `PrivateKeyAuth`: Dashboard > Settings > API Keys > Private.
  - `PublicKeyAuth`: Dashboard > Settings > API Keys > Public.
  - `BearerAuth`: "Authentication using a Pipecat Cloud API token". It is used only by the five `/builds*` operations, and it does not say which kind of token it means (U9).
- **Key guidance.** Public keys may start sessions and are "safe to use from client-facing servers"; private keys are server-side only (`overview.md:41-42`; `D/pipecat-cloud/fundamentals/accounts-and-organizations.md:100-123`). The security guide says public keys must still not reach end users (`D/pipecat-cloud/security/security-and-compliance.md:182-187`).
- **Error shape.** `components.schemas.ErrorResponse` is `{error: string (required), code: string (required)}`. `code` is the HTTP status as a string, or `PCC-*` (`overview.md:46-58`; `D/pipecat-cloud/fundamentals/error-codes.md`).
- **Rate limits.** SPEC declares no rate limit, no `429` and no rate-limit header on any operation. The docs mention a limit without giving any number:
  - "A `429` with the message `Rate limit exceeded. Please try again later.`" (`D/pipecat-cloud/fundamentals/active-sessions.md:300`);
  - "your account rate limit" (`accounts-and-organizations.md:123`).
  - The numbers are **UNKNOWN** (U5).

---

## 2. All 35 operations: the contract

35 operations in all: 33 under GET/POST/PUT/PATCH/DELETE, plus OPTIONS and HEAD on the session proxy. Auth shorthand: **Priv** = PrivateKeyAuth, **Pub** = PublicKeyAuth, **Bear** = BearerAuth. Base: **/v1** = private server, **/v1/public** = public server. Errors list the response codes SPEC declares. All error bodies are `ErrorResponse` unless a row says otherwise.

### 2a. Agents (private, `/v1`, Priv)

| # | Operation (pointer) | Request | Response 2xx (key fields) | Errors | Docs page |
| - | - | - | - | - | - |
| 1 | `POST /agents` `paths./agents.post` (createService) | **Body, required (`CreateServiceRequest`):**<br>• `serviceName` string, **required**, `^[a-z0-9]([-a-z0-9]*[a-z0-9])$`, max 54<br>• `image` string, or `buildId` uuid: exactly one of the two; the build must be in the same region<br>• `region` string, default `us-west`<br>• `architecture` `amd64`/`arm64`; Daily-hosted regions are `arm64` only<br>• `nodeType` (deprecated)<br>• `imagePullSecretSet`, `secretSet`: string, nullable<br>• `autoScaling{minAgents int, maxAgents int}`: default 10, max 50 outside self-hosted regions<br>• `krispViva{audioFilter tel/pro/null}`<br>• `agentProfile` `agent-1x`/`agent-2x`/`agent-3x`, default `agent-1x` (0.5 vCPU/1 GB, 1/2 GB, 1.5/3 GB)<br>• `resources{cpu, memory}`: both required inside the object; self-hosted regions only<br>• `maxSessionDuration` int, 60–14400, default 7200 | `ServiceDetailsResponse`:<br>• `name`, `region`<br>• `ready`: latest deployment validated; true even when scaled to zero<br>• `available`: can accept sessions<br>• `createdAt`, `updatedAt`<br>• `desiredDeploymentId`, `reconciledDeploymentId`<br>• `activeDeploymentId`/`activeDeploymentReady` (deprecated)<br>• `autoScaling{minReplicas, maxReplicas}`<br>• `activeSessionCount`<br>• `deployment{id, manifest, serviceId, …}`<br>• `agentProfile`, `krispViva`<br>• `currentRevision`/`previousRevision`: `{deploymentID, phase Creating/Validating/Active/Draining/Failed, readyReplicas, phaseStartedAt, health{ready, state, restartCount, replicasStarted, reason, lastExitCode, lastTerminationReason, message}, hasInfrastructureIssue}` | 400 (invalid, or the agent exists), 404 (secret set or pull secret not found), 500 | EP `agent-create.md` |
| 2 | `GET /agents` `paths./agents.get` (listServices) | Query, optional: `includeActiveDeployment` bool, `region` string | `services[]{id, name, region, desiredDeploymentId, reconciledDeploymentId, organizationId, createdAt, updatedAt, deletedAt, deployment{…}}` | 500 | EP `agent-list-all.md` |
| 3 | `DELETE /agents/{agentName}` `paths./agents/{agentName}.delete` (deleteService) | Path: `agentName`, required | `{status: "OK"}` | 404, 500 | EP `agent-delete.md` |
| 4 | `POST /agents/{agentName}` `paths./agents/{agentName}.post` (updateService) | Path: `agentName`.<br>Body, required (`UpdateServiceRequest`, no required fields): the same fields as row 1 except `serviceName` and `region`, plus `forceRedeploy` bool (default false).<br>`secretSet`: `null` removes it; omitted keeps it. | `ServiceDetailsResponse`, as row 1 | 400, 404 (agent or secret not found), 500 | EP `agent-update.md` |
| 5 | `GET /agents/{agentName}` `paths./agents/{agentName}.get` (getService) | Path: `agentName` | `ServiceDetailsResponse`, as row 1 | 404, 500 | EP `agent-list-one.md` |
| 6 | `GET /agents/{agentName}/logs` `paths./agents/{agentName}/logs.get` (getLogs) | Path: `agentName`.<br>Query, optional:<br>• `limit` int, default 10<br>• `offset` int, default 0<br>• `deploymentId`, `sessionId`, `query` (free text)<br>• `order` asc/desc, default desc<br>• `startTime`, `endTime`: Unix int | `total{value, relation eq/gte}`, `logs[]{log, timestamp, deploymentId}` | 400, 404, 500 | EP `agent-get-logs.md` |
| 7 | `GET /agents/{agentName}/sessions/{sessionId}` `paths./agents/{agentName}/sessions/{sessionId}.get` (getSession) | Path: `agentName`, `sessionId` (uuid) | `SessionResponse`:<br>• `sessionId`, `serviceId`, `organizationId`, `deploymentId`<br>• `endedAt`, `botStartSeconds`, `coldStart`<br>• `completionStatus`: e.g. `HTTP_COMPLETED`, `WS_CONNECTION_CLOSED`<br>• `createdAt`, `updatedAt`<br>• `resourceMetrics{cpuMillicoresP50/90/95/99, memoryBytesP50/90/95/99, timeseries[]{t, c, m}, …}`<br>• `meetingIds[]` | 401, 404, 500 | EP `agent-get-session.md` |
| 8 | `DELETE /agents/{agentName}/sessions/{sessionId}` `paths./agents/{agentName}/sessions/{sessionId}.delete` (stopSession) | Path: `agentName`, `sessionId` | `StopResponse{status (e.g. "terminated"), session_id uuid}` | 400 (bad id format), 401, 404 | EP `stop.md`; `active-sessions.md:326-334` |
| 9 | `GET /agents/{agentName}/sessions` `paths./agents/{agentName}/sessions.get` (getSessions) | Path: `agentName`.<br>Query, optional:<br>• `limit` default 10, `offset` default 0<br>• `deploymentId`<br>• `startTime`, `endTime`<br>• `status` active/ended/all, default all<br>• `startType` cold/warm/all<br>• `startTimeMin`, `startTimeMax` (seconds) | `total_count`, `sessions[]` (as row 7, without metrics) | 400, 404, 500 | EP `agent-get-sessions.md` |

SPEC declares no `401` on rows 1–6 or row 9, although they are secured.

### 2b. Builds (private, `/v1`, Bear)

| # | Operation (pointer) | Request | Response 2xx | Errors | Docs page |
| - | - | - | - | - | - |
| 10 | `POST /builds` `paths./builds.post` (createBuild) | Body, required: `uploadId` uuid **required**, `region` **required**, `dockerfilePath` (default `Dockerfile`) | 200 = cached build, 201 = new build. Either way: `{build{id, organizationId, status pending/building/success/failed/timeout, region, contextHash, dockerfilePath, imageUri, logsUrl, errorMessage, contextSizeBytes, imageSizeBytes, buildDurationSeconds, startedAt, completedAt, createdAt, updatedAt}, contextHash, cached}` | 400 | EP `build-create.md`. Builds are cached on (context hash, region, Dockerfile path). |
| 11 | `GET /builds` `paths./builds.get` (listBuilds) | Query: `status`, `region`, `contextHash`, `limit` 1–100 (default 20), `offset` ≥0 | `builds[]`, `total`, `limit`, `offset` | (none declared) | EP `build-list.md` |
| 12 | `GET /builds/{buildId}` `paths./builds/{buildId}.get` (getBuild) | Path: `buildId` | `{build{…}}`; status is reconciled live while in progress | 400, 404 | EP `build-get.md` |
| 13 | `GET /builds/{buildId}/logs` `paths./builds/{buildId}/logs.get` (getBuildLogs) | Path: `buildId`; query `limit` 1–10000 (default 500) | `logs[]` string (**required**), `nextToken` | 400, 404 | EP `build-get-logs.md` |
| 14 | `POST /builds/upload-url` `paths./builds/upload-url.post` (getBuildUploadUrl) | Body, required: `region` **required** | `uploadId`, `uploadUrl`, `uploadFields` (S3 POST fields, case-sensitive), `expiresAt` (15 min) | 400 (e.g. cloud build not enabled for the region) | EP `build-upload-url.md`. The context must be `.tar.gz`, **max 500 MB**. |

### 2c. Organisation properties and regions (private, `/v1`, Priv)

| # | Operation (pointer) | Request | Response 2xx | Errors | Docs page |
| - | - | - | - | - | - |
| 15 | `GET /properties` `paths./properties.get` (getProperties) | none | `properties{defaultRegion}` | 401, 500 | EP `properties-get.md` |
| 16 | `PATCH /properties` `paths./properties.patch` (updateProperties) | Body, required: `defaultRegion` string | `properties{…}`, with schema metadata | 400, 401, 500 | EP `properties-update.md`; `D/pipecat-cloud/guides/regions.md:96` |
| 17 | `GET /properties/schema` `paths./properties/schema.get` (getPropertiesSchema) | none | `properties{…}`: type, constraints, current and default values, available values | 401, 500 | **No endpoint page.** Named in `properties-get.md`'s description; the CLI equivalent is `D/api-reference/cli/cloud/organizations.md:249-264`. |
| 18 | `GET /regions` `paths./regions.get` (listRegions) | none | `regions[]{code (req), display_name (req), supported_architectures[], default_architecture, self_hosted}` | 401, 500 | EP `regions-list.md`; CLI `regions.md:35-39` lists `ap-south  Asia Pacific (Mumbai)  arm64  arm64`. |

### 2d. Secrets (private, `/v1`, Priv)

| # | Operation (pointer) | Request | Response 2xx | Errors | Docs page |
| - | - | - | - | - | - |
| 19 | `PUT /secrets/{setName}` `paths./secrets/{setName}.put` (upsertSecretSet) | Path: `setName`.<br>Body, required, oneOf:<br>• (a) `secrets[]{secretKey, secretValue}` **required**, `region`<br>• (b) `isImagePullSecret: true` **required**, `host` uri **required**, `secretValue` **required**, `region` | **202** `{status "OK", region}`. Provisioning is asynchronous, `pending` → `ready`. | 400, 401, 409 (concurrent modification: retry), 500 | EP `secret-create-update.md`; `D/pipecat-cloud/fundamentals/secrets.md:64-96` |
| 20 | `DELETE /secrets/{setName}` `paths./secrets/{setName}.delete` (deleteSecretSet) | Path: `setName` | `{status "OK"}` | 401, 404, 409 (in use by an agent), 500 | EP `secret-delete-secret-set.md` |
| 21 | `GET /secrets/{setName}` `paths./secrets/{setName}.get` (getSecretSet) | Path: `setName` | `region`, `status` pending/ready/failed/unknown, `errorMessage`, `secrets[]{fieldName}` (keys only), `source` managed/referenced | 400 (image pull secret), 401, 404, 500 | EP `secret-list-one.md` |
| 22 | `DELETE /secrets/{setName}/{secretKey}` `paths./secrets/{setName}/{secretKey}.delete` (deleteSecretFromSet) | Path: `setName`, `secretKey` | `{status "OK"}` | 401, 404, 500 | EP `secret-delete-specific-secret.md` |
| 23 | `GET /secrets` `paths./secrets.get` (listSecretSets) | none | `sets[]{name, type secret/imagePullSecret, region, status, errorMessage, source}` | 401, 500 | EP `secret-list-all.md` |

### 2e. Public API (`/v1/public`, Pub)

| # | Operation (pointer) | Request | Response 2xx | Errors | Docs page |
| - | - | - | - | - | - |
| 24 | `GET /{serviceName}/sessions/{sessionId}/{path}` `paths./{serviceName}/sessions/{sessionId}/{path}.get` (sessionProxyGet) | Path, all required: `serviceName`, `sessionId` (uuid), `path` (a route the bot defines on `pipecatcloud_system.app`) | The bot's own response, passed through | 400 (deployment not available, `PCC-1001` example); 401; 404; **410** session ended (`endedAt`, `endState`: completed/ended_before_agent_start/agent_start_timeout/terminated/agent_error/start_refused/unknown); 500; 502 (bot unreachable, or a redirect that is not followed); 503 (region unreachable, `Retry-After`); 504 (timeout). 502, 503 and 504 can also be the bot's own response, passed through. | EP `session-proxy.md`. Headers forwarded except `host`, `content-length`, `authorization`; `accept-encoding` is forced to `identity`; at most 5 same-server redirects; base image ≥0.1.2. Guide: `D/pipecat-cloud/guides/session-api.md`. |
| 25 | `POST …/{path}` `paths./{serviceName}/sessions/{sessionId}/{path}.post` (sessionProxyPost) | As row 24, plus an optional `application/json` body | as 24 | as 24 | `session-proxy.md` names the method in prose only (its YAML is the GET); `session-api.md:57-59` |
| 26 | `PUT …/{path}` `….put` (sessionProxyPut) | as 25 | as 24 | as 24 | as 25 |
| 27 | `PATCH …/{path}` `….patch` (sessionProxyPatch) | as 25 | as 24 | as 24 | as 25 |
| 28 | `DELETE …/{path}` `….delete` (sessionProxyDelete) | as 24 (no body) | as 24 | as 24 | as 25 |
| 29 | `OPTIONS …/{path}` `….options` (sessionProxyOptions) | as 24 | 200, no schema | as 24 | as 25 |
| 30 | `HEAD …/{path}` `….head` (sessionProxyHead) | as 24 | 200, no schema | as 24 | as 25 |
| 31 | `POST /{agentName}/start` `paths./{agentName}/start.post` (startService) | Path: `agentName`.<br>Body, required (`StartRequest`, no required fields):<br>• `createDailyRoom` bool (default false)<br>• `dailyRoomProperties`, `dailyMeetingTokenProperties`: objects<br>• `enableDefaultIceServers` bool<br>• `transport` daily/webrtc/websocket/moq<br>• `body`: object; max 1 MB, or **4 KB for websocket**. With `websocket`, it is returned base64 only when the agent uses `websocket_auth = "token"`. | `token` (HMAC; websocket only), `wsUrl`, `body` (base64), `dailyRoom`, `dailyToken`, `sessionId`, `moq{…}`, `iceConfig{iceServers[]}` | 400, 401, 409 (the deployment is still settling: retry with backoff) | EP `start.md`; `active-sessions.md`; `D/pipecat-cloud/guides/websocket-authentication.md` |

### 2f. Projects, environments and previews (private, `/v1`, Priv). These need a connected GitHub repository.

| # | Operation (pointer) | Request | Response 2xx | Errors | Docs page |
| - | - | - | - | - | - |
| 32 | `PUT /agents/{agentName}/parent` `paths./agents/{agentName}/parent.put` (linkEnvironment) | Path: `agentName`.<br>Body, required: `parent` **required**, `environmentName` **required** (max 50) | `{serviceName, parent, environmentName}` | 400 (reserved name, region mismatch, self-link), 404, 409 (would nest; name taken; previews on; agent is a PR preview), 500 | EP `agent-link-environment.md` |
| 33 | `DELETE /agents/{agentName}/parent` `paths./agents/{agentName}/parent.delete` (unlinkEnvironment) | Path: `agentName`. Idempotent. | as 32 | 404, 409 (PR preview), 500 | EP `agent-unlink-environment.md` |
| 34 | `PUT /agents/{agentName}/previews` `paths./agents/{agentName}/previews.put` (updatePreviewSettings) | Path: `agentName`.<br>Body, required: `secretSet` string\|null **required** (max 255), `botPullRequests` bool | `{secretSet, botPullRequests}` | 400 (no GitHub repository; set in another region), **403** (organisation suspended), 404, 409 (agent is an environment; set not ready), 500 | EP `agent-previews.md`; `D/pipecat-cloud/guides/pr-previews.md` |
| 35 | `PUT /agents/{agentName}/watch-paths` `paths./agents/{agentName}/watch-paths.put` (updateWatchPaths) | Path: `agentName`.<br>Body, required: `watchPaths[]` string **required**. Empty clears them; `!` excludes; `?`, braces and a trailing `/` are refused. | `{watchPaths[]}` | 400, 404, 409 (agent is an environment), 500 | EP `agent-watch-paths.md` |

Some CLI features have **no operation in SPEC**: deployment history (`D/api-reference/cli/cloud/project.md:195`), agent profiles (`:911-1020`), public API keys and registry keys (`organizations.md:53-227`), region register/enroll/delete (`regions.md:43-219`), spend limit (`spend-limit.md`) and referenced secrets (`secrets.md:305`). Which routes the CLI calls for them is **UNKNOWN** (U11). Webhook endpoints are managed in the dashboard only: "There is no CLI command or API-key-authenticated REST route" (`D/pipecat-cloud/guides/webhooks.md:20-23`).

---

## 3. What our code does with each operation today, and whether Calevate needs it

**Code today: every one of the 35 is "not used".**

The evidence is a grep of `apps/`, `packages/`, `scripts/`, `infra/`, `.github/` and `compose*.yml` for `pipecat.daily.co`, `pipecatcloud`, `pipecat_cloud`, `PIPECAT_API`, `PCC_` and `/v1/public`:
- No request to `api.pipecat.daily.co/v1`, or to `/v1/public` there, exists anywhere.
- The only `pipecat.daily.co` strings are the gateway placeholder `wss://ap-south.api.pipecat.daily.co` (`apps/api/ops/config_catalog.py:2615`) and prose.
- Every `/v1/public` hit is our own API's public routes (rate card, signup terms, status).
- `scripts/` and `infra/` hold no Pipecat Cloud deploy script.
- Deployment is designed to run through the CLI: `pipecat cloud deploy --config-file apps/voice-worker/pcc-deploy.toml` (`apps/voice-worker/pcc-deploy.toml:3`). Its comment says "Never applied: it waits for our account there" (`:6`).

The "Code next to it" column names the code that today stands in for the operation, or would call it.

"Account" marks anything that only means something once the founder's Pipecat Cloud account exists, with billing credentials (`PCC-1004`, `error-codes.md:25-29`), public and private keys, and the organisation ID used in `serviceHost`.

| # | Operation | Code next to it | Need | Purpose | Account |
| - | - | - | - | - | - |
| 1 | createService | `pcc-deploy.toml:8-27` (through the CLI) | **Needed once** | Deploy. The CLI does it; REST only if we automate the deploy. | yes |
| 2 | listServices | — | Optional | Inventory; confirming that `calevate-voice-worker` is the only agent. | yes |
| 3 | deleteService | — | Out (manual only) | Teardown. Irreversible; active sessions are not stopped (`active-sessions.md:334`; `deploy.md:192-203`). | yes |
| 4 | updateService | — | **Needed** | Deploys, `min/maxAgents` changes, `maxSessionDuration`, and `forceRedeploy` after a secret changes (`secrets.md:57-62`). CLI or REST. | yes |
| 5 | getService | `apps/api/engine/loop_health.py:58-59` returns `"hosted"` without asking anything, and `:91-92` maps that to `takes_calls` | **Needed for health and scaling** | `ready`/`available`/`currentRevision.health`/`activeSessionCount`/`autoScaling.maxReplicas` are the only programmatic view of whether the loop can take a call and how full it is. Today the dial gate is blind on Pipecat Cloud (M5). | yes |
| 6 | getLogs | `apps/voice-worker/voice_worker/logs.py` (format only) | Optional | Operator debugging; 30-day retention (`D/pipecat-cloud/fundamentals/logging.md:58`). | yes |
| 7 | getSession | — (the loop never reads `runner_args.session_id`) | Optional | Per-call `coldStart`, `botStartSeconds`, `completionStatus`, CPU and memory percentiles: the cold-start and sizing check (U13). It needs the session ID reported to our API, which is not done today. | yes |
| 8 | stopSession | `voice_worker/call.py:331-333` handles an outside cancel ("how Pipecat Cloud stops a session") | Optional backstop | Stopping a stuck session. The call is already hung up through Plivo (`plivo_orphan_hang_up`, `calevate_shared/config.py:628-630`); this ends the billed session too. It needs the session ID. | yes |
| 9 | getSessions | — | **Recommended** | Active-session view: `status=active` gives the count of calls on the platform, our only capacity reading there besides #5. | yes |
| 10–14 | builds | `pcc-deploy.toml:25-27` `[build]` (the CLI runs this flow) | Out (CLI covers it) | REST only if CI runs builds without the CLI. Bear token type UNKNOWN (U9). | yes |
| 15 | getProperties | — | One-time check | Is `defaultRegion` `ap-south`? | yes |
| 16 | updateProperties | — | One-time (CLI or dashboard) | Set `defaultRegion = ap-south`, so a secret set made without `--region` does not land in `us-west` (`secrets.md:100`), where the agent cannot use it (`regions.md:49-51`). | yes |
| 17 | getPropertiesSchema | — | Out | Nothing to discover beyond `defaultRegion`. | yes |
| 18 | listRegions | `pcc-deploy.toml:13-15` assumes `ap-south`/`arm64` | One-time check | Confirm `ap-south` and `arm64` for the account (CLI `regions.md:38` already documents both). | yes |
| 19 | upsertSecretSet | `pcc-deploy.toml:9-11` names `calevate-voice-worker-secrets` | **Needed** | Secrets sync: `WORKER_API_BASE_URL`, `WORKER_API_TOKEN` (`voice_worker/settings.py:22-28`). Rotating `voice_worker_api_token` in the console (`calevate_shared/config.py:651-654`) has no path to Pipecat Cloud today (M6). | yes |
| 20 | deleteSecretSet | — | Out (manual) | Teardown only. | yes |
| 21 | getSecretSet | — | **Needed with #19** | Poll until `status=ready` before deploying; otherwise the deploy gets 409 (`secrets.md:80-96`). | yes |
| 22 | deleteSecretFromSet | — | Out | Never needed: the set holds two keys. | yes |
| 23 | listSecretSets | — | Optional | Audit region and status. | yes |
| 24–30 | session proxy (7) | — (the bot defines no `pipecatcloud_system.app` routes) | **Out of scope** | Mid-call control already goes bot → our API (`/v1/worker/engine-actions/**`). Nothing calls into the bot. | — |
| 31 | startService | `voice_worker/measure.py:890-903` builds a `/ws/generic` URL by hand and never calls `/start` | **Out today** | Plivo's stream starts the session at the gateway (`plivo-websocket.md:30`). Needed only if we move to `websocket_auth = "token"`; then it must run in voice-runtime's Plivo answer handler with the public key (`websocket-authentication.md:123-166`). | yes |
| 32–33 | link/unlink environment | — | Out | GitHub environments; we deploy from the repository root with the CLI. A staging environment is possible later, and is the founder's call. | yes |
| 34 | updatePreviewSettings | — | Out | PR previews need the GitHub integration. | yes |
| 35 | updateWatchPaths | — | Out | GitHub push-to-deploy only. | yes |

**Count.**
- Needed: 6 (#1, #4, #5, #19, #21, plus #9 recommended).
- One-time checks: 3 (#15, #16, #18).
- Optional: 5 (#2, #6, #7, #8, #23).
- Out of scope: 21 (#3, #10–14, #17, #20, #22, #24–30, #31, #32–35).
- Used today: 0.

---

## 4. The runtime contract on Pipecat Cloud, compared with ours

**Status key.** **OK** = matches. **MISMATCH** = conflicts with a documented requirement or recommendation. **RISK** = depends on an undocumented behaviour. **UNKNOWN** = the sources do not say.

| # | Contract item | What the source says (cited) | Ours (cited) | Status |
| - | - | - | - | - |
| R1 | Entrypoint | `bot.py` with `async def bot(...)`; no `CMD`; the base image runs it (`D/pipecat-cloud/fundamentals/agent-images.md:73-78`). Reserved routes on the base image: `/bot`, `/ws`, `/api/offer`, `/whatsapp`, `/readyz`, `/livez` (`:124-140`; `session-api.md:273`). | `apps/voice-worker/bot.py:29` `async def bot(runner_args: WebSocketRunnerArguments)`; the Dockerfile's `cloud` stage has no `CMD` (`Dockerfile:52-66`); the bot defines no routes. | OK |
| R2 | pipecat-ai version | ≥0.0.78; below 0.0.91 is deprecated (`agent-images.md:76,84-98`). | `pipecat-ai[sarvam]==1.17.0` (`apps/voice-worker/pyproject.toml:12`; `uv.lock:885-886`). | OK |
| R3 | Session arguments | `WebSocketRunnerArguments`: `session_id`, `websocket` (`D/api-reference/pipecat-cloud/sdk-reference/session-arguments.md:86-106`). `args.body` is shown for WebSocket sessions in `active-sessions.md:208-216` and `generic-websocket.md:64`. The pipecat-ai 1.17.0 wheel is a dependency of our code, not a vendor doc; its `RunnerArguments` declares `body` (`pipecat/runner/types.py:175`). | Reads `runner_args.body` and `.websocket` (`bot.py:34-39`); never `session_id`. | OK for the type. Whether `body` is filled on `/ws/plivo`: see R8. |
| R4 | Base image | `dailyco/pipecat-base:latest-py3.12` is a valid tag (`agent-images.md:209`). The docs recommend pinning a **version** tag (`:233-238`). Features gated by base version: `readyz()` ≥0.1.14 (`health-checks.md:21-22`); session-duration enforcement inside the bot ≥0.1.27 (`active-sessions.md:344-349`); the long-body fix ≥0.1.14 (`generic-websocket.md:120`). | `FROM dailyco/pipecat-base:latest-py3.12@sha256:e11c2b23…` (`Dockerfile:52`). | **RISK/UNKNOWN**: pinned by digest, so it is stable, but which base version that digest is cannot be read from the sources. The three version gates are unverified (U7). |
| R5 | Reserved `/app` | "**Avoid copying files to `/app`** … Writing to `/app` may overwrite critical system files" (`agent-images.md:114-122`). | `UV_PROJECT_ENVIRONMENT=/app/.venv uv sync … --inexact` writes our dependencies into the base image's `/app/.venv` (`Dockerfile:60-63`). The cloud stage sets no `WORKDIR`, so `COPY … voice_worker` and `COPY … bot.py` land in the base image's WORKDIR (`Dockerfile:65-66`), which the sources do not name. | **MISMATCH** with the stated rule. Whether `/app/.venv` is the interpreter the base image runs is UNKNOWN. The docs' own Dockerfile runs `uv sync` with no target and never names `/app` (`agent-images.md:25-45`). |
| R6 | Architecture | Daily-hosted regions are `arm64` (`D/pipecat-cloud/guides/regions.md:42`; `agent-images.md:277-281`); amd64 is rejected with `PCC_INVALID_IMAGE_PLATFORM` (`error-codes.md:57-63`). The `architecture` key needs `pipecatcloud` ≥1.2.0 (`D/api-reference/cli/cloud/deploy.md:126-133,395-401`). | `architecture = "arm64"` (`pcc-deploy.toml:15`). `Dockerfile:9-10` says every base is a multi-arch index. | OK in config. That the pinned digest is multi-arch is UNVERIFIED here (U10). The CLI version requirement is an operator note. |
| R7 | Region | `ap-south` is Asia Pacific (Mumbai), Daily-hosted (`regions.md:39`; CLI `regions.md:38`). Agents run, and their logs are stored, in their region. **Account, billing, session records and other control-plane data are stored in the US** (`security-and-compliance.md:205`). | `region = "ap-south"` (`pcc-deploy.toml:13`); the placeholder `wss://ap-south.api.pipecat.daily.co` (`config_catalog.py:2615`; `docs/DEPLOYMENT.md:1989`). | OK. **Note for legal**: session records sit in the US (compare `apps/api/legal/catalogue.py:292`). |
| R8 | Plivo gateway URL | `wss://{region}.api.pipecat.daily.co/ws/plivo?serviceHost=AGENT_NAME.ORGANIZATION_NAME` (`D/pipecat-cloud/guides/telephony/plivo-websocket.md:105`; `telephony/overview.md:26`; `regions.md:77`). `ORGANIZATION_NAME` is the **Organization ID** column (`plivo-websocket.md:60`). `?body=` is documented **only for `/ws/generic`**: base64 JSON, URL-encoded (the `+` warning implies the standard alphabet), max 4 KB (`generic-websocket.md:64,118`). | `stream_address` builds `{voice_worker_stream_url}/ws/plivo?body=<base64url JSON {c,s}>&serviceHost=<host>[&sample-rate=…]` (`apps/api/reliability/call_claims.py:264-293`; `urlsafe_b64encode` at `:288`). The loop decodes it with `urlsafe_b64decode` when it is a string, or takes a dict as the gateway's decode (`voice_worker/carrier.py:58-69`). The settings patterns are `^wss://[^\s?]+$` and `^([a-z0-9-]+\.[a-z0-9-]+)?$` (`calevate_shared/config.py:643-650`). | Host, path and `serviceHost`: OK. **RISK (M4)**: that `/ws/plivo` passes `body` (or `sample-rate`) to `runner_args.body` is undocumented; `call_claims.py:271` states it as fact without a source. The alphabet differs (urlsafe vs standard), so a claim whose encoding contains `-` or `_` could fail at the gateway, intermittently. `measure.py:902` uses the standard alphabet. |
| R9 | Plivo `<Stream>` XML | `<Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-mulaw;rate=8000">` (`plivo-websocket.md:88`). | Identical attributes, plus `statusCallbackUrl` and a `<Redirect>` (`apps/voice-runtime/carrier_routes.py:189-192`). | OK |
| R10 | Who started the socket | "All WebSocket messages are forwarded to your bot" (`plivo-websocket.md:30`). Upgrade headers and the original path are not mentioned. | On Pipecat Cloud the bot does not check Plivo's signature (`sees_the_carrier` is True only in `serve.py:216`); only our claim is checked (`docs/VOICE-WORKER.md:352-354`). The carrier is told from the first message, because the path is assumed to be lost (`carrier.py:105-108`). | UNKNOWN (U2). The design survives either answer: the claim is checked whatever the gateway forwards. |
| R11 | `websocket_auth` | `none` is the default; `token` needs `/start` (`deploy.md:101`). Omitted, a redeploy resets it to `none` (CLI `deploy.md:425-431`). The security guide says keep `none` for Plivo (`security-and-compliance.md:144`). A token is valid for 5 minutes and only once (`websocket-authentication.md:117-121`). | `websocket_auth = "none"`, set explicitly (`pcc-deploy.toml:17`). | OK. **Consequence**: anyone who learns the gateway URL and our `serviceHost` can open a session. Our claim check refuses the call, but whether that session is billed is UNKNOWN. With `token`, where the token goes on a `/ws/plivo` URL is undocumented (U4). |
| R12 | Agent profile | `agent-1x` is 0.5 vCPU / 1 GB, "Best for voice agents" (`deploy.md:121`; SPEC `CreateServiceRequest.agentProfile`). | `agent_profile = "agent-1x"` (`pcc-deploy.toml:12`). | OK as config. Whether 0.5 vCPU carries our loop is UNKNOWN until an account exists (`docs/VOICE-WORKER.md:381-382`; U13). |
| R13 | Scaling and concurrency | One session per instance (`D/pipecat-cloud/fundamentals/scaling.md:25-31`). `max-agents` defaults to 10; the cap is 50 without the increase form (`error-codes.md:83`; SPEC `autoScaling.maxAgents`). A full pool gives **429 `PCC-AGENT-AT-CAPACITY`** on `/start` (`active-sessions.md:264`), and on `/ws/generic` a close with **1011** "Concurrency limit reached" (`generic-websocket.md:126`). A cold start is about 10 s at best; the session waits about 2 min, then is dropped (`scaling.md:126,143,151-153`). After a session ends the instance has a 5-minute cooldown (`capacity-planning.md:57-64`). | `min_agents = 1`, `max_agents = 10` (`pcc-deploy.toml:19-23`). Our API treats a hosted loop as always `takes_calls`, with `max_calls = 0` (`loop_health.py:58-59,90-95`), so per-business share (`own_loop_places_per_business_pct`) and the full-loop wait never engage on Pipecat Cloud. | **MISMATCH (M5)**: the 11th simultaneous call is dialled anyway. What `/ws/plivo` does when the pool is full, and what a Plivo caller hears during a cold start, are UNKNOWN (U3). #5/#9 would supply the numbers. |
| R14 | Session duration | Default 7200 s, range 60–14400; at the limit `bot()` is cancelled with no goodbye (SPEC `maxSessionDuration`; `active-sessions.md:336-351`). Changing it redeploys (`:379-383`). | Not set (`pcc-deploy.toml`), so 7200. Outside cancellation is handled (`call.py:331-333`). After the call, `settle` can take up to `RECORDING_PATIENCE_S` 300 s (`call.py:73`) plus `REPORT_BUDGET_S`, which is about 423.5 s computed from `api_client.py:59-64`. | OK functionally. Billing counts "time spent tearing down the agent" (`active-sessions.md:389-393`), so settle time is billed. This is an inference from that text, not a stated rule. |
| R15 | Shutdown and redeploy | `SHUTDOWN_TIMEOUT` defaults to 7200 (`agent-images.md:153`). A redeploy leaves running sessions on the old image (`deploy.md:167-178`). Scaling-only or secret-only changes do not replace instances; use `--force` (`deploy.md:180-182`). | `bot.py` has no drain of its own (docstring `:3-5`). `serve.py`'s drain applies only to our own server. | OK |
| R16 | Health and readiness | `/readyz` returns 200 by default and can be overridden with `bot.readyz()` (base ≥0.1.14); `/livez` always returns 200 (`health-checks.md:24-74`). Not-ready stops new sessions only (`:37-44`). | No `readyz()` in `bot.py`. Our `/healthz` exists only in `serve.py:175-183`, and the API does not probe a hosted loop (`loop_health.py:58`). | Gap, not a conflict. A `readyz()` that returns not-ready while `ApiClient.standing()` ≠ ok would keep calls off a loop that cannot reach our API. That is a suggestion only. |
| R17 | Secrets | A set lives in one region and has a globally unique name; it is created in the org default region (`us-west`) unless `--region` is given (`secrets.md:98-111`). It must be `ready` before a deploy (409 otherwise; `:64-96`). Values arrive as environment variables (`:269-296`). Changes need `deploy --force` (`:57-62`). Daily cluster admins can read the values (`:31`). | `secret_set = "calevate-voice-worker-secrets"`, intended to hold `WORKER_API_BASE_URL` and `WORKER_API_TOKEN` only (`pcc-deploy.toml:9-11`). `WorkerSettings` has no env prefix, so those names bind (`voice_worker/settings.py:22-28`). | OK. **MISMATCH (M6)**: a rotation of `voice_worker_api_token` in the console does not reach the set or force a redeploy; until it does, the loop holds a stale secret and our API refuses it. Operator step: create the set with `--region ap-south`. |
| R18 | Image pull secrets | Not needed with cloud builds (`secrets.md:230-234`). | A cloud build through `[build]` (`pcc-deploy.toml:25-27`); no `image`, no `image_credentials`. | OK |
| R19 | Cloud build | If a `.dockerignore` exists it is used **instead of** the default exclusions (`D/pipecat-cloud/guides/cloud-builds.md:61`). Context max 500 MB (`build-upload-url.md`). `[build] context_dir` and `dockerfile` are documented keys (CLI `deploy.md:484-504`). The docs' own Dockerfile uses `RUN --mount=type=cache` (`agent-images.md:38-41`). | Repo-root `.dockerignore` excludes `.git`, `.env*`, `.claude`, `node_modules`, `tests`, `docs`, `*.md`, `bolna-findings`, `own-loop-findings`. Here, `du` of the tree without `.git`, `node_modules` and `.venv` is 207 MB, an upper bound. `Dockerfile:8` says Pipecat Cloud "builds the last stage and takes no `--target`". | OK on keys and size. That the cloud build uses the **last** stage, and whether `# syntax=` on `Dockerfile:12` takes effect, are UNKNOWN in the sources (U8). |
| R20 | What the deployment publishes | `PIPECAT_LOG_LEVEL` defaults to **DEBUG** (`agent-images.md:148`; `logging.md:26-34`). Unless `PCC_WITHHOLD_CONTENT` is set, the deployment **publishes transcripts, error messages, and function call arguments and results to Pipecat Cloud**. That setting "Doesn't change the agent's logs" (`agent-images.md:152`). stdout and stderr are stored by Pipecat Cloud and kept 30 days (`security-and-compliance.md:209`; `logging.md:56-58`). | The Dockerfile's cloud stage sets neither variable (`Dockerfile:53-57`). `voice_worker/logs.py` strips library messages from **logs** only (`:1-6,21-23`), so it does not cover what the base image publishes. | **MISMATCH (M2)** with hard rule 6, and with what our privacy pages say about subprocessors: transcript text would reach a vendor store. `ENV PCC_WITHHOLD_CONTENT=true`, and `PIPECAT_LOG_LEVEL=INFO` or stricter, close it per the docs. |
| R21 | Import-time work | Module-level code in `bot.py` runs before the instance accepts a session (`scaling.md:158`). | `warm_up()` at import (`bot.py:25-26`). | OK; that is the intended place. |
| R22 | Pricing | The docs only link to `daily.co/pricing/pipecat-cloud` (`active-sessions.md:26,387`; `scaling.md:139`; `introduction.md:97`). Billing is active **and** reserved session minutes, to the second, billed per minute; one warm instance is 1,440 reserved minutes a day (`scaling.md:261-293`). Krisp VIVA: the first 10,000 minutes a month are free, then $0.0015 a minute (`D/pipecat-cloud/guides/krisp-viva.md:149-156`). | `PIPECAT_CLOUD_USD_PER_MIN = Decimal("0.01")` with source `daily.co/pricing/pipecat-cloud` (`apps/api/billing/own_stack_costs.py:37-38,70-86`). Reserved minutes from `min_agents = 1` are not modelled. Krisp is not enabled (no `[krisp_viva]`). | **UNKNOWN (M7)**: the $0.01 figure cannot be verified from these sources (hard rule 11), and the reserved-minute cost is missing from the floor. |
| R23 | Billing, keys, organisation | Billing credentials are required to deploy or start (`PCC-1004`, `error-codes.md:25-29`); a missing public key gives `PCC-1002` (`:19-23`). | — | Account: the founder must set these up. |
| R24 | Agent name | `^[a-z0-9]([-a-z0-9]*[a-z0-9])$`, max 54, **globally unique across regions** (SPEC `serviceName`; `regions.md:48`). | `calevate-voice-worker` (`pcc-deploy.toml:8`). | OK on format. Availability is UNKNOWN until the account exists (U14). |
| R25 | Body size | WebSocket bodies are at most 4 KB of JSON; over that, 413 (`active-sessions.md:232-243`). | Our Plivo body is `{"c": claim, "s": signature}` (`call_claims.py:287`). The size of a claim is not measured here; it is very likely well under 4 KB, but that is not verified. | OK in practice, not measured. |

### Mismatches, in one list

- **M1** (R5): our dependencies are installed into `/app/.venv`, inside the reserved `/app`. The Dockerfile cloud stage also has no `WORKDIR`.
- **M2** (R20): `PCC_WITHHOLD_CONTENT` is unset and the log level defaults to DEBUG. Transcripts and function arguments would be published to Pipecat Cloud.
- **M3** (R4): the base image is pinned by digest of `latest-py3.12`, not by a version tag. The base version, and with it three feature gates, cannot be verified.
- **M4** (R8): the Plivo claim rides in `?body=` on `/ws/plivo`, which is documented only for `/ws/generic`. It is also base64url-encoded, where the docs imply standard base64. `call_claims.py:271` asserts the pass-through without a source.
- **M5** (R13): the dial gate treats a hosted loop as always free, while `max_agents = 10` with one call per instance. No capacity reading is taken from #5/#9, and the 1011 or 429 refusal is not handled.
- **M6** (R17): nothing syncs a `voice_worker_api_token` rotation to the Pipecat Cloud secret set, or runs `forceRedeploy`.
- **M7** (R22): `PIPECAT_CLOUD_USD_PER_MIN = 0.01` is unverifiable from these sources, and reserved minutes (`min_agents = 1`, 1,440 a day) are not counted.

---

## 5. Doc statements that contradict SPEC, and doc-internal conflicts

- **C1. `/start` errors.** SPEC `paths./{agentName}/start.post.responses` declares only 200, 400, 401 and 409. The docs document four more:
  - **429 `PCC-AGENT-AT-CAPACITY`** (`active-sessions.md:264-278`; `scaling.md:89,109,127`; `error-codes.md:77-83`);
  - **413** Payload Too Large (`active-sessions.md:237`);
  - **429 "Rate limit exceeded"** (`active-sessions.md:300`);
  - `PCC-1002` and `PCC-1004` (`error-codes.md:19-29`).
- **C2. Deploy with a non-ready secret set.** The docs say it is rejected with **HTTP 409** (`secrets.md:82-85`; `error-codes.md:85-91`; CLI `deploy.md:70-73`). SPEC's create and update operations (`paths./agents.post`, `paths./agents/{agentName}.post`) declare no 409. Only `upsertSecretSet`'s own description repeats the rule.
- **C3. Default region for a new agent.** SPEC `CreateServiceRequest.region` says "If not specified, defaults to `us-west`" (spec line 3722). The docs say the **organisation's default region**, settable through `PATCH /properties` (`regions.md:96`; `deploy.md:44`; CLI `deploy.md:137-139,361-362`).
- **C4. listRegions auth.** Its description says "Clerk authentication or a Private API key" (spec line 1982); its `security` lists `PrivateKeyAuth` only.
- **C5. Session arguments.** `session-arguments.md:86-106` lists no `body` on WebSocket session arguments. `active-sessions.md:208-216` and `generic-websocket.md:64` use `args.body`. The 1.17.0 code has it.
- **C6. Telephony and `websocket_auth`.** `security-and-compliance.md:144` says "Keep `"none"` for telephony providers that connect directly (Twilio, Plivo, etc.)". `websocket-authentication.md:123-166` describes token auth for those same providers through the answer webhook.
- **C7. Region codes in webhooks.** `webhook-events.md:99,142,231` show `"region": "us-west-2"`. Region codes elsewhere are `us-west` (`regions.md:36`; SPEC `Region.code` example).
- **C8. Spec-internal inconsistency.** `getSession` and `stopSession` declare 401; the other agent operations and `listBuilds` declare none, although all are secured.
- **C9. Wording on delete, not a hard contradiction.** SPEC `deleteService`: "Permanently removes an agent and its associated Kubernetes resources". The docs say active sessions keep running after a delete (`active-sessions.md:334`; `deploy.md:203`).

## 6. What the sources leave UNKNOWN

- **U1.** Whether `/ws/plivo` hands a `?body=` query value to `runner_args.body`, decoded or raw, and which base64 alphabet it accepts.
- **U2.** Whether `/ws/plivo` forwards other query parameters (`sample-rate`), the original path, or Plivo's `X-Plivo-Signature-*` upgrade headers to the bot.
- **U3.** What `/ws/plivo` does when the pool is full (the documented 1011 is for `/ws/generic`), and what the carrier experiences during a cold start of up to about 2 minutes.
- **U4.** Where a `websocket_auth = "token"` token goes on a `/ws/plivo?serviceHost=` URL. `/start` returns a `/ws/generic/…` `wsUrl`.
- **U5.** REST API rate-limit numbers, and whether any rate-limit header exists.
- **U6.** The per-minute price for `agent-1x`, active and reserved. Only a link is given.
- **U7.** The base-image version behind our pinned digest; the base image's `WORKDIR`; and whether `/app/.venv` is the runtime interpreter's environment.
- **U8.** Whether cloud builds build the last stage (no `--target` option is documented) and run BuildKit, so that `# syntax` and `--mount` take effect.
- **U9.** Which credential `BearerAuth` on `/builds*` accepts: private key, PAT (`pcc_pat_…`) or CLI session token.
- **U10.** Whether the pinned `pipecat-base` digest is a multi-architecture index that includes `linux/arm64`.
- **U11.** The REST routes behind the CLI-only features: deployments list, profiles, API keys, spend limit, region registration.
- **U12.** Whether a telephony (`/ws/plivo`) session emits the `session.started` webhook. The docs cover only `/start` and the WebSocket token case (`webhook-events.md:213`).
- **U13.** Whether `agent-1x` (0.5 vCPU) carries one call of our loop within the latency target.
- **U14.** The availability of the agent name `calevate-voice-worker` and the founder's organisation ID.

---

## 7. What branch `pipecat/cloud` closed (12 Dec 2026)

Everything below is switchable: while the console setting `voice_worker_runs_on` is `own_server`
(the default) nothing in Calevate calls Pipecat Cloud (`apps/api/engine/pipecat_cloud.py:
PipecatCloud.__init__` refuses with `pipecat_cloud_not_in_use`; test
`tests/pipecat_cloud_test.py::test_on_our_own_server_nothing_asks_pipecat_cloud`).

**Corrections to rows above, from a primary source read 11 Dec 2026 (Docker Hub registry API,
public, no account):**
- R4 / M3 / U7 / U10: our pinned digest `sha256:e11c2b23…` is the tag `0.4.5-py3.12` (pushed
  2026-11-30). It is an OCI image index with `linux/amd64` and `linux/arm64`. The arm64 image's
  config sets `WORKDIR /app`, `PATH=/app/.venv/bin:…`, `IMAGE_VERSION=0.4.5`, `CMD … exec python
  app.py`, and its history runs `uv sync --locked --no-install-project --no-dev` in `/app`. So the
  base is ≥0.1.27 (all three version gates of R4 hold), the runtime interpreter is
  `/app/.venv`, and the docs' own Dockerfile (`agent-images.md:25-45`) installs into that same
  environment. The Dockerfile now names the tag with the digest.
- R5 / M1 is therefore not "our dependencies in the wrong place": `/app/.venv` is where the base
  runs and where their example installs. What the reserved-path rule protects is the base's own
  files; the Dockerfile now bind-mounts our manifests instead of copying them, keeps the base's
  packages (`--inexact`) and fails the build on a broken requirement (`uv pip check`).
- `Dockerfile:12`'s `# syntax=` directive came after comments, where BuildKit ignores it; it is now
  line 1.

| Row | Closed by | Test |
| - | - | - |
| M2 / R20 | `apps/voice-worker/Dockerfile` cloud stage: `PCC_WITHHOLD_CONTENT=true`, `PIPECAT_LOG_LEVEL=INFO` | gate P-3 (a real account) |
| M3 / R4 / U7 / U10 | `Dockerfile` `FROM dailyco/pipecat-base:0.4.5-py3.12@sha256:e11c2b23…` | gate P-2 |
| M1 / R5 | `Dockerfile` bind mounts, `WORKDIR /app`, `--inexact`, `uv pip check` | gate P-2 |
| M4 / R8 / U1 / U2 / U4 | `apps/api/reliability/call_claims.py::stream_address`: Plivo on Pipecat Cloud goes to `/ws/generic/{agent}.{org}?body=<standard base64>`; Exotel to `/ws/exotel?serviceHost=` per its guide; the unsourced pass-through sentence is gone; body ≤ 4 KB enforced (`BODY_MAX`) | `tests/call_claims_test.py::test_on_pipecat_cloud_plivo_streams_to_the_generic_endpoint_of_our_agent` and the four beside it; gate P-4 |
| #1 createService | `PipecatCloud.create_service`, `POST /v1/ops/pipecat-cloud/agent` | `test_each_route_goes_to_its_documented_path` |
| #2 listServices | `PipecatCloud.list_services`, `GET /v1/ops/pipecat-cloud/account` | same; `test_the_ops_page_reads_and_writes_behind_step_up_and_audits` |
| #4 updateService | `PipecatCloud.update_service`, `PUT /v1/ops/pipecat-cloud/scaling`, secret sync's `forceRedeploy` | same; `test_a_secret_reaches_the_loop_only_once_ready_and_redeployed` |
| #5 getService, #9 getSessions / M5 / R13 | `engine/loop_health.read_hosted_health` (calls = active sessions, most = `maxReplicas`); the dial gate (`engine/pipecat._refuse_without_a_loop`) then refuses with `carrier_lines_busy`; an unreadable control plane reads `hosted` and does not stop calls | `test_the_loop_is_read_from_its_agent_and_its_active_sessions`, `test_a_full_pool_stops_the_next_dial`, `test_a_control_plane_we_cannot_read_does_not_stop_calls`; gate P-5 |
| #6 getLogs | `PipecatCloud.get_logs` (≤200 lines, each `redact_text`), `GET /v1/ops/pipecat-cloud/logs` | `test_each_route_goes_to_its_documented_path` |
| #7 getSession, #8 stopSession | `GET`/`DELETE /v1/ops/pipecat-cloud/sessions/{id}` (stop: step-up, audited) | `test_the_ops_page_reads_and_writes_behind_step_up_and_audits` |
| #15, #16 properties; #18 listRegions; #23 listSecretSets | `GET /v1/ops/pipecat-cloud/account`, `PUT …/account/default-region` | same |
| #19, #21 / M6 / R17 | `engine/pipecat_cloud.push_loop_secrets` (upsert in our region, poll until `ready`, `forceRedeploy`), job `push_pipecat_cloud_secrets` enqueued by `ops/secret_routes` on a `voice_worker_api_token` save and by Sync secret; alarm `pipecat_cloud_secret_not_synced` | `test_a_secret_reaches_the_loop_only_once_ready_and_redeployed`, `test_a_set_that_never_gets_ready_is_retried_and_a_failed_one_is_named`, `test_a_sync_that_gives_up_raises_the_alarm`; gate P-6 |
| M7 / R22 / U6 | `PIPECAT_CLOUD_USD_PER_MIN` removed. Attested subjects `pipecat_cloud_session_usd_min` and `pipecat_cloud_warm_usd_min` (`billing/cost_attestations`, migration `a7c3e9f1d204`); the floor counts the session minute only on Pipecat Cloud and names it while unattested; warm minutes (1,440 a day per `min_agents`, `scaling.md:292`) are priced on the ops page | `test_the_loops_hosting_is_an_attested_figure_or_named_as_missing`, `test_the_ops_page_prices_the_warm_instances_from_the_attested_minute`, `own_key_engine_money_test::test_the_floors_are_the_published_parts_plus_our_model`; gate P-8 |
| C1 (429 on `/start`) | Not reachable: we never call `/start`. The REST 429 is handled by `vendor_http`'s throttle ladder | `test_their_refusal_and_their_throttle_are_ours` |
| R13 1011 on `/ws/generic` | The capacity reading stops dials before the pool is full; what Plivo reports for a 1011 close is gate P-5 | gate P-5 |

Still UNKNOWN, each now an OPERATIONS gate: U3 (P-5), U5 (P-9), U6 (P-8), U8 (P-2), U12 (not
used: we read sessions, not webhooks), U13 (P-7), U14 (P-1), R11 billing of a refused session (P-10),
R7 US session records (P-11). U9 and U11 stay out of scope: builds and the CLI-only routes are not
called.
