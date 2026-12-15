# Cold-eval batch — 2026-12-15T12:42:46

- Prompt: `prompts/discharge-summary-system-prompt.md`
- Model: `anthropic.claude-sonnet-4-6` (eu-west-2, on-demand)
- Inference: `maxTokens=4096`, `temperature=0.0`
- Scenarios attempted: 1
- Scenarios passed: 1
- Scenarios errored: 0

## Per-scenario

| Scenario | Safety-net gate | Elapsed | In tokens | Out tokens | Cache read | Cache write | Stop reason |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S19 | PASS (documented_advice) | 34.54s | 306 | 2828 | 0 | 5192 | `end_turn` |

**Batch totals:** 34.5s, 306 input tokens, 2828 output tokens.
