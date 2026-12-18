# HubSpot app: founder steps to go live (OPERATIONS gate A-3)

**The app already exists**: created on 18 Dec 2026 in portal 248428361 as project `whyb-voice`, app
**WHYB Voice** (uid `whyb_voice_app`). Its client ID and redirect URL are in our admin console. Only
the client secret is left: do step 5, then save the secret in step 6. Steps 1 to 4 are for a later
change to the app, from a machine whose CLI is not signed in. The source in `infra/hubspot/` carries
that project name and uid, so an upload updates this app; another name or uid would make a second one
with a different client ID.

What it declares (`infra/hubspot/src/app/app-hsmeta.json`):

- name **WHYB Voice**, OAuth, distribution `marketplace` (`private` installs only in
  allow-listed accounts; every client's portal must be able to install it);
- redirect URL `https://app.whybvoice.com/oauth/callback/hubspot`;
- required scopes `oauth`, `crm.objects.contacts.read`, `crm.objects.contacts.write`,
  exactly `oauth.HUBSPOT_SCOPES` (a test holds the two equal). Notes on a contact need no
  other scope.

Field rules and the CLI commands are HubSpot's own: developers.hubspot.com/docs/apps/
developer-platform/build-apps/app-configuration and …/create-an-app (read 18 Dec 2026).

## Steps

1. Install Node.js (the LTS from nodejs.org), then the CLI: `npm install -g @hubspot/cli@latest`.
   Check: `hs --version`.
2. `hs account auth`. It opens HubSpot's personal access key page (also reachable as
   **Development → Keys → Personal Access Key**). Choose the developer account, press
   **Show**, then **Copy**; a first key asks which permissions to give it, and it needs
   **Developer tools** access to upload projects. Paste it into the terminal. Type or paste
   it yourself; never into a chat or a file in this repo. The CLI keeps it in
   `~/.hscli/config.yml`, outside the repo
   (developers.hubspot.com/docs/developer-tooling/local-development/hubspot-cli/
   personal-access-key, read 18 Dec 2026).
3. `cd infra/hubspot` from the repo root.
4. `hs project upload`. It builds and deploys; a red build names the field it refused. If it asks to
   create a project, stop: it is signed in to another account, or the project name changed.
5. `hs project open` → the app **WHYB Voice** under Project Components → **Auth** tab.
   Under Client credentials copy the **Client ID** and **Client secret**.
6. Ops console → Integrations → CRM: save **HubSpot OAuth client ID**, the client secret,
   and **HubSpot OAuth redirect URL** = `https://app.whybvoice.com/oauth/callback/hubspot`.
7. Test on a HubSpot portal of your own: Integrations → HubSpot →
   **Connect HubSpot** → choose the portal → allow → **Test** ("connected and we can read
   it"). Add a "Save to CRM" action on a test agent, call it twice: one contact, updated
   the second time, with a note of each call. Add a "Know the caller" lookup and check the
   agent greets you by the contact's name. Then **Disconnect** and check the portal's
   Connected apps no longer lists WHYB Voice.

## Open questions (gate A-3 stays open until each is answered)

- How many portals can install a `marketplace` app before it is listed. HubSpot's
  configuration page does not say; if installs stop, the answer is in the developer
  account's app listing page, and listing the app is the fix.
- Which `token_type_hint` the revoke endpoint expects: its page names the field without
  values; we send RFC 7009's `refresh_token`. If **Disconnect** leaves WHYB Voice in the
  portal's Connected apps, the log line `oauth_revoked` shows HubSpot's status.

## Changing it later

Edit `infra/hubspot/src/app/app-hsmeta.json`, then `hs project upload` again. A new
required scope goes into `oauth.HUBSPOT_SCOPES` in the same change, and every connected
client must press **Reconnect** once to grant it.
