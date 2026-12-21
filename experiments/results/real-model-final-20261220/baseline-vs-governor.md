# Real-model Baseline vs Governor

Model: `deepseek-chat`; tasks: 20; repeats: 3.

Both conditions use the same model, task, tool schema and maximum turns. The Governor condition additionally requires verified lookup evidence and enforces the budget.

| Condition | Complexity | Runs | Correct | Completed | False stop | Tokens (median) | Latency s (median) | Tool calls (median) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | simple | 30 | 1.000 | 1.000 | 0.000 | 758 | 0.902 | 1.00 |
| baseline | complex | 30 | 1.000 | 1.000 | 0.000 | 897 | 1.515 | 2.00 |
| baseline | all | 60 | 1.000 | 1.000 | 0.000 | 830 | 1.001 | 1.50 |
| governor | simple | 30 | 1.000 | 1.000 | 0.000 | 846 | 0.907 | 1.00 |
| governor | complex | 30 | 1.000 | 1.000 | 0.000 | 985 | 1.516 | 2.00 |
| governor | all | 60 | 1.000 | 1.000 | 0.000 | 918 | 1.213 | 1.50 |

Variance is population variance across repeated runs. Per-task medians and variances are in the JSON.

## Caveats

- This benchmark exercises the Python Governor policy loop with real DeepSeek API calls. It is not a full DSH Web-hosted run.
- `false_stop` is 1 only when a run ended without a correct final answer (for example, budget exhaustion) and 0 otherwise.
- The Baseline system prompt does not require lookup evidence; the Governor system prompt and harness do.
