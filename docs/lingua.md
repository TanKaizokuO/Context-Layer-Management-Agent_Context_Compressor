# LLMLingua-2 (`lingua`)

The `lingua` compressor runs Microsoft's [LLMLingua](https://github.com/microsoft/LLMLingua)
package in its LLMLingua-2 mode ([paper](https://arxiv.org/abs/2403.12968)): a small model labels
each token as keep or drop. It runs on the CPU and makes no model API calls.

```sh
make setup-lingua   # extra, model and token encodings; needs the network
make test-lingua    # the real model on one dev transcript, offline
```

It is an optional extra. Without it, or without the model in the local cache, compressing fails
with an error that names `make setup-lingua`. Nothing falls back on its own: choose `extractive`
if you want the standard-library compressor. A transcript that already fits its budget is
returned unchanged and loads nothing.

## Pinned parts

| Part | Version | Licence |
|---|---|---|
| `llmlingua` | 0.2.2 (April 2024, marked "Alpha" on PyPI) | MIT |
| Model [`microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank`](https://huggingface.co/microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank) | revision `5f0c82792b7ea14c6484e015b6a072009496b7f2` | Apache-2.0 |
| `torch` | 2.16.0, from the PyTorch CPU index (no CUDA packages) | |
| `transformers` | 5.27.1 | |

The model is loaded from a local snapshot of that revision, with `trust_remote_code` off.

## How it is called

- Each turn is compressed on its own, so turn ids survive. A turn with no text left has no line.
- Options: `force_reserve_digit=True`, `drop_consecutive=True`,
  `force_tokens=["\n", ".", "?", "!", ","]`.
- The model tends to keep more than asked, so the rate is lowered and the call repeated, up to 3
  times, until the text fits.
- Each turn is rebuilt from the kept words, so spacing can differ from the source.
- Numbers and the forced tokens are kept at any rate. Text dense in them may not reach
  a small budget. The result then carries the `over_budget` warning, and the benchmark cuts it at
  the budget, as for any compressor.
- `meta.load_s` is the model load time. `usage.latency_s` is compression time without it.

## Feasibility check, 2026-12-24

Measured before the wrapper was written, on the development machine: Python 3.12,
torch 2.16.0+cpu, transformers 5.27.1.

| Item | Finding |
|---|---|
| BERT model size | 709 MB |
| CPU time | 4-14 s per 2,300-3,700 tokens; 4, 8 and 16 threads made no clear difference |
| Peak memory | 1.2 GB |
| Environment size | 1.1 GB |
| Kept at a target of 0.50 / 0.20 | 0.53 / 0.22 |
| XLM-RoBERTa large model (2.2 GB, MIT) | loads and compresses; 22-43 s for 3,700 tokens on a busy CPU, so not the default |

## Measured with this wrapper

One run on 2026-12-24 (Intel Core Ultra 9 285H, other programs running), on the transcript that
`make test-lingua` uses, at a budget of 0.25:

| Item | Value |
|---|---|
| Source tokens | 8,636 |
| Budget | 2,159 |
| Output tokens | 2,119 |
| Passes, final rate | 3, 0.168 |
| Compression time, all passes | 109.7 s |
| Model load time | 3.4 s |
| Warnings | none |

It is slow because each pass compresses every turn again. `make test-lingua` took 124 s. The command:

```sh
TIKTOKEN_CACHE_DIR=$PWD/.cache/tiktoken HF_HUB_OFFLINE=1 uv run --frozen --offline python -c "
from pathlib import Path
from ctxlayer.compressors import base
from ctxlayer.eval import dataset
from ctxlayer.tokens import TiktokenCounter
from ctxlayer.types import Budget

path = Path('bench/scenarios/dev/dev-spring-kyoto-trip.json')
transcript = dataset.render(dataset.load_scenario(path)).transcript
counter = TiktokenCounter()
budget = Budget(counter.count(transcript.render()) // 4)
result = base.spec_for('lingua').factory(base.Resources(counter)).compress(transcript, budget)
print(result.source_tokens, budget.max_tokens, result.output_tokens, result.meta)
print(result.usage.latency_s, result.warnings)
"
```
