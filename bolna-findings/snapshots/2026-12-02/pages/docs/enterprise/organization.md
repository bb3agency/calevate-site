> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Managing your organization & team

> Learn how to manage your Bolna organization, invite team members, and configure roles and permissions for secure and efficient voice AI operations.

## Overview

Your Bolna Organization is the central hub for all your voice AI resources. It acts as a top-level container for your team members, voice agents, billing information, API keys, and overall settings. Proper organization management is key to scaling your operations securely and efficiently.

Within an organization, you can manage access for different team members, monitor usage across all your agents, and configure security policies that apply to your entire team.

> [!TIP]
>
> This is an Enterprise feature.
>
> Please reach out to us at [enterprise@bolna.ai](mailto:enterprise@bolna.ai) or schedule a call [https://www.bolna.ai/book-demo](https://www.bolna.ai/book-demo) for more information.

## Managing team members

In the left sidebar, expand **Settings → Organisation** and select **Team Members** to open the **Team Members** tab of **Organisation settings**. You can invite new members to your organization and assign and edit roles based on their responsibilities. This ensures that team members only have access to the resources they need to perform their jobs.

![Organisation settings page on the Team Members tab with an Invite Member button and a table of Name, Email, Role, Status, Date Invited and Actions](https://mintcdn.com/bolna-54a2d4fe/s-EV9D56nVtqen2O/images/organization/team-members.png?fit=max\&auto=format\&n=s-EV9D56nVtqen2O\&q=85\&s=c36728b41d49f320b427cca2e9d3888d)

Team Members tab of Organisation settings

* **Invite Members**: Organization Admins can invite new users via email with the **Invite Member** button on the **Team Members** tab.
* **Assign Roles**: Each member is assigned a role that dictates their level of access and permissions within the organization.
* **Edit Roles**: Organization Admins can edit the access level of existing users by selecting the organization role they want to assign to their members.

## Roles and permissions

Bolna uses a simple two-role system to manage access control within your organization.

* **Admin**: Has full, unrestricted access to the organization. Admins can manage billing, invite or edit member roles, create and delete agents, and manage all API keys. They have complete control over all settings.

* **Member**: Has limited access designed for operational tasks. Members can place calls on existing agents. They can create and manage their own API keys but cannot access API keys belonging to the admin or other members. Members are restricted from performing most delete operations (like deleting agents).

## Editing existing user roles

![Actions column of the Team Members table showing a pencil edit icon and a delete icon beside a member row](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/organization/edit-role.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=d78a3cb7b8a20cf201df9ec1ff16c190)

The Actions column holds the edit and remove icons for each member

* In order to update existing user roles, click the pencil icon in the **Actions** column for the user whose organization role you want to edit.

![Edit Member Role dialog showing the member's email, a Role dropdown set to Admin, and Cancel and Save Changes buttons](https://mintcdn.com/bolna-54a2d4fe/vlPn4lzPQ372t9yX/images/organization/edit-role-dialog.png?fit=max\&auto=format\&n=vlPn4lzPQ372t9yX\&q=85\&s=5730d594000297b1253a660b75883f20)

Edit Member Role dialog

* This opens the **Edit Member Role** dialog where you pick the new **Role** and click **Save Changes**.

## Removing members

Organization Admins can remove a member, or revoke an invite that has not been accepted yet, with the delete icon in the **Actions** column of the **Team Members** tab.

Removing an active member does not delete their work. Their agents, sub-accounts and other resources are transferred to another Admin in the organization:

* **Transfer resources to**: In the removal dialog, pick the Admin who should inherit the member's resources. The dropdown lists the other active Admins in your organization.
* **Default**: Leave the selection empty and the resources go to the organization's longest-standing Admin.

> [!TIP]
>
> Revoking an invite that was never accepted removes only the invite — there are no resources to transfer, so no Admin needs to be selected.

## Usage & billing

**Settings → Organisation → Account Info** shows the per-minute pricing breakdown (voice agent cost, telephony and Bolna platform) and your concurrency tier, while the **Invoices** tab holds your invoicing history. See [how to download invoices](https://www.bolna.ai/docs/pricing/download-invoices.md) for step-by-step instructions, including for individual accounts.

> [!TIP]
>
> The organization's balance is shared across all users. All usage from both Admin and Member accounts is deducted from this single, centralized balance.

## API keys

Both Admins and Members can generate API keys for programmatic access. However, access is scoped based on role:

* **Admin Keys**: Have full permissions and can perform any action via the API.
* **Member Keys**: Are restricted to the same permissions as the Member role. They can be used to call agents but cannot perform most of the delete or edit actions. Members can delete and create their own API Keys while not having access to the admins or other member's keys.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.