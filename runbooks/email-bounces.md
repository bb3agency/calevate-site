# Email bounces and complaints (D-1130)

Resend stops delivering to an address that hard-bounced or marked our email as spam, and a send
to it still looks accepted. Its webhook tells us; we then skip that address at send time,
record the email as not delivered, show the owner "Emails to … are bouncing" on Settings >
Alerts, and raise `email_address_bouncing`.

## Set it up once, in one press (founder)

1. Resend > API Keys > Create: **Full access**. The key we send mail with can only send.
2. Admin console > **Operations > Webhooks > Resend email reports > Open**: paste it, **Connect
   Resend**. That makes the webhook in Resend with the right address and events (or puts right and
   switches back on the one already there) and saves its signing secret here. The key is used once
   and kept nowhere.
3. Delete that key in Resend. Press **Test the address**.

## Or by hand, in the Resend dashboard

1. Resend > Webhooks > Add Webhook.
2. Endpoint URL: `https://api.whybvoice.com/hooks/v1/resend`.
3. Events to tick (`notifications/email_events.SUBSCRIBE_TO`): `email.bounced`,
   `email.complained`, `email.delivered`, `email.delivery_delayed`, `email.failed`,
   `email.suppressed`, `suppression.added`, `suppression.removed`. Leave opens and clicks off;
   they are answered and ignored.
4. Open the new webhook's page and copy its signing secret (it starts `whsec_`).
5. Admin console > Platform configuration > Credentials and keys > `resend_webhook_secret`:
   paste it and save. Nobody else handles it; it is never put in a file.
6. In Resend, send a test event from the webhook page. It should show as succeeded. A 503
   means step 5 is not done (`resend_webhook_not_configured`); a 401 means the secret pasted is
   not this webhook's. Operations > Webhooks then shows "Last heard".

Resend switches off an address that keeps failing. We alarm (`webhook_silent`) when an email sent
more than a day ago (a console setting) was never reported on; **Connect** switches it back on.

If Resend rotates the secret, it signs with the old and the new one for a while; paste the new
one within that window.

## When `email_address_bouncing` fires

The alarm names the recipient's domain and which of our senders it was (`alerts`, `billing`,
`notifications`, `security`). Find the address:

```
sudo -u postgres psql whyb -c "SELECT address, state, purpose, bounce_type, bounce_subtype, blocked_at FROM email_suppressions WHERE state IN ('hard_bounce','complaint','suppressed') ORDER BY blocked_at DESC LIMIT 20"
```

- `hard_bounce`: the mailbox does not exist or refuses mail. The owner fixes or replaces it.
- `complaint`: someone marked our email as spam. Ask the owner before sending there again.
- `suppressed`: Resend will not send there after earlier failures.

The owner can press **Try again** on Settings > Alerts once the mailbox works; that clears our
block. Resend keeps its own list: if it still suppresses the address, the next email is reported
again and the line comes back. To lift Resend's block, remove the address in Resend >
Suppressions; `suppression.removed` then clears ours too. A billing address change is an admin
change (Admin > the client > Profile).

Operator alarm emails are never skipped, so an operator address on Resend's list keeps being
sent to and keeps being suppressed there: fix it in Resend.
