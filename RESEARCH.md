# Context Layer Management: Research

Research date: 2026-12-18. Goal: turn a one-line idea into a portfolio project that reads as strong work to hiring managers for software and AI engineering roles.

## 1) Project snapshot

- **Spec (README.md):** "a skill that lets agents compress their context window into a shorter size while retaining all the important facts." Usable by sub-agents and main agents. Status: idea stage.
- **Working interpretation:** a portable, agent-side capability that (a) compresses an agent's working history (conversation turns, tool outputs, sub-agent traces) and (b) shows which important facts survived.
- **Main risk in the spec:** "retaining all the important facts" is unmeasured, and any compression is lossy. A portfolio version has to define "important fact" operationally and measure retention.
- **Competitive context (Dec 2026):** compaction is already a first-party platform feature. Anthropic ships server-side compaction, context editing (tool-result clearing), and a client-side memory tool. Claude Code auto-compacts near the window limit. A generic "summarize the context" skill would look like a re-implementation. The differentiation has to come from measurement, fact-level provenance, portability (Agent Skills format), and a model-agnostic runtime.

## 2) Landscape: similar OSS and tools

| Name | Link | What it does | Gap to exploit |
|---|---|---|---|
| Anthropic compaction (server-side) | https://platform.claude.com/docs/en/build-with-claude/compaction | Server replaces older turns with a Claude-written summary. Threshold mode and on-demand mode (beta). | Claude-only. The summary is opaque, and the docs give no fact-retention measurement. |
| Claude Code auto-compact and /compact | https://code.claude.com/docs/en/context-window | Compacts automatically near the limit. /compact can take focus instructions (per third-party guides). | Closed loop. The user cannot inspect what was dropped, and there is no eval. |
| Anthropic context editing and memory tool | https://www.anthropic.com/news/context-management and https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool | Context editing clears stale tool results. The memory tool gives the app a client-side `/memories` directory to implement. | Storage and clearing primitives only. No distillation policy, no retention report. |
| LLMLingua / LongLLMLingua / LLMLingua-2 | https://github.com/microsoft/LLMLingua and https://arxiv.org/abs/2403.12968 | Token-level prompt compression with a small LM. LLMLingua-2 uses token classification distilled from GPT-4 and is reported 3x-6x faster. | Token-level pruning is not fact-aware and does not manage agent state over time. |
| ACON | https://github.com/microsoft/acon and https://arxiv.org/abs/2510.00615 | Optimizes natural-language compression guidelines from paired success and failure trajectories. Reports 26-54% lower peak tokens with task performance largely kept. | Research code. Needs trajectory data. Not packaged as a reusable skill. |
| Letta (formerly MemGPT) | https://github.com/letta-ai/letta | Agent runtime with self-editing memory blocks and archival memory. | A whole framework, not a drop-in layer for an existing agent. |
| Mem0 | https://github.com/mem0ai/mem0 and https://arxiv.org/abs/2504.19413 | Extracts, consolidates, and retrieves salient facts from conversations. Paper evaluates on LOCOMO. | A memory service, not an in-session context compressor. Star counts vary by source (one listing shows about 64k; unverified). |
| Zep / Graphiti | https://github.com/getzep/graphiti and https://arxiv.org/abs/2501.13956 | Temporal knowledge graph. Facts carry validity windows, and the bi-temporal model separates event time from ingestion time. | Needs graph infrastructure. Its provenance model is a strong template for the fact ledger. |
| Hindsight | https://arxiv.org/abs/2512.12818 | Agent memory split into world, experience, opinion, and observation networks. Keeps objective facts separate from opinions. Reports 83.6% on LongMemEval with a 20B backbone (arXiv abstract). | A paper with a demo version. Code link not verified in this research. |
| LongMemEval | https://arxiv.org/abs/2410.10813 and https://github.com/xiaowu0162/LongMemEval | Benchmark: 500 questions over chat histories, five memory abilities. Reports about a 30% accuracy drop for commercial assistants on sustained interactions. | Evaluation harness to reuse, not a product. |
| LoCoMo | https://arxiv.org/abs/2402.17753 and https://github.com/snap-research/locomo | Benchmark: 50 very long dialogues (about 300 turns, about 9K tokens on average). | Evaluation harness to reuse. |

**Gap to exploit:** no portable, open tool that (1) compresses working memory for any agent, (2) reports which facts survived with evidence, and (3) ships as an Agent Skill that other agents can load.

## 3) Cutting-edge technologies and approaches

- **Server-side compaction and context editing.** Anthropic's compaction API summarizes older turns on the server. Docs show a `compact_20260112` threshold mode and a newer on-demand mode. Beta header versions differ across pages (`compact-2026-01-12` vs `compact-2026-09-04`), so confirm before building against it.
- **Client-side memory tool.** Claude emits memory operations, and the app executes them against storage it controls. Paths are scoped to `/memories`, and the handler must reject traversal outside that path. This is a good place to show security awareness.
- **Agent Skills open standard.** A skill is a folder with a `SKILL.md` file (metadata plus instructions) and optional scripts and references. Anthropic published it in December 2025 and has said it is donating the standard to the Agentic AI Foundation. Anthropic says more than 70 platforms have adopted it (Anthropic's claim, not independently verified).
- **Token-level compression.** LLMLingua-2 frames compression as token classification (keep or drop) and reports 2x-5x compression ratios with lower latency.
- **Learned compression guidelines.** ACON improves compressor instructions from failure cases, then distills the compressor into a smaller model.
- **Fact-centric memory.** Graphiti's bi-temporal facts and Hindsight's fact/opinion split both support a structured "fact ledger" with provenance and validity.
- **Context-engineering principles.** Anthropic's engineering guidance treats context as a finite, high-signal resource. Liu et al. ("Lost in the Middle," TACL 2024) show a U-shaped retrieval curve: information in the middle of long contexts is recalled worst. Placement matters when you compress.
- **Sub-agent isolation.** Sub-agents work in clean context and return condensed results. The specific "1,000-2,000 token" return figure came from a secondary guide and was not verified against Anthropic's text.

## 4) Innovative features to add (ranked)

| # | Feature | Impact | Effort | Why it matters |
|---|---|---|---|---|
| 1 | Fact-retention eval harness: generate probe questions from source transcripts, answer them before and after compression, report recall by fact category | High | M | Turns "retains all facts" into a number. This is the most important differentiator. |
| 2 | Pinned-fact ledger with provenance (source turn IDs) and validity (superseded or updated) | High | M | Makes compression auditable. Every dropped or changed fact is traceable. |
| 3 | Pluggable compressors behind one interface: extractive (LLMLingua-2 for tool outputs), abstractive summary, fact ledger | High | M | Shows engineering trade-off thinking with a comparison table of ratio, recall, latency, and cost. |
| 4 | Agent Skill packaging (`SKILL.md` plus scripts) and an MCP server wrapper | High | S | Portable across agents. Matches the open standard. |
| 5 | Position-aware packing: place pinned facts at the start and end of the compressed context | Med | S | Addresses the lost-in-the-middle effect with a cheap, testable change. |
| 6 | Memory-tool backend: implements the client handler for `/memories` with traversal checks, so compressed state persists across sessions | Med | S | Shows the platform primitive integrated correctly, including path safety. |
| 7 | Sub-agent handoff packet: compress a sub-agent trace into a return object with a fact list and token count | Med | S | Concrete multi-agent use case. |
| 8 | Learned compression guidelines from failure pairs (ACON-style) | Med | L | Strong research signal. Keep as a stretch goal. |
| 9 | Before-and-after token and cost dashboard | Low | S | Useful demo element. Not a technical differentiator on its own. |
| 10 | Cross-model comparison (for example, Claude vs an open-weight model as the compressor) | Low | M | Shows model-agnostic claims with evidence. |

## 5) What makes it stand out to hiring managers

- **Measured claims.** A line such as "X% fewer tokens at Y% fact recall on LongMemEval-style probes, reproducible with one command" is far stronger than "it compresses context." Hiring managers look for evaluation rigor.
- **Clear positioning against built-ins.** A short write-up on when to use server-side compaction, when to use LLMLingua-2, and when to use the fact ledger shows you read the docs and made informed trade-offs.
- **Auditability.** A dropped-facts log with provenance is something production teams ask for and rarely get.
- **Open-standard portability.** A `SKILL.md` package tested with two different agents or model providers shows the work is not locked to one vendor.
- **Honest framing.** Avoid "retains all facts." Compression is lossy by definition. "Retains all pinned facts, measured, with a stated recall floor" is credible.

## 6) Top 5 actionable recommendations

1. **Define "important fact" and build the eval harness first.** Use LongMemEval or LoCoMo items as ground truth. Metric: fact recall at a fixed token budget. Publish the script.
2. **Implement three compressors behind one interface** (LLMLingua-2 for tool outputs, an LLM summary, and a fact ledger). Publish a trade-off table with ratio, recall, latency, and cost.
3. **Package the capability as an Agent Skill** (`SKILL.md`, scripts, and an MCP wrapper). Test it with Claude Code and at least one other agent.
4. **Add a memory-tool backend** so compressed state persists across sessions. Enforce `/memories` path checks and include a test for traversal attempts.
5. **Write a one-page benchmark report and a short demo.** Include limitations (where recall drops, which fact types are lost) and the comparison against Anthropic's built-in compaction.

Scope note: keep the first version to items 1, 2, and 4. Items 3 and 5 make it stronger. Item 8 is optional.

## 7) Sources

Found and consulted via search (snippets; full pages not all opened):

- Anthropic context management: https://www.anthropic.com/news/context-management
- Anthropic memory tool docs: https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool
- Anthropic compaction docs: https://platform.claude.com/docs/en/build-with-claude/compaction
- Anthropic compaction on-demand: https://platform.claude.com/docs/en/build-with-claude/compaction-on-demand
- Anthropic compaction changelog: https://claude.com/changelog/compaction-on-demand
- Anthropic cookbook, context engineering tools: https://platform.claude.com/cookbook/tool-use-context-engineering-context-engineering-tools
- Anthropic, effective context engineering for AI agents: https://www.anthropic.com/research/effective-context-engineering-for-ai-agents
- Claude Code context window docs: https://code.claude.com/docs/en/context-window
- Agent Skills standard site: https://agentskills.io/
- Anthropic, donating Agent Skills to the Agentic AI Foundation: https://www.anthropic.com/news/donating-agent-skills-to-the-agentic-ai-foundation
- LLMLingua repo: https://github.com/microsoft/LLMLingua
- LLMLingua-2 paper (Findings of ACL 2024): https://arxiv.org/abs/2403.12968
- ACON paper: https://arxiv.org/abs/2510.00615
- ACON repo: https://github.com/microsoft/acon
- Letta repo: https://github.com/letta-ai/letta
- Mem0 repo: https://github.com/mem0ai/mem0
- Mem0 paper: https://arxiv.org/abs/2504.19413
- Graphiti repo: https://github.com/getzep/graphiti
- Zep paper: https://arxiv.org/abs/2501.13956
- Hindsight paper: https://arxiv.org/abs/2512.12818
- LongMemEval paper: https://arxiv.org/abs/2410.10813
- LongMemEval repo: https://github.com/xiaowu0162/LongMemEval
- LoCoMo paper: https://arxiv.org/abs/2402.17753
- LoCoMo repo: https://github.com/snap-research/locomo
- Lost in the Middle: https://arxiv.org/abs/2307.03172

**Caveats and gaps:**
- Claude Code compaction thresholds differ across sources (one says about 83% of the window, another says 64-75%). Not used as fact. Verify in the official docs before quoting.
- Compaction beta headers differ between pages. Verify before building.
- The needle-in-a-haystack origin was not confirmed by search. It is not cited here.
- Sub-agent return-size figure and Hindsight's full result tables were not verified.
- Failed or unverified: none of the searches failed outright. Several results were secondary blogs and were not used for claims.
