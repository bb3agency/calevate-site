---
agent:
  instructions: Use this search API to find relevant content across this site with keywords or natural-language queries, instead of crawling individual pages. Results are returned in Markdown.
  endpoint: https://docs.pipecat.ai/.well-known/search?q={query}
  method: GET
  documentation: https://developers.cloudflare.com/ai-search/how-to/search-for-agents/
---

> ## Documentation Index
> Fetch the complete documentation index at: https://docs.pipecat.ai/llms.txt
> Use this file to discover all available pages before exploring further.

# JevClassifier

> JevClassifier and JevClient answer classifier questions through Jev, TypeSafe's hosted classification model, with calibrated probabilities.

## Overview

`JevClassifier` answers [classifier questions](https://docs.pipecat.ai/api-reference/server/classifiers/overview.md) through Jev, TypeSafe's hosted classification model. All the questions about one state go to Jev in one request, and an answer typically comes back in about a tenth of a second. Jev's probabilities are calibrated, so a threshold such as "act when the probability is above 0.8" means the same thing from one question to the next.

A `JevClassifier` asks through a `JevClient`, which holds the HTTP/2 connection, adds the auth header, retries when Jev is busy, and counts tokens. Build the classifier with an API key to give it a client of its own, or pass a `JevClient` to share one connection between several classifiers.

> [card] [Classifier Questions](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-classifiers.py)
>
> Ask yes/no, choice, and score questions about a call transcript. Runs by
> default.

> [card] [Questions About an Image](https://github.com/pipecat-ai/pipecat/blob/main/examples/features/features-classifiers-images.py)
>
> Ask about an image, such as a frame from a camera. Runs by default.

## Installation

```bash theme={null}
uv add "pipecat-ai[typesafe]"
```

*The `jev` extra and the `pipecat.classifiers.jev` modules are deprecated in v1.13.0 and will be removed in 2.0.0. Use the `typesafe` extra and `pipecat.classifiers.typesafe.jev` instead.*

## Prerequisites

A Jev API key from [TypeSafe](https://typesafe.ai), usually set as an environment variable:

```bash theme={null}
TYPESAFE_API_KEY=...
```

## Configuration

### JevClassifier

```python theme={null}
from pipecat.classifiers.typesafe.jev.classifier import JevClassifier
```

**api\_key** `str | None` (default: None)

Jev API key, when the classifier should have a client of its own. One of
`api_key` and `client` is required.

**client** `JevClient | None` (default: None)

A client to share with other classifiers. One of `api_key` and `client` is
required.

**model** `str` (default: jev-1.13.0)

The Jev model a client of its own asks.

**base\_url** `str` (default: [https://api.typesafe.ai](https://api.typesafe.ai))

Where a client of its own sends its questions.

**timeout** `float` (default: 10.0)

Seconds a client of its own waits for an answer before raising
`ClassifierError`.

**name** `str | None` (default: None)

Name of the classifier, as it appears in logs and metrics.

### JevClient

```python theme={null}
from pipecat.classifiers.typesafe.jev.client import JevClient
```

**api\_key** `str` *required*

Jev API key.

**base\_url** `str` (default: [https://api.typesafe.ai](https://api.typesafe.ai))

Where the API is served.

**model** `str` (default: jev-1.13.0)

The Jev model to ask. It is pinned so thresholds you tune against it keep
holding. `jev-latest` follows TypeSafe's newest release.

**timeout** `float` (default: 10.0)

Seconds to wait for a reply before raising `ClassifierError`.

**max\_retries** `int` (default: 3)

How many times to retry a request Jev refused because it was busy (HTTP 429 or
529\), with exponential backoff.

## Usage

### Basic Usage

```python theme={null}
import os

from pipecat.classifiers.base_classifier import YesNoQuestion
from pipecat.classifiers.typesafe.jev.classifier import JevClassifier

classifier = JevClassifier(api_key=os.getenv("TYPESAFE_API_KEY"))

results = await classifier.yes_no(
    "Hi, you've reached Dana. Leave a message.",
    {"voicemail": YesNoQuestion(instructions="is this a voicemail greeting?")},
)
results["voicemail"].is_yes  # True
results["voicemail"].probability  # 0.97
```

Most of the time you don't call the classifier yourself: you pass it to a component that asks it, such as [`VoicemailDetector`](https://docs.pipecat.ai/api-reference/server/extensions/voicemail) or [`UIWorker`](https://docs.pipecat.ai/api-reference/server/workers/ui-worker).

### Sharing a Client

Several classifiers can share one `JevClient`, and with it one connection pool and one token count:

```python theme={null}
from pipecat.classifiers.typesafe.jev.classifier import JevClassifier
from pipecat.classifiers.typesafe.jev.client import JevClient

client = JevClient(api_key=os.getenv("TYPESAFE_API_KEY"))

voicemail = VoicemailDetector(classifier=JevClassifier(client=client))
ui_worker = MyUIWorker("ui", llm=ui_llm, classifier=JevClassifier(client=client))
```

A client the classifier created is closed in the classifier's `cleanup()`. A shared client is left open, so close it yourself with `await client.close()` when every classifier using it is done.

### Opening the Connection Early

`setup()` opens the connection to Jev ahead of the first question, so the first answer does not pay for the TLS handshake. Components that own a classifier, such as `VoicemailDetector`, call it for you. If the connection cannot be opened at setup, a warning is logged and the first question opens it instead.

## JevClassifier Properties

| Property | Type | Description |
| - | - | - |
| `client` | `JevClient` | The client this classifier asks through. |
| `model` | `str` | The Jev model the questions go to. |

## JevClient Reference

### Properties

| Property | Type | Description |
| - | - | - |
| `model` | `str` | The Jev model the questions go to. |
| `usage` | `JevUsage` | Tokens used so far over every request, as `input_tokens` and `output_tokens`. |

### Methods

#### connect

```python theme={null}
await client.connect()
```

Opens the connection to Jev. It connects once: a client shared by several classifiers is connected by each of them, and only the first call sends anything. Raises `ClassifierError` if Jev could not be reached or refused the request.

#### close

```python theme={null}
await client.close()
```

Closes the connection pool.

## Metrics

After every call, a `JevClassifier` reports the time it took as `ProcessingMetricsData` and the tokens Jev used as `LLMUsageMetricsData` through its [`on_metrics`](https://docs.pipecat.ai/api-reference/server/classifiers/overview#on_metrics) event.

## Notes

* **Limits**: a choice question takes at most 255 options, available as `JEV_MAX_CHOICE_OPTIONS` in `pipecat.classifiers.typesafe.jev.classifier`. A question with more raises `ClassifierError` before anything is sent.
* **Images**: Jev can see images, so `supports_images` is `True` and `ask()`, `yes_no()`, `choice()` and `score()` take images in `inputs=`. Jev takes PNG and JPEG images, 256 to 1568 pixels on each side, and rejects images outside those limits rather than resizing them. A WebP image raises `ClassifierError` before any request. TypeSafe offers images as a preview, so the limits may change between Jev releases.
* **Errors**: a rejected request (the error includes the reason Jev gave, such as `Jev rejected the request: HTTP 400: Invalid image request.`), a busy Jev after every retry, an unreachable server, or a reply missing an answer all raise `ClassifierError`.
* **Idle connections** are kept open for 240 seconds, so a gap between questions does not cost a new TLS handshake.


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.