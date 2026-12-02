> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Agent conversations, metrics & logs

> Access Voice AI agent conversations, recordings, transcripts, and execution data. Monitor performance metrics, debug with logs, and export data for analysis.

## What is call history?

Call History (Agent Conversations) displays all historical conversations with your agents. View performance metrics, listen to recordings, read transcripts, and access raw execution data for debugging and analysis.

![Agent Conversations page with agent, batch and date-range pickers, Refresh, Stop Queued Calls and Download Records buttons, metric cards, status filters and a table of executions with Conversation Data, Debug, Rating and Actions columns](https://mintcdn.com/bolna-54a2d4fe/F7khyafXF7Yc6q0S/images/getting-started/call-history/call-history-overview.png?fit=max\&auto=format\&n=F7khyafXF7Yc6q0S\&q=85\&s=a866e0b690a4d7368b965b860c36dd15)

Call History on Bolna Platform

***

## How to access call history

**1. From Sidebar**

Click **Monitor → Call History** in the left navigation menu.

**2. From Agent Studio**

Click the **call history** (clock) icon in the agent header, next to the copy Agent ID button.

***

## Performance metrics

> [!NOTE]
>
> The top section displays **real-time metrics** for your selected agent and date range. Use these to monitor campaign performance at a glance.

| Metric | Description |
| - | - |
| **Total Executions** | Total number of call attempts |
| **Total Cost** | Total campaign spend |
| **Total Duration** | Total talk time |
| **Status Breakdown** | Chips under the metric cards counting calls per status (Completed, No-answer, Error, …) |
| **Avg Cost** | Average cost per call |
| **Avg Duration** | Average call length |

***

## Filtering calls

> [accordion] Available Filters
>
> | Filter | Description |
> | - | - |
> | **Agent** | Select a specific agent to view its calls |
> | **Batch** | Filter by batch campaign |
> | **Date Range** | Choose a date range for the calls |
> | **Status** | Filter by Completed, Error, or No-Answer |
> | **Call type** | Filter by inbound or outbound calls |
> | **Voice mail** | Filter calls that were answered by voicemail |
> | **Provider** | Filter by telephony provider |
> | **Version** | Filter by the [agent version](https://www.bolna.ai/docs/agent-setup/agent-versions.md) the call ran on. Shown when an agent is selected |

> [!TIP]
>
> Use the **search by execution ID** box to quickly find a specific call.

***

## Calling table

Each call is displayed with the following information:

| Column | Description |
| - | - |
| **Execution ID** | Unique identifier for the call |
| **User Number** | Phone number of the caller/recipient |
| **Call Type** | Type of call (plivo outbound, twilio inbound, webcall for browser calls, websocket outbound for chat, etc.) |
| **Version** | The [agent version](https://www.bolna.ai/docs/agent-setup/agent-versions.md) the call ran on. Shown when an agent is selected |
| **Duration** | Call duration in seconds |
| **Hangup By** | Who ended the call (user, Callee, Carrier, Plivo, etc.) |
| **Termination Reason** | What happened to the call, as a badge colored by outcome; hover it for what the value means. See [Termination reasons](https://www.bolna.ai/docs/post-call/termination-reasons.md) |
| **Batch** | Batch campaign if applicable |
| **Initiated At** | When the call started, with the UTC offset |
| **Cost** | Cost of the call |
| **Status** | Call status (Completed, No-answer, Error) |
| **Conversation Data** | Opens **Recordings, transcripts, etc** for the execution |
| **Debug** | Opens the debugging view for the execution in a new tab |
| **Rating** | Click **Rate this call** to feed quality reporting |
| **Actions** | Stop a queued or scheduled call |

***

## Call details

> [tab] Conversation Data
>
> Click **Recordings, transcripts, etc** to view the full conversation data.
>
> ![Conversation data side panel headed by the execution ID with a copy button and a Transcript card showing alternating Assistant and User messages](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/getting-started/call-history/conversation-data.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=c32058c093c7f512b7fefe09addac6bf)
>
> Conversation data panel
>
> | Section | Description |
> | - | - |
> | **Recording** | Audio waveform with play, copy, and download options |
> | **Transcript** | Full conversation showing Assistant and User messages |
> | **Summary & extracted data** | Call summary and [extraction](https://www.bolna.ai/docs/agent-setup/analytics-tab.md) results, when the agent has them configured |
>
> > [!NOTE]
> >
> > The **Recording** card only appears for calls that produced audio. Text chats from **Chat with agent** are logged as `websocket outbound` executions with a transcript but no recording.
>
> > [!TIP]
> >
> > Use the copy button to quickly copy the recording URL or transcript text.

> [tab] Debugging
>
> Click the **Debug** (bug) icon in a call row to open the debugging view for that execution in a new tab. You can also open **Monitor → Debugging** in the left navigation menu and paste an execution ID into the search box to look up any call.
>
> For a step-by-step guide to every part of this page and a playbook for each common problem, see the [Debugging runbook](https://www.bolna.ai/docs/troubleshooting/debugging-runbook.md).
>
> ![Debugging page with an execution ID search box, Search, Download recording and Rate call buttons, a recording player, call type, status, webhook delivery, batch, initiated at, hangup by, hangup reason and termination reason, and Summary, Timeline, Transcript, Extraction, Execution logs and Raw logs tabs](https://mintcdn.com/bolna-54a2d4fe/xgiXGDRRbp4u6rz2/images/getting-started/call-history/debugging-view.png?fit=max\&auto=format\&n=xgiXGDRRbp4u6rz2\&q=85\&s=d612e73750dc626d2eb3b8cd5ce973ea)
>
> Debugging view
>
> The top of the page shows a recording player, the call type, status, webhook delivery status, batch, initiated time, hangup by, hangup reason and termination reason. Use **Download recording** to open the audio in a new tab and **Rate call** to submit feedback. Click **Hide details** to collapse the call details.
>
> | Tab | Description |
> | - | - |
> | **Summary** | Agent and telephony configuration used for the call, function tools, and cost breakdown |
> | **Timeline** | **Latency per Turn** chart (transcriber finalize, transcriber → LLM, LLM, voice), plus average and P90 latency by component |
> | **Transcript** | The conversation, linked to recording playback, with the variables the call started with. Caller lines spoken over the agent are marked **Interrupted** |
> | **Extraction** | Each configured extraction field with its extracted value, reasoning, allowed values, and prompt |
> | **Execution logs** | An **Execution Logs** table (timestamp, log data, direction, component, provider, latency) and a **Webhooks** tab with webhook delivery details |
> | **Raw logs** | The complete execution JSON, with **Search logs**, **Copy JSON**, and **Download JSON**. See the [execution payload reference](https://www.bolna.ai/docs/post-call/execution-payload.md) for what each field means |
>
> When you fetch logs via the [Get execution raw logs API](https://www.bolna.ai/docs/api-reference/executions/get_execution_raw_logs.md), LLM assistant responses may also include **`reasoning_content`** (model thinking or reasoning summary) when the provider returns it.
>
> > [!NOTE]
> >
> > The raw logs format matches the [Get Execution API](https://www.bolna.ai/docs/api-reference/executions/get_execution.md) response, making it easy to integrate with your systems programmatically. For a field-by-field breakdown of the JSON, see the [execution payload reference](https://www.bolna.ai/docs/post-call/execution-payload.md).
>
> > [!WARNING]
> >
> > **Execution logs are essential for debugging.** Use them to identify latency issues, transcription errors, or unexpected LLM responses.

***

## Quick actions

| Action | Description |
| - | - |
| **Refresh** | Reload the call list |
| **Stop Queued Calls** | Cancel pending calls in the queue |
| **Download Records** | Export call data as CSV. Large exports are built in the background and listed on the [Reports](https://www.bolna.ai/docs/agent-setup/reports.md) page |

> [!TIP]
>
> Export call data as CSV for analysis in spreadsheet tools or to share with your team.

***

## Next steps

> [card] [Extractions tab](https://www.bolna.ai/docs/agent-setup/analytics-tab.md)
>
> Configure webhooks and post-call tasks

> [card] [Get execution API](https://www.bolna.ai/docs/api-reference/executions/get_execution.md)
>
> Access call data programmatically

> [card] [Agent Studio](https://www.bolna.ai/docs/agent-setup/overview)
>
> Configure your agent settings

> [card] [Batch calling](https://www.bolna.ai/docs/outbound/batch-calling.md)
>
> Set up automated calling campaigns


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.