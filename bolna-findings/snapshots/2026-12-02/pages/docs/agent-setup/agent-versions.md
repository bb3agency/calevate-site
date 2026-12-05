> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Agent versions

> Save your agent as a new version, view or edit versions that aren't live, test-call a version, and choose which version is live and handling calls.

Agent versions let you try out changes to an agent without touching the configuration that's handling calls. You can keep several saved versions of an agent. Exactly one of them is **live**.

> [!NOTE]
>
> This page covers agents built in Agent Studio. For graph agents, see [Graph agent version history](https://www.bolna.ai/docs/graph-agent/version-history.md).

***

## The version switcher

The agent header shows a version chip, such as **v1 · Live**, next to the call history icon. Click it to open the **Versions** list. The list shows every saved version of the agent, when it was created and edited, and which version is live. Versions that aren't live are marked **Not live**.

Each row has these actions:

| Action | Description |
| - | - |
| **Rename** | Change the version's name. Names help you tell versions apart in tests and call logs |
| **View** | Open the version read-only |
| **Edit** | Open the version in the editor so you can change it. It stays not live |
| **Make live** | Make this version the one that handles calls |
| **Delete** | Delete the version |

View, Edit, Make live and Delete are available only for versions that aren't live.

***

## Save as a new version

To save your changes as a new version instead of updating the live one:

**1. Make your changes**

Edit the agent as usual.

**2. Open the save menu**

In the bottom-right action bar, click the arrow next to **Save agent**.

**3. Save as a new version**

Choose **Save agent as a new version**. The new version is created and isn't live. The live version keeps taking calls.

Clicking **Save agent** itself still saves your changes to the live version.

***

## View a version

Click **View** on a version in the switcher. The editor loads that version read-only, with a banner saying which version you're viewing and which version is live. **Save agent** is disabled while you view a version.

From the banner you can:

* **Make live**: make the version you're viewing live.
* **Edit**: switch to editing the version.
* **Back to live**: return to the live version.

> [!WARNING]
>
> Opening another version discards any unsaved changes in the editor. Save first if you want to keep them.

***

## Edit a version that isn't live

Click **Edit** on a version in the switcher, or **Edit** in the viewing banner. The banner changes to **Editing** and the save button reads **Save to** followed by the version's name, for example **Save to v2**.

Saving updates only that version. The live version doesn't change, and you stay on the version you're editing. Click **Discard** in the banner to drop your unsaved changes.

***

## Test a version

While you're viewing or editing a version, **Get a call from agent** places the test call using that version, not the live one. Use this to compare a new version against the live version before you make it live.

***

## A/B test versions in a batch

To compare versions on real calls, turn on **A/B test versions** when you upload a batch. The batch's calls are split across two to four versions by the percentages you set. Other calls keep using the live version. See [Test agent versions against each other](https://www.bolna.ai/docs/outbound/batch-calling.md#test-agent-versions-against-each-other). For every way to A/B test versions, including individual API calls and [workflow agent nodes](https://www.bolna.ai/docs/workflows/ab-testing.md), see [A/B test agent versions](https://www.bolna.ai/docs/agents/ab-testing.md).

***

## Inbound calls

Inbound numbers always answer with the live version. While a version that isn't live is open, the **Inbound Calling** toggle, the **Inbound number** selector and the **Set inbound number** buttons are disabled. Switch back to the live version to change inbound settings. See [Inbound Calling settings](https://www.bolna.ai/docs/agent-setup/inbound-tab.md).

***

## Make a version live

Click **Make live** on a version in the switcher, or in the viewing banner. The version starts handling calls, and the editor reloads with it as the live version.

***

## Delete a version

Click **Delete** on a version in the switcher and confirm. A deleted version can no longer be viewed, edited or made live. Calls that already ran on it keep their transcripts and still show it as their version. This can't be undone.

You can't delete the live version. Make another version live first.

***

## Versions in call history

When you select an agent in [call history](https://www.bolna.ai/docs/agent-setup/call-history), the table shows a **Version** column with the version each call ran on. Use the version filter to show calls from a single version.

***

## Next steps

> [card] [Agent builder overview](https://www.bolna.ai/docs/agent-setup/overview)
>
> Learn the rest of Agent Studio

> [card] [Call history](https://www.bolna.ai/docs/agent-setup/call-history)
>
> Compare calls across versions


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.