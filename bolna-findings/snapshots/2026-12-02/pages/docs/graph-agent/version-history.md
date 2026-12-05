> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Version history

> View every saved version of your graph agent in the version history sheet and restore any previous version with a single click, without losing history.

Every time you save a graph agent, the platform creates a version snapshot. The Version history sheet shows all past versions and lets you restore any of them.

***

## Opening version history

Click **Version history** in the toolbar — the clock icon, which appears once the agent has been saved at least once. A sheet slides in over the right side of the canvas, listing all saved versions in reverse chronological order.

![Version history sheet open over the graph canvas, listing v2 with a Restore button and v1 tagged Current, each with its save timestamp](https://mintcdn.com/bolna-54a2d4fe/K8nkTcLHvQdEi_0R/images/graph-agent/version_history_sheet.png?fit=max\&auto=format\&n=K8nkTcLHvQdEi_0R\&q=85\&s=be43a0a2358a9532f7d57c2950fa4646)

***

## Version list

Each version row shows:

* **Version number** — `v1`, `v2`, and so on, in save order.
* **Saved at** — the date and time the version was created.
* **Current** — badge on the version the agent is running.
* **Restore** — button on every other version.

***

## Restoring a version

1. Find the version you want to restore in the list.
2. Click **Restore** on that row.
3. The editor reloads with the restored version's graph.

> [!WARNING]
>
> Restoring a version replaces the current graph with the restored version's graph. Your current unsaved changes are discarded. Save first if you want to preserve them.

> [!NOTE]
>
> Restoring a version creates a new save rather than overwriting history. The restored version appears as the new most-recent entry. The full version history is preserved.

***

## Versioning vs export

| | Version history | Export |
| - | - | - |
| **Automatic** | Yes — every save creates a version | No — manual |
| **Stored on server** | Yes | No (local file) |
| **Shareable** | No | Yes |
| **Rollback** | Click Restore | Import the file |
| **History depth** | All saves | One file per export |

Use version history for routine rollbacks. Use export when you need a portable copy to share or archive.

## Next steps

> [card] [Import / export](https://www.bolna.ai/docs/graph-agent/import-export.md)

> [card] [Graph agents overview](https://www.bolna.ai/docs/graph-agent/introduction)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.