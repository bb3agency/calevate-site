> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Automate and schedule calls using batches

> Run batches from the Bolna dashboard or the Batch API: upload a CSV of contacts, schedule or run now, set auto-retry and monitor every call.

## What is batch calling?

Batch calling lets you automate [outbound calls](https://www.bolna.ai/ai-outbound-calling) to hundreds or thousands of contacts by uploading a CSV file with phone numbers and custom data. Ideal for lead qualification, customer outreach, appointment reminders, and other high-volume calling campaigns.

There are two ways to run batches, and both do the same thing:

> [card] [From the dashboard](#how-to-run-batches-from-the-dashboard)
>
> No code. Upload a CSV under **Deploy → Batches**, then run now or schedule.

> [card] [From the API](#how-to-run-batches-using-the-api)
>
> Create, schedule, and track batches programmatically with the Batch API.

***

## CSV file format

Your CSV file must follow these rules:

**1. Use E.164 Phone Format**

All phone numbers must include the country prefix in [E.164](https://en.wikipedia.org/wiki/E.164) format (e.g., `+11231237890`).

**2. Use contact\_number Header**

The phone number column must use `contact_number` as the header.

**3. Add Custom Variables**

Include any additional variables (name, address, etc.) as separate columns. These are passed to the agent as context.

```csv example_batch_file.csv theme={"system"}
contact_number,first_name,last_name
+11231237890,Bruce,Wayne
+91012345678,Bruce,Lee
+00021000000,Satoshi,Nakamoto
+44999999007,James,Bond
```

> [!TIP]
>
> In Excel, typing `+` at the beginning of a cell is interpreted as a formula. **Add an apostrophe (`'`) before the plus sign** to retain it.

&#x20;[Download an example CSV file](https://bolna-public.s3.amazonaws.com/Bolna+batch+calling+example+csv.csv)

> [!WARNING]
>
> Only the **`contact_number`** column is validated for correctness. Other columns (custom variables like `first_name`, `address`, etc.) are passed through as-is without any validation. The exception is `agent_language` on a multilingual agent, described below.

> [!TIP]
>
> **Multilingual agents:** add an `agent_language` column to start each row's call in a different configured language (for example `hi` or `ta`). A blank cell uses the agent's default language, and a row naming a language the agent doesn't have is marked `error` at upload while the rest of the batch runs. See [Start a call in a chosen language](https://www.bolna.ai/docs/customizations/start-call-in-language.md#from-a-batch).

***

## How to run batches from the dashboard?

You can upload batches, schedule them, and configure auto-retry directly from the Bolna platform — no code and no API key needed.

**1. Open Deploy → Batches**

In the left sidebar, expand **Deploy** and click **Batches**. Pick an agent from the selector at the top to list its batches, along with Batch ID, File name, Uploaded contacts, Execution Status, Batch Status, Workflow, Created At and the Run Now, Stop, Download, Delete and Call Log actions. To export the calls of a finished batch as a CSV, see [Reports](https://www.bolna.ai/docs/agent-setup/reports.md).

Click **Upload Batch** to get started.

![Agent Batches list](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/batch-calling/agent-batches-list.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=ec6addfb9970aa31f0d2808fa6034258)

Agent Batches overview showing batch status, execution details, and available actions

**2. Upload Your CSV**

Drag and drop your CSV file or click to browse. After uploading, you'll see how many rows were parsed and how many contacts have valid phone numbers.

![Upload Batch dialog](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/batch-calling/upload-batch-dialog.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=c8e30191bf5212a5a3a0aca67a6b5a9d)

Upload Batch dialog with CSV upload, phone number selection, scheduling, and webhook options

In this dialog you can:

* **Select a phone number** to make calls from (Bolna managed or your own)
* **Choose to Run Now or Schedule** the batch for a future date and time
* **Enable auto-retry** for unconnected calls
* **Set a webhook URL** to receive real-time call status updates
* **A/B test versions** to split the batch's calls across versions of the agent (see [Test agent versions against each other](#test-agent-versions-against-each-other))

**3. Schedule or Run Now**

Select **Run Now** to start calls immediately, or click **Schedule** to pick a future date and time. Use the quick-select buttons to schedule 15 minutes, 30 minutes, or 2 hours from now. Scheduled times must be less than 30 days ahead of the current time.

![Schedule batch options](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/batch-calling/schedule-batch.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=fd1a2623e9eb99f71aacb46283bc3ed4)

Scheduling options with Run Now, Schedule, and quick-select time buttons

**4. Configure Auto-Retry (Optional)**

Enable **Auto-retry unconnected calls** to automatically re-attempt calls that didn't connect. You can configure:

* **Retry on**: Select which call outcomes trigger a retry (No Answer, Busy, Failed, Error, Retry on voicemail)
* **Maximum retry attempts**: Set up to 3 retry attempts per contact
* **Retry intervals**: Define increasing delays between attempts (e.g., 30 min, 60 min, 120 min)
* **Prioritize retries**: Place retries ahead of pending first attempts

![Auto-retry configuration](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/batch-calling/auto-retry-settings.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=41a67e236a442131ce0f87a3add517c9)

Auto-retry settings with retry conditions, max attempts, and configurable intervals

Click **Confirm** to upload. Your batch appears in the batches list with its scheduled time and status.

### Webhook notifications

You can provide a **Webhook URL** in the upload dialog to receive real-time updates as each call in the batch completes. Bolna sends a POST request to your webhook endpoint with the call's execution data, including the call status, transcript, extracted data, and cost breakdown.

This is useful for syncing call results to your CRM, triggering follow-up workflows, or logging outcomes in real time without polling the API.

> [!TIP]
>
> If you don't set a webhook, you can still retrieve all results later using the [List Batch Executions API](https://www.bolna.ai/docs/api-reference/batches/executions.md).

### Test agent versions against each other

Turn on **A/B test versions** in the upload dialog to split a batch's calls across [versions of the agent](https://www.bolna.ai/docs/agent-setup/agent-versions.md). The toggle is disabled until the agent has at least two saved versions.

When you turn it on, the batch starts as a 50/50 split between the live version and another version. Under **Versions and traffic** you can:

* **Pick a version** for each variant (A, B, C, D). Each variant needs a different version.
* **Set the traffic share** for each variant as a whole-number percentage of at least 1%. The shares must add up to 100%.
* Click **Add variant** to test up to four versions, or the **X** next to a variant to remove it. Shares are split evenly again when you add or remove a variant.
* Click **Split evenly** to reset the shares to an even split.

Each contact in the batch is assigned a version when you upload it. Calls outside the batch keep using the live version. The test ends when the batch ends, and **Stop** ends it early.

In the batches list, A/B-tested batches show an **A/B** label next to the Batch ID. Hover over it to see the split, for example `A v2 50% · B v3 50%`.

Through the API, pass the split as `version_split` on [Create batch](https://www.bolna.ai/docs/api-reference/batches/create.md#split-a-batch-across-agent-versions). To A/B test outside batches too, see [A/B test agent versions](https://www.bolna.ai/docs/agents/ab-testing.md).

***

## How to run batches using the API?

**1. Create a Batch**

Upload your CSV file using the [Create Batch API](https://www.bolna.ai/docs/api-reference/batches/create.md):

```bash request theme={"system"}
curl --location 'https://api.bolna.ai/batches' \
--header 'Authorization: Bearer <api_key>' \
--form 'agent_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"' \
--form 'file=@"/my-first-batch.csv"' \
--form 'from_phone_numbers="+919876543210"' \
--form 'from_phone_numbers="+919876543211"'
```

```json response theme={"system"}
{
    "batch_id": "abcdefghijklmnopqrstuvwxyz012345",
    "state": "created"
}
```

**2. Schedule the Batch**

Use the `batch_id` to schedule via the [Schedule Batch API](https://www.bolna.ai/docs/api-reference/batches/schedule.md). The date and time must be in **ISO 8601** format with timezone:

```bash request theme={"system"}
curl --location 'https://api.bolna.ai/batches/abcdefghijklmnopqrstuvwxyz012345/schedule' \
--header 'Authorization: Bearer <api_key>' \
--form 'scheduled_at="2024-03-20T04:05:00+00:00"'
```

```json response theme={"system"}
{
    "message": "success",
    "state": "scheduled at 2024-03-20T04:10:00+00:00"
}
```

**3. Check Batch Status**

Monitor progress using the [Get Batch API](https://www.bolna.ai/docs/api-reference/batches/get_batch.md):

```bash request theme={"system"}
curl --location 'https://api.bolna.ai/batches/abcdefghijklmnopqrstuvwxyz012345' \
--header 'Authorization: Bearer <api_key>'
```

```json response theme={"system"}
{
    "batch_id": "abcdefghijklmnopqrstuvwxyz012345",
    "humanized_created_at": "19 minutes ago",
    "created_at": "2024-03-13T14:12:50.596315",
    "updated_at": "2024-03-13T14:19:13.115411",
    "status": "scheduled",
    "scheduled_at": "2024-03-20T04:10:00+05:30"
}
```

**4. Retrieve Executions**

After the batch completes, fetch all execution results using the [List Batch Executions API](https://www.bolna.ai/docs/api-reference/batches/executions.md):

```bash request theme={"system"}
curl --location 'https://api.bolna.ai/batches/abcdefghijklmnopqrstuvwxyz012345/executions' \
--header 'Authorization: Bearer <api_key>'
```

```json response theme={"system"}
[
  {
    "id": 7432382142914,
    "conversation_duration": 123,
    "total_cost": 123,
    "transcript": "<string>",
    "createdAt": "2024-01-23T01:14:37Z",
    "updatedAt": "2024-01-29T18:31:22Z",
    "usage_breakdown": {
      "synthesizerCharacters": 123,
      "synthesizerModel": "polly",
      "transcriberDuration": 123,
      "transcriberModel": "deepgram",
      "llmTokens": 123,
      "llmModel": {
        "gpt-3.5-turbo-16k": {
          "output": 28,
          "input": 1826
        }
      }
    }
  }
]
```

***

## Complete example

> [accordion] Python script using all Batch APIs together
>
> ```python batch_script.py theme={"system"}
> import asyncio
> import os
> from dotenv import load_dotenv
> import aiohttp
>
> # Load environment variables from .env file
> load_dotenv()
>
> # Load from .env
> host = "https://api.bolna.ai"
> api_key = os.getenv("api_key", None)
> agent_id = 'ee153a6c-19f8-3a61-989a-9146a31c7834'  # Agent to create batch for
> file_path = '/path/of/csv/file'
> schedule_time = '2024-06-01T04:10:00+05:30'
> from_phone_numbers = ['+919876543210', '+919876543211']
>
>
> async def schedule_batch(api_key, batch_id, scheduled_at):
>     print("Scheduling batch for batch_id: {}".format(batch_id))
>     url = f"{host}/batches/{batch_id}/schedule"
>     headers = {'Authorization': f'Bearer {api_key}'}
>     data = {'scheduled_at': scheduled_at}
>
>     try:
>         async with aiohttp.ClientSession() as session:
>             async with session.post(url, headers=headers, data=data) as response:
>                 response_data = await response.json()
>                 if response.status == 200:
>                     return response_data
>                 else:
>                     raise Exception(f"Error scheduling batch: {response_data}")
>     except aiohttp.ClientError as e:
>         print(f"HTTP Client Error: {str(e)}")
>     except Exception as e:
>         print(f"Unexpected error: {str(e)}")
>
>
> async def get_batch_status(api_key, batch_id):
>     print("Getting batch status for batch_id: {}".format(batch_id))
>     url = f"{host}/batches/{batch_id}"
>     headers = {'Authorization': f'Bearer {api_key}'}
>
>     try:
>         async with aiohttp.ClientSession() as session:
>             async with session.get(url, headers=headers) as response:
>                 response_data = await response.json()
>                 if response.status == 200:
>                     return response_data
>                 else:
>                     raise Exception(f"Error getting batch status: {response_data}")
>     except aiohttp.ClientError as e:
>         print(f"HTTP Client Error: {str(e)}")
>     except Exception as e:
>         print(f"Unexpected error: {str(e)}")
>
>
> async def get_batch_executions(api_key, batch_id):
>     print("Getting batch executions for batch_id: {}".format(batch_id))
>     url = f"{host}/batches/{batch_id}/executions"
>     headers = {'Authorization': f'Bearer {api_key}'}
>
>     try:
>         async with aiohttp.ClientSession() as session:
>             async with session.get(url, headers=headers) as response:
>                 response_data = await response.json()
>                 if response.status == 200:
>                     return response_data
>                 else:
>                     raise Exception(f"Error getting batch executions: {response_data}")
>     except aiohttp.ClientError as e:
>         print(f"HTTP Client Error: {str(e)}")
>     except Exception as e:
>         print(f"Unexpected error: {str(e)}")
>
>
> async def create_batch():
>     url = f"{host}/batches"
>     headers = {'Authorization': f'Bearer {api_key}'}
>
>     with open(file_path, 'rb') as f:
>         form_data = aiohttp.FormData()
>         form_data.add_field('agent_id', agent_id)
>         form_data.add_field('file', f, filename=os.path.basename(file_path))
>
>         # Add multiple from_phone_numbers
>         for phone in from_phone_numbers:
>             form_data.add_field('from_phone_numbers', phone)
>
>         async with aiohttp.ClientSession() as session:
>             async with session.post(url, headers=headers, data=form_data) as response:
>                 response_data = await response.json()
>                 if response_data.get('state') == 'created':
>                     batch_id = response_data.get('batch_id')
>                     res = await schedule_batch(api_key, batch_id, scheduled_at=schedule_time)
>                     if res.get('state') == 'scheduled':
>                         check = True
>                         while check:
>                             # Check status every 1 minute
>                             await asyncio.sleep(60)
>                             res = await get_batch_status(api_key, batch_id)
>                             if res.get('status') == 'completed':
>                                 check = False
>                                 break
>                     if not check:
>                         res = await get_batch_executions(api_key, batch_id)
>                         print(res)
>                         return res
>
>
> if __name__ == "__main__":
>     asyncio.run(create_batch())
> ```

***

## Next steps

> [card] [Concurrency limits](https://www.bolna.ai/docs/pricing/outbound-calling-concurrency.md)
>
> Understand outbound calling concurrency limits

> [card] [Buy phone numbers](https://www.bolna.ai/docs/buying-phone-numbers)
>
> Set up dedicated phone numbers for campaigns

> [card] [Context variables](https://www.bolna.ai/docs/prompting/using-context.md)
>
> Personalize each call with dynamic data

> [card] [Auto-retry](https://www.bolna.ai/docs/outbound/auto-retry.md)
>
> Automatically retry failed calls


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.