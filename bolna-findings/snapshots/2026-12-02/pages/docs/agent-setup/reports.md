> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Download call reports as CSV

> Export your Bolna Voice AI calls as a CSV by agent, batch or workflow campaign, track large exports on the Reports page, and download them from the list or from the email link.

The **Reports** page lists every CSV export that Bolna builds in the background, and is where you start a new one. Use it to export the calls of an agent over a date range, of one batch, or of a workflow campaign, then download the file when it is ready.

![Reports page with Generate report and Refresh buttons above a table of reports with Triggered, Entity, Filters, Rows, Status, Requested by, Size and Actions columns](https://mintcdn.com/bolna-54a2d4fe/K3b7vQMWrOiHuOL6/images/reports/reports-list.png?fit=max\&auto=format\&n=K3b7vQMWrOiHuOL6\&q=85\&s=b940477a948face817da83156a73fe8d)

Reports page with the report list

***

## How reports are built

Every report is a CSV with one row per call. How it reaches you depends on its size and where you start it.

| Where you start it | Small export | Large export |
| - | - | - |
| **Generate report** on the Reports page, **By agent** or **By batch** | Always built in the background | Always built in the background |
| **Generate report** on the Reports page, **By campaign** | Downloads straight away | Built in the background |
| **Download Records** in [Call History](https://www.bolna.ai/docs/agent-setup/call-history) | Downloads straight away | Built in the background |
| The download icon in the **Download** column of [Batches](https://www.bolna.ai/docs/outbound/batch-calling.md) | Downloads straight away | Built in the background |
| **Download call report** on a [campaign](https://www.bolna.ai/docs/workflows/campaigns.md) page | Downloads straight away | Built in the background |

An export that would hold more than 1,000 calls is built in the background. Bolna then shows a **Preparing your report** message with a **View in Reports** button, emails the download link to the person who requested it, and adds the report to the list on this page.

Every export that is built in the background appears in the list, whichever screen you started it from.

***

## Generate a report

**1. Open Reports**

Click **Monitor → Reports** in the left navigation menu, then click **Generate report**.

![Generate report dialog with By agent, By batch and By campaign options, an Agent picker, a Date range field, and Cancel and Generate buttons](https://mintcdn.com/bolna-54a2d4fe/K3b7vQMWrOiHuOL6/images/reports/generate-report-dialog.png?fit=max\&auto=format\&n=K3b7vQMWrOiHuOL6\&q=85\&s=c1e5e50a65e6db7e57c6177c6f981557)

Generate report dialog

**2. Choose what to export**

Pick one of three options. The fields below the options change with your choice.

| Option | Fields | What the report contains |
| - | - | - |
| **By agent** | **Agent** and **Date range** | Every call the agent made or received in the date range |
| **By batch** | **Agent**, then **Batch** | Every call in the batch |
| **By campaign** | **Campaign** | Every call the campaign placed, across all of its agents |

The **Date range** can span up to 366 days and cannot end in the future. The whole of the last selected day is included. The **Batch** list shows the batches of the agent you picked, so pick the agent first.

**3. Click Generate**

**Generate** stays disabled until every field for your choice is filled in. For **By agent** and **By batch**, Bolna queues the report and shows **Report queued**. The dialog closes and the report appears at the top of the list.

**4. Download the file**

When the status turns to **completed**, click the download icon in the **Actions** column, or use the link in the email. See [Download a report](#download-a-report).

> [!NOTE]
>
> A report needs at least one call to export. If the agent has no calls in the date range, Bolna shows **No executions found to include in the report.** A batch that has not run yet shows **Batch has not run yet. You can generate a report after it runs.**

***

## The report list

The list shows your most recent 50 reports, newest first, and refreshes every few seconds while any report is still being built. Click **Refresh** to reload it yourself.

| Column | Description |
| - | - |
| **Triggered** | When the report was requested, in your browser's local time |
| **Entity** | What the report covers: `agent`, `batch` or `workflow_campaign`, followed by the first eight characters of its ID |
| **Filters** | The filters applied: **From** and **To** for an agent's date range |
| **Rows** | The number of calls in the report |
| **Status** | `queued`, `processing`, `completed` or `failed` |
| **Requested by** | The email address of the person who requested the report |
| **Size** | The size of the CSV file |
| **Actions** | Download and delete |

Reports are shared across your organization: you see the reports requested by every member of your organization for the account you are working in. Reports of the main account and of each sub-account are listed separately.

### Report statuses

| Status | Meaning |
| - | - |
| `queued` | Waiting for a free report builder |
| `processing` | The CSV is being built |
| `completed` | The file is ready to download |
| `failed` | The report could not be built, even after Bolna retried it automatically. Generate it again |

***

## Download a report

* **From the list:** click the download icon in the **Actions** column. It is available once the status is `completed`, and your browser saves the CSV.
* **From the email:** when a report finishes, Bolna emails the requester a link to it. Opening the link goes to the Reports page, highlights the report, and starts the download. The email shows the number of rows, the file size and the completion time in UTC.

If the download fails, Bolna shows **Could not download report.** and you can try again from the list.

### What the CSV contains

The CSV has one row per call, with these columns, followed by one column per extracted field:

| Column | Description |
| - | - |
| `id` | Execution ID |
| `reference_id` | Workflow campaign reports only. The contact's reference ID from the [campaign upload](https://www.bolna.ai/docs/workflows/campaigns.md#running-a-campaign), or the ID Bolna generated when the upload had none |
| `agent_id`, `agent_version_id` | The agent and the version that handled the call |
| `user_number`, `agent_number` | The caller's number and the agent's number |
| `status` | Call status |
| `duration` | Call duration |
| `recording_url` | Link to the call recording |
| `transcript` | The conversation |
| `created_at`, `scheduled_at` | When the call was created and scheduled, in ISO 8601 UTC |
| `total_cost` | Cost of the call |
| `hangup_by`, `hangup_reason`, `termination_reason`, `transfer_termination_reason` | Why and by whom the call ended. See [Termination reasons](https://www.bolna.ai/docs/post-call/termination-reasons.md) |
| `summary` | The call summary, when the call has one |
| `extracted_data_*` | One column for each [extraction](https://www.bolna.ai/docs/prompting/using-extractions) field |

> [!NOTE]
>
> Dates in the CSV are always in UTC. Dates in the report list use your browser's local time.

***

## Delete a report

Click the trash icon in the **Actions** column and confirm **Delete this report?** to remove the file permanently. This cannot be undone. The trash icon is disabled while the report is `queued` or `processing`.

***

## Download a campaign's call report

A workflow campaign has its own **Download call report** button next to its status, once the campaign has left `draft`. It exports every call the campaign placed, across all of its agents, in the same CSV format. A small export downloads straight away. A large one is built in the background and joins the report list.

![Campaign page header with the campaign name, its status and the Download call report button](https://mintcdn.com/bolna-54a2d4fe/K3b7vQMWrOiHuOL6/images/reports/campaign-download-call-report.png?fit=max\&auto=format\&n=K3b7vQMWrOiHuOL6\&q=85\&s=1fa796364f7613723b38e18ca2e96204)

Download call report on a campaign page

For the campaign's aggregated counts rather than call-level rows, use the [campaign report API](https://www.bolna.ai/docs/api-reference/workflow-campaigns/report.md).

***

## Next steps

> [card] [Call history](https://www.bolna.ai/docs/agent-setup/call-history)
>
> Filter calls and use **Download Records** for a filtered export

> [card] [Batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md)
>
> Run a batch, then export its calls

> [card] [Workflow campaigns](https://www.bolna.ai/docs/workflows/campaigns.md)
>
> Run a workflow over many contacts

> [card] [Execution payload](https://www.bolna.ai/docs/post-call/execution-payload.md)
>
> What each call field means


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.