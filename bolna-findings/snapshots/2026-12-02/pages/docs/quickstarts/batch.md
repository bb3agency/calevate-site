> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Batch calling quickstart

> Run batch calls with the Bolna API: upload a CSV of recipients with per-row variables, schedule the batch, and fetch every call's result.

The [API Quickstart](https://www.bolna.ai/docs/quickstarts/api.md) makes one call. This guide scales that to a **campaign**: upload a CSV of recipients (each with their own variables), schedule the batch, and pull back per-call results. It reuses the agent and execution concepts from the outbound quickstart, so start there if you haven't. Prefer clicking through a UI instead? Use the [dashboard guide](https://www.bolna.ai/docs/outbound/batch-calling.md#how-to-run-batches-from-the-dashboard) — it covers the exact same setup without any code.

> [!NOTE]
>
> You'll need an `agent_id` (see the [API Quickstart](https://www.bolna.ai/docs/quickstarts/api.md)) and enough wallet balance for the number of rows in your CSV.

## Prerequisites

* `export BOLNA_API_KEY="bn-xxxx"` and `export BOLNA_AGENT_ID="your-agent-id"`
* A CSV with a **`contact_number`** column (required). Any other columns become `{{variable}}` values your prompt and welcome message can use.

> [!TIP]
>
> Reference CSV columns in the [Agent Tab](https://www.bolna.ai/docs/agent-setup/agent-tab.md) with `{{column_name}}` — e.g. a `customer_name` column lets your welcome message say `Hi {{customer_name}}`.

## The CSV

```csv batch.csv theme={"system"}
contact_number,customer_name,appointment_day
+919876543210,Asha,Friday
+919812345678,Ravi,Monday
```

Only `contact_number` is mandatory; `customer_name` and `appointment_day` are example variables.

**1. Create the batch**

Upload the CSV with your `agent_id` as `multipart/form-data`.

```bash curl theme={"system"}
curl https://api.bolna.ai/batches \
  -H "Authorization: Bearer $BOLNA_API_KEY" \
  -F "agent_id=$BOLNA_AGENT_ID" \
  -F "file=@batch.csv"
```

```python Python theme={"system"}
import os, requests   # pip install requests, or see the stdlib script below
r = requests.post(
    "https://api.bolna.ai/batches",
    headers={"Authorization": f"Bearer {os.environ['BOLNA_API_KEY']}"},
    data={"agent_id": os.environ["BOLNA_AGENT_ID"]},
    files={"file": ("batch.csv", open("batch.csv", "rb"), "text/csv")},
)
print(r.status_code, r.json())
```

```json Response theme={"system"}
// HTTP 201 Created
{ "batch_id": "abcdefghijklmnopqrstuvwxyz012345", "state": "created" }
```

Save the `batch_id`.

**2. Schedule the batch**

A created batch doesn't call anyone until it's scheduled. Pass `scheduled_at` as an **ISO 8601 timestamp with a numeric UTC offset** (e.g. `+00:00`). Two API rules that aren't obvious:

* The time must be **at least 2 minutes in the future**, or you get a `400`.
* Use a numeric offset like `+00:00` — the `Z` suffix is **rejected** with a `500`.
* Bolna **rounds the start up to the next 10-minute mark**, so a `12:02` request runs at `12:10`.

```bash curl theme={"system"}
curl https://api.bolna.ai/batches/BATCH_ID/schedule \
  -H "Authorization: Bearer $BOLNA_API_KEY" \
  -F "scheduled_at=2026-06-23T18:30:00+00:00"
```

```python Python theme={"system"}
import os, requests
from datetime import datetime, timezone, timedelta

# isoformat() emits the +00:00 offset the API expects; min 2 minutes out
when = (datetime.now(timezone.utc) + timedelta(minutes=3)).replace(microsecond=0).isoformat()
r = requests.post(
    f"https://api.bolna.ai/batches/{os.environ['BATCH_ID']}/schedule",
    headers={"Authorization": f"Bearer {os.environ['BOLNA_API_KEY']}"},
    data={"scheduled_at": when},
)
print(r.status_code, r.json())
```

```json Response theme={"system"}
{ "message": "success", "state": "scheduled at 2026-06-23T07:00:00+00:00" }
```

> [!WARNING]
>
> Outbound time-of-day restrictions still apply per recipient timezone. If a scheduled time falls outside the allowed window, calls are pushed to the next allowed slot. See [Calling Guardrails](https://www.bolna.ai/docs/outbound/calling-guardrails.md).

**3. Track progress**

Poll the batch for its status, then list per-call executions once it's running or done.

```bash status theme={"system"}
curl https://api.bolna.ai/batches/BATCH_ID \
  -H "Authorization: Bearer $BOLNA_API_KEY"
```

```bash executions theme={"system"}
curl https://api.bolna.ai/batches/BATCH_ID/executions \
  -H "Authorization: Bearer $BOLNA_API_KEY"
```

Each execution in the list is a standard [execution object](https://www.bolna.ai/docs/api-reference/executions/get_execution.md) — `status`, `transcript`, `total_cost`, `telephony_data`, `extracted_data`, etc. — one per row in your CSV. The batch object tracks overall progress; `status` moves `created → scheduled → running → completed`.

```json GET /batches/{batch_id} theme={"system"}
{
  "batch_id": "c4e37bb6…",
  "status": "running",
  "scheduled_at": "2026-06-23T07:00:00+00:00",
  "valid_contacts": 1,
  "total_contacts": 1,
  "file_name": "batch.csv",
  "execution_status": { "completed": 1 }
}
```

```json GET /batches/{batch_id}/executions  (bare array) theme={"system"}
[
  {
    "id": "1ae3e573-…",
    "status": "completed",
    "user_number": "+919876543210",
    "conversation_duration": 18.0,
    "total_cost": 3.26,
    "transcript": "assistant: Hi! …",
    "context_details": {
      "recipient_data": { "customer_name": "Asha", "appointment_day": "Friday" }
    },
    "telephony_data": { "recording_url": "https://api.bolna.ai/recordings/call/1ae3e573-…" }
  }
]
```

> [!NOTE]
>
> The execution's `context_details.recipient_data` echoes back the CSV columns for that row — confirming your `{{variables}}` reached the call. Per-call `status` starts at `prepared` before the call is placed, then becomes `completed` (or `no-answer`, `busy`, `failed`).

## Run the whole flow as one script

The dependency-free `bolna_batch_test.py` script does all of the above — builds a sample CSV (or takes your own), creates the batch, schedules it, polls, and prints per-call results:

```bash theme={"system"}
export BOLNA_API_KEY="bn-xxxx"
export BOLNA_AGENT_ID="your-agent-id"

python3 bolna_batch_test.py --dry-run --to "+919876543210" --name "Asha"   # inspect first
python3 bolna_batch_test.py --to "+919876543210" --name "Asha"             # real campaign
python3 bolna_batch_test.py --csv my-recipients.csv                        # your own list
```

## Managing batches

| Action | Endpoint |
| - | - |
| Stop a running batch | `POST /batches/{batch_id}/stop` |
| Get one batch | `GET /batches/{batch_id}` |
| List a batch's calls | `GET /batches/{batch_id}/executions` |
| List all batches for an agent | `GET /batches/{agent_id}/all` |
| Delete a batch | `DELETE /batches/{batch_id}` |

## Next steps

> [card] [Personalize each call](https://www.bolna.ai/docs/prompting/using-context.md)
>
> Use CSV columns as `{{variables}}` in your prompt and welcome message.

> [card] [Receive results via webhook](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks)
>
> Get each call's payload pushed to you instead of polling.

> [card] [Extract structured data](https://www.bolna.ai/docs/prompting/using-extractions)
>
> Auto-capture lead quality, outcomes, and more from every call.

> [card] [Single calls](https://www.bolna.ai/docs/quickstarts/api.md)
>
> The outbound quickstart this builds on.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.