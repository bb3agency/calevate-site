> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Starting a call

> The one write action in the bolna-cli dashboard: press s on an agent to place a real call through a guided flow with a live status view.

The dashboard is deliberately [read-mostly](https://www.bolna.ai/docs/cli/dashboard/overview#read-mostly-on-purpose) — with exactly one exception. Press `s` from an agent's detail view to place a real call, guided through a few screens instead of a single command.

This is the dashboard's equivalent of [`bolna call start`](https://www.bolna.ai/docs/cli/commands/call-start) — same confirmation, same balance check, same real money spent — just walked through visually instead of typed as flags.

## The flow

**1. Enter a recipient**

A prompt asks for the number to call, validated as [E.164](https://en.wikipedia.org/wiki/E.164) format (`+14155551234`) before you can continue. An invalid format is rejected right there, before anything is sent anywhere.

**2. Confirm**

A confirmation screen shows the agent, the recipient, and your account's **real current wallet balance** — pulled fresh, not cached. Nothing dials until you explicitly answer `y`.

```
Start a call?

  Agent        Front Desk Concierge
  Recipient    +14155551234
  Balance      $482.19

(y/n)
```

This never fires automatically. There's no "skip confirmation" option inside the dashboard flow — for that, use [`bolna call start --yes`](https://www.bolna.ai/docs/cli/commands/call-start) from a script instead.

**3. Watch it live**

Once confirmed, the screen switches to a live view with an animated waveform, polling the call's status every 1.5 seconds until it reaches a final state (`completed`, `no-answer`, `failed`, etc.).

**4. Read the transcript**

When the call ends, the same screen shows the full transcript — no separate lookup needed, no need to copy an execution ID into another command.

## See also

> [card] [bolna call start](https://www.bolna.ai/docs/cli/commands/call-start.md)
>
> The same flow, scriptable from the command line

> [card] [Dashboard overview](https://www.bolna.ai/docs/cli/dashboard/overview)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.