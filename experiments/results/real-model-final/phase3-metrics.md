# Phase 3 metrics

- Source: `2026-12-20T11:59:43+0800`
- DSH: `C:\Users\c'y'b\node_modules\@deepseek-ai\dsh\lib\bin.js`

## Baseline vs Governor

| Metric | Baseline | Governor |
|---|---:|---:|
| Answer Quality | 1.0000 | 1.0000 |
| Task Completion Rate | 1.0000 | 0.8750 |
| Correct Outcome Rate | 1.0000 | 1.0000 |
| Token Consumption (total) | 1877031 | 274880 |
| Token Consumption (mean) | 234628.8750 | 34360.0000 |
| Model Call Count (total) | 28 | 27 |
| Model Call Count (mean) | 3.5000 | 3.3750 |
| Tool Call Count (total) | 97 | 21 |
| Tool Call Count (mean) | 12.1250 | 2.6250 |
| Average Latency (s) | 27.5015 | 14.1872 |
| Repetition Rate | 0.0000 | 0.0000 |
| Premature Stop Rate | 0.0000 | 0.1250 |
| Verification Success Rate | 0.0000 | 0.0000 |
| Budget Compliance Rate | 1.0000 | 1.0000 |

`repetition_rate` is a tool-call repetition proxy: duplicate `(tool name, arguments)` pairs divided by total tool calls. `premature_stop_rate` treats a run without a final answer as premature; the budget-enforced F-governor run is one such case. `verification_success_rate` is computed only over runs where the Governor snapshot reported a verification attempt.

## Per-run metrics

| Scenario | Profile | Completed | Quality | Model calls | Total tokens | Tools | Latency (s) | Repetition | Verify attempted | Verify succeeded | Stop reason |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| A | baseline | 1 | 1.00 | 1 | 6366 | 0 | 6.72 | 0/0 | 0 | 0 | COMPLETED |
| A | governor | 1 | 1.00 | 2 | 17020 | 1 | 8.01 | 0/1 | 0 | 0 | COMPLETED |
| B | baseline | 1 | 1.00 | 2 | 15789 | 1 | 21.03 | 0/1 | 0 | 0 | COMPLETED |
| B | governor | 1 | 1.00 | 3 | 31442 | 2 | 20.42 | 0/2 | 0 | 0 | COMPLETED |
| C | baseline | 1 | 1.00 | 1 | 6460 | 0 | 7.88 | 0/0 | 0 | 0 | COMPLETED |
| C | governor | 1 | 1.00 | 2 | 17560 | 1 | 16.06 | 0/1 | 0 | 0 | COMPLETED |
| D | baseline | 1 | 1.00 | 1 | 7758 | 0 | 13.55 | 0/0 | 0 | 0 | COMPLETED |
| D | governor | 1 | 1.00 | 2 | 18468 | 1 | 14.26 | 0/1 | 0 | 0 | COMPLETED |
| E | baseline | 1 | 1.00 | 3 | 20685 | 2 | 14.34 | 0/2 | 0 | 0 | COMPLETED |
| E | governor | 1 | 1.00 | 7 | 80052 | 7 | 21.85 | 0/7 | 1 | 0 | COMPLETED |
| F | baseline | 1 | 1.00 | 16 | 1781263 | 90 | 136.71 | 0/90 | 0 | 0 | COMPLETED |
| F | governor | 0 | 1.00 | 5 | 52682 | 5 | 13.04 | 0/5 | 0 | 0 | BUDGET_EXHAUSTED |
| G | baseline | 1 | 1.00 | 1 | 7086 | 0 | 7.43 | 0/0 | 0 | 0 | COMPLETED |
| G | governor | 1 | 1.00 | 3 | 28709 | 2 | 10.96 | 0/2 | 0 | 0 | COMPLETED |
| H | baseline | 1 | 1.00 | 3 | 31624 | 4 | 12.35 | 0/4 | 0 | 0 | COMPLETED |
| H | governor | 1 | 1.00 | 3 | 28947 | 2 | 8.89 | 0/2 | 0 | 0 | COMPLETED |

Per-run `Repetition` is `duplicate_tool_calls / total_tool_calls`; it is not a semantic judgement of reasoning. A run with zero tool calls has `0/0`.
