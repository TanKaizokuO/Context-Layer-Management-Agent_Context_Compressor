# Model providers

Every provider takes a `ModelRequest` (system, prompt, model, optional JSON schema) and returns a
`ModelResponse` (text, structured data, usage).

| Provider | `--provider` | Calls | Billed to |
|---|---|---|---|
| `FakeProvider` | `fake` | none; canned replies, never a result | nothing |
| `ReplayProvider` | `replay` | none; reads cassettes | nothing |
| `ClaudeCodeProvider` | `claude-code` | the `claude` CLI | the subscription login |
| `AnthropicProvider` | `anthropic` | the Anthropic API | an API key |

Live providers need `--max-calls`. Retries count against it.

## Anthropic API

**Status: not yet run against the live API.** Its tests use a mock HTTP transport and a stand-in
for the SDK, so they show what it sends and how it handles replies, not that the API accepts it.

### Setup

```
uv sync --extra eval --extra anthropic    # or: pip install 'ctxlayer[anthropic]'
export ANTHROPIC_API_KEY=...
uv run ctxlayer bench run --split dev --compressors summary --provider anthropic \
    --max-calls 50 --cassettes .cache/api-cassettes
```

`--provider` is an option of `bench run`. `compress`, `doctor` and `bench calibrate` use the
Claude Code CLI only.

A cassette is keyed by model, system prompt, prompt and schema, not by provider. With the default
`bench/cassettes`, a run replays the replies that Claude Code recorded there. Pass an empty
`--cassettes` directory, as above, to get replies from the API.

### The key

- It is read from `ANTHROPIC_API_KEY` only. `ANTHROPIC_AUTH_TOKEN` and saved SDK logins are not
  used in its place.
- Cassettes never hold requests. The key is replaced by `[redacted]` in reply text and in error
  messages, in case a server echoes it.
- The SDK still reads `ANTHROPIC_BASE_URL` and `ANTHROPIC_CUSTOM_HEADERS`. A base URL set there
  receives the key.

### Request

One Messages API call with `model`, `system`, one user message and `max_tokens` of 16,000. No
tools and no sampling options are sent. Thinking tokens count toward `max_tokens`
([troubleshooting](https://platform.claude.com/docs/en/build-with-claude/structured-outputs/troubleshooting)).

A schema is sent as `output_config.format` with `type: "json_schema"`, and the JSON is read from
the text blocks of the reply
([structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs),
read 2026-12-24; the older `output_format` field is deprecated).

On Claude 5.5 and earlier models, which include `claude-haiku-5-5`, an `enum` value can come back
with different capitalisation
([earlier models](https://platform.claude.com/docs/en/build-with-claude/structured-outputs/earlier-models)).
The provider returns it as received.

### Errors

| What happens | Result |
|---|---|
| HTTP 429 (rate limit or spend cap) | `QuotaError` with the `retry-after` value; no retry |
| Stop reason other than `end_turn`, such as `refusal` or `max_tokens` | `ProviderError`; no retry |
| Schema asked for and the reply is not JSON | `ProviderError`; no retry |
| Connection failure, timeout (180 s) or HTTP 5xx | one retry, then `ProviderError` |
| Any other HTTP error | `ProviderError`; no retry |
| SDK not installed, or no key | `ProviderError` before any call |

The SDK's own retries are turned off, so that `--max-calls` counts every attempt. A spend limit
that you set yourself can return HTTP 400
([errors](https://platform.claude.com/docs/en/api/errors)), which is a `ProviderError`.

### Usage and cost

Input tokens are `input_tokens` plus the two cache fields. Latency is wall time and includes the
network. Cost is a list-price estimate from `src/ctxlayer/eval/pricing.py`, not a bill; a model
that is not in that table records 0.0, meaning no estimate.
