> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Bolna AI Updates for December, 2024

> Explore the latest features, improvements, and API updates introduced in December 2024 for Bolna Voice AI agents.

**24th December, 2024**

## Batch Management Enhancements

* Download batches that have been uploaded
* Display batch call status breakdown for better tracking

## API Updates

* Batches APIs - Added breakdown for batches executions ([API doc](https://www.bolna.ai/docs/api-reference/batches/get_batch.md))

**18th December, 2024**

## New Features

* Added Cartesia TTS support for voice synthesis
* Implemented voicemail detection for Twilio & Plivo calls
* Enabled call hangup using prompts (see [hangup live calls on Bolna](https://www.bolna.ai/docs/outbound/hangup-calls.md))
* Introduced multi-agent prompt building (see [multi-agent prompt](https://www.bolna.ai/docs/graph-agent/introduction))

**10th December, 2024**

## Major Platform Updates

* Added support for over 40+ languages (see [supported languages](https://www.bolna.ai/docs/customizations/multilingual-languages-support))
* Knowledge Bases are now functional in all supported languages and work together with LLM-driven context (see [ingesting and using KBs](https://www.bolna.ai/docs/knowledge-base))
* Revamped batches for simpler processing and management (see [using batches](https://www.bolna.ai/docs/outbound/batch-calling.md))
* Added call hangup information for all calls

## Improvements & Migrations

* Changed `execution_id` notation from `{agent_id}#{timestamp}` to a unique `{uuid}` format.
* The execution ID overhaul addresses previous scaling issues and product complications.

## API Updates

#### New APIs

* Get call details using only `execution_id` ([API doc](https://www.bolna.ai/docs/api-reference/executions/get_execution.md))
* Set inbound agent programmatically ([API doc](https://www.bolna.ai/docs/api-reference/inbound/agent.md))
* Get a list of all added voices for your account ([API doc](https://www.bolna.ai/docs/api-reference/voice/get_all.md))

#### API changes

* Call APIs - Outbound calls will now return the unique `execution_id` ([API doc](https://www.bolna.ai/docs/api-reference/calls/make.md))
* Batches APIs - removed redundant need of `agent_id` wherever applicable ([API doc](https://www.bolna.ai/docs/api-reference/batches/overview))
* Execution APIs - removed redundant need of `agent_id` wherever applicable ([API doc](https://www.bolna.ai/docs/api-reference/executions/overview))


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.