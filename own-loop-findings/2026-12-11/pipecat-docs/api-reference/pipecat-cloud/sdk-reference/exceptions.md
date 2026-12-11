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

# Error Handling

> Handle errors from the Pipecat Cloud Python SDK: exception types raised by deployment and session operations, and how to catch them.

The Pipecat Cloud SDK defines several exception classes to help you handle different error conditions.

## Base Exception Class

### Error

Base class for the SDK's exceptions, with one exception of its own:
[`ConfigFileError`](#configfileerror) subclasses `Exception` directly, so
catching `Error` will not catch it.

```python theme={null}
from pipecatcloud.exception import Error

try:
    # SDK operation
except Error as e:
    print(f"A Pipecat Cloud error occurred: {e}")
```

## Session Errors

### AgentStartError

Raised when an agent fails to start.

```python theme={null}
from pipecatcloud.exception import AgentStartError

try:
    response = await session.start()
except AgentStartError as e:
    print(f"Failed to start agent: {e}")
    if e.error_code == "PCC-AGENT-AT-CAPACITY":
        print("Agent pool at capacity. Try again later.")
    elif e.error_code == "PCC-1002":
        print("No API key provided.")
```

`Session.start()` raises this for every failure it can report — a missing
API key, an agent that doesn't exist, an agent that isn't ready, and
capacity limits — so `error_code` is how you tell them apart.

#### Properties

**message** `string`

Error message with details about the failure, prefixed with the error code.

**error\_code** `string | None`

The API's error code, such as `PCC-1002` or `PCC-AGENT-AT-CAPACITY`. See
[Troubleshooting](https://docs.pipecat.ai/pipecat-cloud/fundamentals/error-codes.md) for what each one
means. `None` when the failure carried no structured error body.

### AgentNotHealthyError

Defined and exported by the package, but nothing in the SDK raises it. An
agent that isn't in a ready state surfaces as an
[`AgentStartError`](#agentstarterror) instead, so catch that:

```python theme={null}
try:
    response = await session.start()
except AgentStartError as e:
    print(f"Failed to start agent: {e}")
    print("Check agent status with: pipecat cloud project status my-agent")
```

> [!NOTE]
>
> It appears in `pipecatcloud.__all__`, so it is importable and safe to
> reference in an `except` clause — it just won't ever match.

## Authentication Errors

### AuthError

Raised when authentication fails or token has expired.

```python theme={null}
from pipecatcloud.exception import AuthError

try:
    # Operation requiring authentication
except AuthError:
    print("Your session has expired. Please log in again.")
    # Prompt user to reauthenticate
```

#### Properties

**message** `string` (default: 'Unauthorized / token expired. Please run `pipecat cloud auth login` to login again.')

Message explaining the authentication failure.

## Configuration Errors

### ConfigError

Raised when there are issues with configuration storage or retrieval.

```python theme={null}
from pipecatcloud.exception import ConfigError

try:
    # Operation requiring config
except ConfigError as e:
    print(f"Configuration error: {e.message}")
    # Guide user to fix configuration
```

#### Properties

**message** `string` (default: 'Failed to update configuration')

Message explaining the configuration issue.

### ConfigFileError

Raised when the configuration file is malformed. Unlike every other
exception here it subclasses `Exception` rather than
[`Error`](#error), so a broad `except Error` won't catch it.

```python theme={null}
from pipecatcloud.exception import ConfigFileError

try:
    # Operation requiring config file
except ConfigFileError:
    print("Your configuration file is invalid or corrupted.")
    print("Try recreating it with: pipecat cloud auth login")
```

### InvalidError

Raised when an invalid operation is attempted.

```python theme={null}
from pipecatcloud.exception import InvalidError

try:
    # Potentially invalid operation
except InvalidError as e:
    print(f"Invalid operation: {e}")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.