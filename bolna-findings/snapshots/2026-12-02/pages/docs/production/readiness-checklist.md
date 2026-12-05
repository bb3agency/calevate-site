> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Production readiness checklist for voice AI agents

> What to verify before a Bolna voice AI agent calls real customers: telephony, compliance, quality, observability, concurrency, cost and failure handling.

Run this before the first campaign, not after the first incident. Each item links to the page that does the work.

## Telephony and numbers

* [ ] Production number is provisioned — [bought from Bolna](https://www.bolna.ai/docs/buying-phone-numbers), or on your own [Twilio](https://www.bolna.ai/docs/twilio), [Plivo](https://www.bolna.ai/docs/plivo), [Exotel](https://www.bolna.ai/docs/exotel), [Vobiz](https://www.bolna.ai/docs/vobiz) account or [SIP trunk](https://www.bolna.ai/docs/sip-trunking/connect-carrier.md)
* [ ] Inbound calls are routed to the right agent — [Route inbound callers](https://www.bolna.ai/docs/agent-setup/inbound-tab.md)
* [ ] Caller ID displays correctly at the destination, including internationally
* [ ] For India: DLT and number-series requirements met — [India DLT compliance](https://www.bolna.ai/docs/compliance-application/introduction); [Truecaller verification](https://www.bolna.ai/docs/truecaller-verification.md) if branding matters

## Conversation quality

* [ ] At least 20 test calls made on the production configuration — [Test before you call real customers](https://www.bolna.ai/docs/production/test-before-calling-customers.md)
* [ ] Interruption and latency settings tuned on real calls — [Tune interruptions and speed](https://www.bolna.ai/docs/agent-setup/engine-tab.md)
* [ ] Transcriber verified against your actual vocabulary and languages — [The agent mishears words](https://www.bolna.ai/docs/troubleshooting/agent-mishears-words.md)
* [ ] Escalation path tested end to end — [Transfer a call to a human](https://www.bolna.ai/docs/tool-calling/transfer-calls.md)
* [ ] Agent behaves sensibly on voicemail, wrong numbers, and silence — [End a call automatically](https://www.bolna.ai/docs/outbound/hangup-calls.md)

## Compliance and guardrails

* [ ] Calling-hour restrictions enabled — [Set guardrails and quiet hours](https://www.bolna.ai/docs/outbound/calling-guardrails.md)
* [ ] Do-not-call handling in place — [Block unwanted callers](https://www.bolna.ai/docs/customizations/block-incoming-callers.md)
* [ ] Recording, retention and data-residency requirements confirmed — [Security and data handling](https://www.bolna.ai/docs/concepts/security), [Where your data lives](https://www.bolna.ai/docs/enterprise/data-residency.md)

## Observability

* [ ] Webhook endpoint live, with all three Bolna IPs whitelisted — [Get results with webhooks](https://www.bolna.ai/docs/post-call/polling-call-status-webhooks)
* [ ] Your handler acts on `completed`, not `call-disconnected`
* [ ] Extractions defined for the fields the business actually needs — [Extract data from conversations](https://www.bolna.ai/docs/prompting/using-extractions)
* [ ] Someone owns a daily review of failed calls — [Calls fail or drop early](https://www.bolna.ai/docs/troubleshooting/calls-fail-or-drop-early.md)

## Scale and cost

* [ ] Concurrency requirement calculated and provisioned — [Plan concurrency](https://www.bolna.ai/docs/enterprise/concurrency-management.md)
* [ ] Cost per call measured on real traffic, not estimated — [Control cost per call](https://www.bolna.ai/docs/production/control-cost-per-call.md)
* [ ] Wallet balance monitored, with an alert before it can block calls
* [ ] Retry policy defined — [Handle failures and retries at scale](https://www.bolna.ai/docs/production/failures-and-retries-at-scale.md)

## Access

* [ ] Team members invited with the right roles — [Manage your organization and team](https://www.bolna.ai/docs/enterprise/organization)
* [ ] Client or business-unit separation set up if needed — [Manage multiple clients](https://www.bolna.ai/docs/enterprise/sub-accounts.md)
* [ ] API keys rotated out of anything shared during development

***

> [!TIP]
>
> Ship the first campaign small and deliberately: a few hundred calls to a known segment, reviewed manually the same day. The checklist catches configuration gaps; only real traffic catches prompt gaps.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.