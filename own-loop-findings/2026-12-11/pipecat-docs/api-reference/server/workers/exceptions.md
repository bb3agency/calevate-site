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

# Exceptions

> Error types for Pipecat job coordination: JobError and the exceptions raised by JobContext-based single-agent jobs.

## JobError

```python theme={null}
from pipecat.pipeline.job_context import JobError
```

Raised when a single-agent job (via [`JobContext`](https://docs.pipecat.ai/api-reference/server/workers/types#jobcontext)) is cancelled due to a worker error or timeout. When the worker isn't ready within the timeout, `job()` raises [`JobGroupError`](#jobgrouperror) instead.

```python theme={null}
try:
    async with self.job("worker", params=JobParams(payload=data, timeout=30)) as j:
        async for event in j:
            ...
    print(j.response)
except (JobError, JobGroupError) as e:
    print(f"Job failed: {e}")
```

## JobGroupError

```python theme={null}
from pipecat.pipeline.job_context import JobGroupError
```

Raised when a job group (via [`JobGroupContext`](https://docs.pipecat.ai/api-reference/server/workers/types#jobgroupcontext)) is cancelled due to a worker error or timeout. Also raised if agents are not ready within the specified timeout.

```python theme={null}
try:
    async with self.job_group("w1", "w2", params=JobGroupParams(payload=data, timeout=30)) as jg:
        async for event in jg:
            ...
    print(jg.responses)
except JobGroupError as e:
    print(f"Job group failed: {e}")
```


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.