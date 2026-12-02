> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Getting help

> Find Bolna support channels, community resources, and status updates, plus what details to include when reporting an agent, call, or platform issue.

Stuck on something, or think you've found a bug? Here's where to look and who to contact, depending on what you need.

## Community & resources

> [card] [Slack community](https://www.bolna.ai/join-slack)
>
> Ask questions and get real-time help from the Bolna team and other builders.

> [card] [Ask Bolna](https://www.bolna.ai/docs/ask-bolna.md)
>
> Ask the AI assistant in your dashboard about your account, Bolna features or your prompts.

> [card] [Documentation](https://www.bolna.ai/docs/introduction.md)
>
> Search these docs from the bar at the top of any page, or browse the sidebar by topic.

> [card] [FAQs](https://www.bolna.ai/docs/frequently-asked-questions.md)
>
> Quick answers to the questions we hear most often — pricing, concurrency, phone numbers, and more.

> [card] [Agent templates](https://www.bolna.ai/docs/agent-templates)
>
> Ready-made prompts and configs for common use cases — lead qualification, support, scheduling, and more.

> [card] [YouTube](https://www.youtube.com/@BolnaVoiceAI)
>
> Tutorials, demos, and walkthroughs for building and deploying voice agents.

> [card] [Status page](https://status.bolna.ai)
>
> Check real-time platform status, ongoing incidents, and maintenance notices before filing a report.

> [!TIP]
>
> Before reaching out, check the [Status Page](https://status.bolna.ai) — if there's an ongoing incident, it's likely already being tracked there.

## Direct support channels

| Channel | Contact | Use for |
| - | - | - |
| **General Support** | [support@bolna.ai](mailto:support@bolna.ai) | Technical issues, account/billing questions, feature requests |
| **Enterprise & Sales** | [enterprise@bolna.ai](mailto:enterprise@bolna.ai) | Enterprise plan, sub-accounts, on-premise deployments, data residency, custom pricing — or [schedule a call](https://www.bolna.ai/book-demo) |
| **Regulated Numbers & Compliance** | [compliance@bolna.ai](mailto:compliance@bolna.ai) | LOA requests and DLT/TRAI compliance for regulated Indian phone numbers |
| **Security & Certifications** | [support@bolna.ai](mailto:support@bolna.ai) | HIPAA, SOC 2, GDPR certification requests, and VAPT report requests — see [Security](https://www.bolna.ai/docs/concepts/security) |

## What to include when reporting an issue

The faster we can reproduce a problem, the faster we can fix it. Include the following details depending on the issue type.

> [accordion] Agent behavior issues
>
> * Agent ID and agent type (single-prompt or [graph agent](https://www.bolna.ai/docs/graph-agent/introduction))
> * What you expected the agent to do vs. what it actually did
> * Steps to reproduce, including any inputs or user\_data variables passed
> * The relevant `execution_id` and conversation transcript, if the issue happened on a live or test call

> [accordion] Call quality issues
>
> * The `execution_id` (call ID), phone number, and timestamp of the call
> * Direction (inbound/outbound) and telephony provider used
> * A description of the issue — latency, dropped audio, wrong transcription, premature hangup, etc.
> * Raw logs for the call, pulled via [Get Execution Raw Logs](https://www.bolna.ai/docs/api-reference/executions/get_execution_raw_logs.md) or the **Raw logs** tab under **Monitor → Debugging** in the dashboard

> [accordion] Platform / dashboard issues
>
> * Browser and version
> * Steps to reproduce
> * Screenshots or the exact error message shown
> * The account email associated with your Bolna workspace

> [accordion] Batch calling issues
>
> * The `batch_id` and affected recipient row(s) from your CSV
> * Expected vs. actual outcome for those recipients
> * Whether the issue affects the whole batch or specific recipients — see [Batch Calling](https://www.bolna.ai/docs/outbound/batch-calling.md)

## Enterprise support

> [!TIP]
>
> Enterprise customers get a dedicated Slack channel with premium support, priority response times, and a dedicated engineer who knows your use case. See the [Enterprise Plan](https://www.bolna.ai/docs/enterprise/plan) or reach out at [enterprise@bolna.ai](mailto:enterprise@bolna.ai).


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.