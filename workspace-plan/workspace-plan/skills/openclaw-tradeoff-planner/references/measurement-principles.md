# Measurement principles

## What discovery measures

`discover_models.py` sends a GET request to `/v1/models`.
This measures:
- whether the endpoint is reachable
- how long that request took
- which model ids the endpoint returned

It does not measure capability, TTFT, or throughput.

## What the health probe time means

Health probe time is the elapsed wall-clock time of the `/v1/models` request.
It is useful as a lightweight endpoint responsiveness signal.
It is not equivalent to chat inference latency.

## What TTFT means

TTFT means time to first token.
The probe sends a streaming chat request and records how long it takes until the first token-like event appears.
If the backend does not expose a first token event, TTFT may be unavailable.

## What E2E latency means

E2E means end-to-end latency.
The probe sends a non-streaming chat request and records the wall-clock time until the full response arrives.
This includes request handling, model compute, and response transmission.

## What tokens per second means

The probe reads `usage.completion_tokens` from the response.
It estimates generation throughput as:

`tps = completion_tokens / max((e2e_ms - ttft_ms) / 1000, 0.001)`

This is intended to approximate decoding throughput after the first token.
If TTFT is unavailable, the estimate becomes less precise.
