> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Bolna AI Updates for September, 2025

> Explore the latest features, improvements, and API updates introduced in September 2025 for Bolna Voice AI agents.

**29th Sep, 2025**

## Phone Number Compliance Application Requirement

* Introduced mandatory compliance application process for purchasing phone numbers on Bolna platform
* Users must now submit business verification documents before purchasing dedicated phone numbers:
  * CIN (Corporate Identification Number) certificate
  * GST registration details and certificate
* One-time application with 12-24 hour review process
* Enhanced security and regulatory compliance for telecommunications services
* Learn more:
  * [Compliance Requirements Overview](https://www.bolna.ai/docs/compliance-application/introduction) - Understand why compliance is required and what documents you need
  * [Step-by-Step Submission Guide](https://www.bolna.ai/docs/compliance-application/how-to-submit-guide.md) - Complete walkthrough of the application process

**27th Sep, 2025**

## Added Anthropic support for LLM

* Support for the following [Anthropic](https://www.bolna.ai/docs/anthropic.md) models. Learn more about Anthropic models from their [official website](https://www.anthropic.com).
  1. `claude-sonnet-4`

## Added Sarvam and AssemblyAI transcriber support

* [Sarvam](https://www.bolna.ai/docs/sarvam-transcriber.md) transcriber for Speech to Text (STT) capabilities with 11 Indian languages including English, Hindi, Bengali, Tamil, Telugu, Kannada, Malayalam, Marathi, Gujarati, Punjabi, and Odia.
* [AssemblyAI](https://www.bolna.ai/docs/assemblyai.md) transcriber for Speech to Text (STT) capabilities with real-time English streaming capabilities

**24th Sep, 2025**

## Concurrency model at sub-account scope

* Concurrency limits can now be configured at the sub-account level, allowing multiple calls or batches to run in parallel instead of being queued one after another. See how to configure concurrency when creating a sub-account in the ([API doc](https://www.bolna.ai/docs/api-reference/sub-accounts/create.md))

## Batch Webhook Notifications

* Users can now attach a webhook URL to a batch at upload time. When the batch status changes —  `processed`, `scheduled`, `queued`, `running`, `completed` or `stopped`,  webhook updates will be sent automatically to track the progress of batches in real time.

![Voice Lab clone voices feature interface in Bolna showing one-click voice cloning with audio sample upload](https://mintcdn.com/bolna-54a2d4fe/cpIUeODcZQK1jwMr/images/batch_webhook_field.png?fit=max\&auto=format\&n=cpIUeODcZQK1jwMr\&q=85\&s=0b1a2a968fb50ee9d0fad57a43efe72a)

**15th Sep, 2025**

## Voice AI Agents Template Library

The Voice AI Agents library now includes the following pre-built template agents to help you get started quickly with Bolna Voice AI:

* [Recruitment Voice AI agent](https://www.bolna.ai/docs/agent-templates/recruitment-agent.md)
* [Customer Support Voice AI agent](https://www.bolna.ai/docs/agent-templates/customer-support-agent.md)
* [Cart Abandonment Voice AI agent](https://www.bolna.ai/docs/agent-templates/cart-abandonment-agent.md)
* [Lead Qualification Voice AI agent](https://www.bolna.ai/docs/agent-templates/lead-qualification-agent.md)
* [Onboarding Voice AI agent](https://www.bolna.ai/docs/agent-templates/onboarding-agent.md)
* [Front Desk Voice AI agent](https://www.bolna.ai/docs/agent-templates/front-desk-agent.md)
* [COD Confirmation Voice AI agent](https://www.bolna.ai/docs/agent-templates/cod-confirmation-agent.md)
* [Announcements Voice AI agent](https://www.bolna.ai/docs/agent-templates/announcements-agent.md)
* [Reminders Voice AI agent](https://www.bolna.ai/docs/agent-templates/reminders-agent.md)
* [Surveys Voice AI agent](https://www.bolna.ai/docs/agent-templates/surveys-agent.md)
* [Property Tech Voice AI agent](https://www.bolna.ai/docs/agent-templates/property-tech-agent.md)
* [Dentist Appointment Voice AI agent](https://www.bolna.ai/docs/agent-templates/dentist-appointment-agent.md)
* [Salon Booking Voice AI agent](https://www.bolna.ai/docs/agent-templates/salon-booking-agent.md)
* [Weekend Planner Voice AI agent](https://www.bolna.ai/docs/agent-templates/weekend-planner-agent.md)
* [Sales Credit Card Voice AI agent](https://www.bolna.ai/docs/agent-templates/sales-credit-card-agent.md)
* [Sales Loans Voice AI agent](https://www.bolna.ai/docs/agent-templates/sales-loans-agent.md)

**11th Sep, 2025**

## API Updates

* Cumulative view of all sub-account usage ([API doc](https://www.bolna.ai/docs/api-reference/sub-accounts/all_usage.md))

**9th Sep, 2025**

## API Updates

* Outbound calls in `queued` or `scheduled` state can be stopped before executions ([API doc](https://www.bolna.ai/docs/api-reference/calls/stop_call.md))

**8th Sep, 2025**

## Passing headers in Custom Function tools

* Passing custom `headers` is now supported on [function tooling](https://www.bolna.ai/docs/tool-calling/custom-function-calls).

![Passing custom headers in your custom functions](https://mintcdn.com/bolna-54a2d4fe/dqQQbSWEk--ocwH1/images/tool-calling/custom_function.png?fit=max\&auto=format\&n=dqQQbSWEk--ocwH1\&q=85\&s=a251dacf2050f973513c2621d378d12e)

Function tool example with headers


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.