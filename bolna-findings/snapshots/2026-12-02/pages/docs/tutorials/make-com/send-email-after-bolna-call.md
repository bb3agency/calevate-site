> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Integrating make.com with Bolna AI to send emails

> Discover how to automate email notifications after a Bolna Voice AI phone call using Make.com for your automations and workflows.

> [!TIP]
>
> Connect Bolna with any of your favorite apps in just a few clicks using [official bolna's make.com integrations](https://www.make.com/en/integrations/bolna).

## Overview and requirements

1. Bolna account. You may create a free Bolna account by [signing up on Bolna](https://platform.bolna.ai/sign-up)
2. A Bolna Voice AI agent which will be making the calls
3. Official Bolna's Make.com **`Bolna Watch end of Phone call`** trigger integration

## Steps to send emails after a Bolna AI phone call is completed

**1. Create a webhook connection on Make.com**

Follow the [webhook connection guide](https://www.bolna.ai/docs/tutorials/make-com/create-bolna-webhook-connection.md) to create a webhook connection and generate a webhook URL.

![Make.com scenario with Bolna Watch end of Phone call trigger module for automated email notifications after Voice AI calls](https://mintcdn.com/bolna-54a2d4fe/n6ISBDZpjo2_6G0U/images/tutorials/make-com/send_email_after_bolna_call_step_1.png?fit=max\&auto=format\&n=n6ISBDZpjo2_6G0U\&q=85\&s=fe1be74104f0d551388bf16c7b56b475)

Adding "Bolna Watch end of Phone call" module to make.com

**2. Add the email module. For this tutorial, we've used Gmail. You can use any other Email Provider as well.**

![Gmail module configuration in Make.com showing email automation setup with Bolna Voice AI call completion data](https://mintcdn.com/bolna-54a2d4fe/n6ISBDZpjo2_6G0U/images/tutorials/make-com/send_email_after_bolna_call_step_2.png?fit=max\&auto=format\&n=n6ISBDZpjo2_6G0U\&q=85\&s=c683f03286d084f0b40aea741998f547)

Adding GMail module with Bolna AI

Please note:

1. If you want to use any extraction details, it will be provided as a JSON under `"extracted_data"` as shown below. Please refer to [extracting conversation data](https://www.bolna.ai/docs/prompting/using-extractions) for more details and using it.

```json using extracted content theme={"system"}
...
...
"extracted_data": {
  "address": "Market street, San francisco",
  "salary_expected": "100k USD"
},
...

```

2. Any dynamic variables you pass for making the call, can be retrieved from `"context_details" > "recipient_data"` as shown below:

```json using user details theme={"system"}
...
"context_details": {
  "recipient_data": {
    "name": "Harry",
    "email": "harry@hogwarts.com"
  },
  "recipient_phone_number": "+19876543210"
},
...
```

**3. Running & testing the entire scenario**

![Make.com scenario execution showing successful Bolna Voice AI and Gmail integration workflow testing](https://mintcdn.com/bolna-54a2d4fe/n6ISBDZpjo2_6G0U/images/tutorials/make-com/send_email_after_bolna_call_step_3.png?fit=max\&auto=format\&n=n6ISBDZpjo2_6G0U\&q=85\&s=ca7339b0dcce31206b9b82f99d0f11be)

Running Bolna + Gmail scenario on make.com

**4. Receiving the email**

![Gmail inbox showing automated email notification sent by Make.com after Bolna Voice AI call completion](https://mintcdn.com/bolna-54a2d4fe/n6ISBDZpjo2_6G0U/images/tutorials/make-com/send_email_after_bolna_call_step_4.png?fit=max\&auto=format\&n=n6ISBDZpjo2_6G0U\&q=85\&s=70108f3c2e7cc75330e1f2d33671ec2a)

Make.com successfully sends the email after Bolna AI call is completed


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.