> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Using Plivo for inbound calls

> How-to guide for configuring Plivo to route inbound calls to a Bolna voice agent by creating an XML Application and assigning it to a phone number.

## Make inbound calls from dashboard

1. Navigate to the agent and copy the inbound URL displayed

![Inbound API URL copying process in Bolna agent configuration for setting up Plivo webhook integration with Voice AI agents](https://mintcdn.com/bolna-54a2d4fe/DqJpudnR0YtgOS49/images/inbound_plivo_step_1.gif?s=a53bf9e4d89ab853d9afa80e7a395b5f)

Copy Inbound API URL

2. Next, you'll need to create a `XML Application` in [Plivo Console](https://console.plivo.com/voice/applications/) as illustrated here:

[https://www.plivo.com/docs/voice/use-cases/receive-incoming-calls/node#xml-assign-a-plivo-number-to-your-application](https://www.plivo.com/docs/voice/use-cases/receive-incoming-calls/node#xml-assign-a-plivo-number-to-your-application)

![Plivo Console XML Application creation interface showing voice application setup for Bolna Voice AI integration](https://mintcdn.com/bolna-54a2d4fe/DqJpudnR0YtgOS49/images/inbound_plivo_step_2.png?fit=max\&auto=format\&n=DqJpudnR0YtgOS49\&q=85\&s=59491184d30f0858d25de374f7692741)

Plivo setup XML Application

3. Paste the copied link in Step#1 above in following text boxes and save your Application. Note the Application Name:

* `Primary Answer URL`
* `Hangup URL`

![Plivo XML Application configuration showing Primary Answer URL and Hangup URL setup for Bolna Voice AI webhook integration](https://mintcdn.com/bolna-54a2d4fe/DqJpudnR0YtgOS49/images/inbound_plivo_step_3.png?fit=max\&auto=format\&n=DqJpudnR0YtgOS49\&q=85\&s=47644ea5ff4ed8603003d36ff7301f8b)

Plivo Bolna inbound setup

![Plivo inbound setup workflow showing complete XML Application configuration process for Bolna Voice AI agent integration](https://mintcdn.com/bolna-54a2d4fe/DqJpudnR0YtgOS49/images/inbound_plivo_step_3.gif?s=39e68ba60d119be3d6e3bf30e1e481a2)

Plivo Bolna inbound setup flow

4. Go to your `Active Numbers` and select the phone number for which you want to assign the Bolna AI. Select the XML Application in this step and save it by clicking on `Update Number`.

![Plivo active numbers configuration showing phone number assignment to XML Application for Bolna Voice AI call routing](https://mintcdn.com/bolna-54a2d4fe/DqJpudnR0YtgOS49/images/inbound_plivo_step_4.gif?s=59247ef63b2a7df8f35e30c305312c3c)

Plivo select incoming number

5. Voila! All set. Now try placing a call to the selected Plivo phone number and have your conversation with Bolna AI

## Next steps

> [card] [Using Plivo](https://www.bolna.ai/docs/plivo)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.