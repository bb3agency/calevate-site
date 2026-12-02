> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# SIP headers on SIP trunk calls

> Read P-Asserted-Identity, Diversion and custom X- headers from inbound SIP trunk calls as prompt variables, and send your own on outbound calls and transfers.

SIP headers carry information alongside a call. On a SIP trunk you can read your carrier's headers on inbound calls, and send headers of your own on outbound calls and on transfers.

| Direction | What you can do | Where it is set |
| - | - | - |
| Inbound | Read `P-Asserted-Identity`, `Diversion`, `Call-ID` and custom `X-` headers into prompt variables | Agent, `sip_header_variables` |
| Outbound | Send your own headers on every call the agent places | Agent, `sip_headers` |
| Transfer | Send your own headers on the call to the transfer target | Transfer tool, `sip_headers` |

## Inbound header variables

Bolna passes these headers from your carrier's INVITE to the agent:

* `P-Asserted-Identity`, `Diversion` and `Call-ID`
* custom headers whose name starts with `X-`, such as `X-CALLERNO` or `X-UCID`: the first 20 on the INVITE, each with a value of at most 256 characters. Names starting with `X-Bolna-` are reserved and never passed.

Other headers on the INVITE do not reach the agent. To use a header, map it to a variable name on the agent; the variable then appears in `recipient_data` and in the prompt as `{variable_name}`. Header names match regardless of case, so a mapping for `X-CALLERNO` also reads `x-callerno`.

The variable holds the header's value exactly as your carrier sent it, display name and parameters included, for example `"Asha" <sip:+919876543210@203.0.113.10>`. If the INVITE carries the same header more than once, the first one is used. A header that is not on a call, or that is not passed because of the limits above, leaves its variable empty; the call still goes ahead.

**1. Open the agent's inbound settings**

Open the agent, go to the **Calling** tab and set **Telephony Provider** to **SIP Trunk**. The **SIP Header Variables** section appears under **Inbound Calling**.

**2. Map the headers**

Click **Add header**. Enter the header name on the left, for example `P-Asserted-Identity` or `X-CALLERNO`, and the variable name on the right, for example `caller_identity`. A header name a SIP trunk never passes, such as `User-to-User`, shows a warning.

![Agent Calling tab, SIP Header Variables section under Inbound Calling, with P-Asserted-Identity mapped to caller\_identity and Diversion mapped to diverted\_from](https://mintcdn.com/bolna-54a2d4fe/7dEowS9LSMkFi965/images/sip-trunks/agent-sip-header-variables.png?fit=max\&auto=format\&n=7dEowS9LSMkFi965\&q=85\&s=d9e13dad7afded6a0b505d994747bcd9)

Mapping P-Asserted-Identity to a variable

**3. Use the variable**

Reference it in the prompt or welcome message, for example `The network reports the caller as {caller_identity}.`

The **Ingest lookup key** below the mappings can pick one of these headers to look the caller up in your [caller data](https://www.bolna.ai/docs/customizations/identify-incoming-callers.md) instead of `from_number`. The lookup uses the header's full value, so your data source has to store it in the same form.

## Outbound header templates

Headers you set on the agent go on every INVITE the agent places through a trunk: single calls, batches and workflow calls. Each value is a template, and `%(name)s` in it is replaced with that call's variable, typically from the `user_data` you pass when [placing the call](https://www.bolna.ai/docs/sip-trunking/outbound-calls.md).

```json theme={"system"}
{
  "X-Account-Id": "%(account_id)s",
  "X-Campaign": "renewals-q4"
}
```

A call with `"user_data": {"account_id": "48219"}` sends `X-Account-Id: 48219` and `X-Campaign: renewals-q4`. A header whose value comes out empty, because the call has no such variable, is left off that call.

**1. Open the agent's tools**

Save the agent with **Telephony Provider** set to **SIP Trunk**, then open its **Tools** tab. **SIP headers on outbound calls** is at the bottom of the **Function Tools for LLM Models** card.

**2. Add headers**

Click **Add header**, enter the name and the value, and click **Save headers**.

![Agent Tools tab, SIP headers on outbound calls section, with an X-Account-Id header whose value is %(account\_id)s, and Add header and Save headers buttons](https://mintcdn.com/bolna-54a2d4fe/7dEowS9LSMkFi965/images/sip-trunks/agent-sip-headers-outbound.png?fit=max\&auto=format\&n=7dEowS9LSMkFi965\&q=85\&s=bd977744b82d8749f1b7dd7d5987e3fb)

Outbound SIP headers on the Tools tab

A call uses the headers saved on the agent version it runs on.

### Header rules

These apply to outbound and transfer headers on SIP trunk agents. Bolna refuses to save a header whose name or template breaks them. A value that breaks them only once a variable is filled in, for example by running past 120 characters, is left off that call.

| Rule | Detail |
| - | - |
| Name | Letters, digits and dashes, up to 64 characters. Each name once, ignoring case. |
| Value | Up to 120 characters after substitution. No quotes, pipes, curly braces, backslashes or control characters. |
| Reserved for Bolna | Any name starting with `X-Bolna-`, plus `X-Client-Call-Id` and `X-Trunk` |
| Owned by SIP | `Via`, `From`, `To`, `Call-ID`, `CSeq`, `Contact`, `Route`, `Record-Route`, `Max-Forwards`, `Content-Length`, `Content-Type`, `Authorization`, `Proxy-Authorization`, `P-Asserted-Identity`, `P-Preferred-Identity`, `Remote-Party-ID`, `Privacy`, `Diversion`, `History-Info`, `Refer-To`, `Referred-By`, `Replaces`, `Require`, `Proxy-Require`, `Supported`, `Allow`, `Session-Expires`, `Min-SE`, `Expires`, `Event` |

### Headers Bolna adds

Every outbound and transfer INVITE on a trunk also carries two headers of Bolna's own, which you can use to match your carrier's records to Bolna's:

| Header | Value |
| - | - |
| `X-CLIENT-CALL-ID` | The Bolna execution ID of the call |
| `X-TRUNK` | The trunk ID |

## Transfer-leg headers

When an agent on a SIP trunk [transfers a call](https://www.bolna.ai/docs/sip-trunking/call-transfer.md), the call to the transfer target carries the headers set on that transfer tool, not the agent's outbound headers. Values use the same `%(name)s` templates and the same rules. On an inbound call, the variables include your mapped header variables and any caller data, so you can forward what the carrier told you about the caller.

In the dashboard, the **Transfer Call** tool shows **Custom SIP headers** when the destination is **SIP trunk (URI)**. Through the API, a transfer tool's `sip_headers` apply whichever destination type it uses.

## Using the API

Set both agent-level fields with the [agent PATCH](https://www.bolna.ai/docs/api-reference/agent/v2/patch_update.md) endpoint. Send `null` to clear either one.

```bash Inbound header variables theme={"system"}
curl -X PATCH https://api.bolna.ai/v2/agent/<agent_id> \
  -H "Authorization: Bearer <api_key>" \
  -H "Content-Type: application/json" \
  -d '{
    "agent_config": {
      "sip_header_variables": {
        "P-Asserted-Identity": "caller_identity",
        "Diversion": "diverted_from"
      }
    }
  }'
```

```bash Outbound header templates theme={"system"}
curl -X PATCH https://api.bolna.ai/v2/agent/<agent_id> \
  -H "Authorization: Bearer <api_key>" \
  -H "Content-Type: application/json" \
  -d '{
    "agent_config": {
      "sip_headers": {
        "X-Account-Id": "%(account_id)s",
        "X-Campaign": "renewals-q4"
      }
    }
  }'
```

A header that breaks a rule is refused with `400`, for example `reserved header X-Trunk`.

A transfer tool carries its headers in its `param`, next to the destination:

```json theme={"system"}
{
  "call_transfer_number": "+918045670000",
  "sip_headers": {
    "X-Caller-Identity": "%(caller_identity)s"
  }
}
```

See [Transfer calls](https://www.bolna.ai/docs/tool-calling/transfer-calls.md) for the rest of the transfer tool.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.