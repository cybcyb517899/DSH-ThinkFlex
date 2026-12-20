# Phase 3 — Evaluation System

- Date: 2026-12-20
- Source data: `experiments/results/real-model-final/`
- Harness: `experiments/real_model_eval.py`
- Metric pipeline: `experiments/phase3_metrics.py` → `dsh_neuron.evaluation.benchmark` → `dsh_neuron.evaluation.metrics`
- Model route: DSH `deepseek-official / deepseek-flash`
- Profiles: `headless` (baseline) and `neuron-test` (Governor)

## 1. Scope

The task book defines the Phase 3 goal as “完成基准测试、对照实验和运行日志” and lists the
metrics in section 11. This report covers the first complete A–H comparison built on real DSH
sessions and real provider usage. It is a pilot: one run per scenario/profile, with the explicit
protocol asymmetry described below.

The raw per-run transcripts, `results.json`, `phase3_metrics.json`, and `phase3-metrics.md` are
kept under `experiments/results/real-model-final/`.

## 2. Metric definitions and implementation

| Task-book metric | Implementation | Notes |
|---|---|---|
| Answer Quality | `RunMetrics.quality_score` from the scenario rubric | Binary 0/1 in this pilot; manually reviewed for D/G rubric wording |
| Task Completion Rate | `completed` = non-empty final answer | F-governor is budget-stopped without a final answer |
| Token Consumption | provider `totalTokens` summed per run | Includes input, output, and cache-read tokens |
| Model Call Count | successful `assistant/message` events with usage | Transport failures/retries are not successful calls |
| Tool Call Count | `tool/call` events in the session log | Includes both DSH and `neuron_*` tools |
| Average Latency | wall-clock seconds per DSH run | Includes model time, tool execution, and process startup |
| Repetition Rate | duplicate `(tool, arguments)` calls / total tool calls | Deliberately an observable proxy, not semantic reasoning repetition |
| Premature Stop Rate | runs without a final answer / runs | Budget-stopped F-governor counts as premature |
| Verification Success Rate | `verification.status == "verified"` over attempts | An attempted but unverified result counts as unsuccessful |
| Budget Compliance Rate | `RunMetrics.budget_compliant` | Governor hard stops are treated as compliant |

The conversion from real-model records to `RunMetrics` lives in
`dsh_neuron/evaluation/benchmark.py`; aggregation uses the existing `MetricsCollector` from
`dsh_neuron/evaluation/metrics.py`. The pipeline is covered by `tests/test_benchmark_metrics.py`.

## 3. Aggregate results

| Metric | Baseline | Governor |
|---|---:|---:|
| Answer Quality | 1.0000 | 1.0000 |
| Task Completion Rate | 1.0000 | 0.8750 |
| Correct Outcome Rate | 1.0000 | 1.0000 |
| Token Consumption (total) | 1,877,031 | 274,880 |
| Token Consumption (mean) | 234,628.8750 | 34,360.0000 |
| Model Call Count (total) | 28 | 27 |
| Model Call Count (mean) | 3.5000 | 3.3750 |
| Tool Call Count (total) | 97 | 21 |
| Tool Call Count (mean) | 12.1250 | 2.6250 |
| Average Latency (s) | 27.5015 | 14.1872 |
| Repetition Rate | 0.0000 | 0.0000 |
| Premature Stop Rate | 0.0000 | 0.1250 |
| Verification Success Rate | 0.0000 | 0.0000 |
| Budget Compliance Rate | 1.0000 | 1.0000 |

## 4. What the numbers mean

- **Quality is at parity (8/8 on both profiles).** The manual review in
  `docs/evidence/real-model-eval.md` records the rubric wording corrections for D and G.
- **The aggregate token reduction is dominated by scenario F.** F-baseline performed 16 model
  calls, 90 tool calls, and spent 1,781,263 tokens actually auditing the workspace; F-governor
  stopped at the Governor limits (4/4 model calls, 3/3 tool calls) with 52,682 tokens. Excluding F,
  baseline used 95,768 tokens and governor 222,198 tokens: the Governor is **more expensive** on
  the other seven scenarios because of the extra `neuron_start`/evidence/verification calls.
- **F-governor reduces task completion from 8/8 to 7/8.** The budget check works, but the turn
  aborts without a final message and without explicitly listing unfinished parts. The task book
  requires budget exhaustion to tell the user what remains; that graceful wrap-up is still missing.
- **Latency improvement is also dominated by F.** Excluding F, baseline averages about 11.9 s and
  Governor about 14.4 s; F-baseline took 136.7 s while F-governor stopped in 13.0 s.
- **Verification was attempted once (E-governor).** The snapshot correctly says
  `status=unverified` because AcmeDB has no authoritative public source, so the success rate is
  0/1 attempts. That is the correct outcome, not a verification failure.
- **Repetition proxy is 0/97 and 0/21.** No tool name/argument pair repeated within a run. This
  does not measure semantic reasoning repetition; a text/round-based metric is future work.

## 5. Limitations

- One run per cell; no repeated trials, confidence intervals, or median-of-N.
- Governor runs receive a protocol prefix and extra `neuron_*` calls, so this is a system-level
  comparison rather than an equal-prompt A/B test.
- F-baseline is an outlier and was not token-capped; aggregate totals should not be extrapolated.
- Answer quality is a binary deterministic rubric, not a continuous or human grade.
- Repetition is measured at the tool-call level, not over reasoning summaries.
- Latency includes local process startup and tool execution; network and cache state are not
  controlled.

## 6. Next Phase 3 work

1. Run 3–5 trials per scenario and report median/interquartile values.
2. Add a token/tool-call cap for the baseline (or scope scenario F) to avoid the 1.78M-token outlier.
3. Replace the binary quality rubric with a continuous rubric or a separate human/LLM judge.
4. Add a visible-text/`neuron_round` semantic repetition metric.
5. Give the Governor a graceful budget-exhaustion final message listing completed and unfinished work.
6. Verify the approval flow in the Web profile (`neuron_control confirm` → DSH `ask`).

## 7. Reproduction

```powershell
# Rebuild Phase 3 metrics without calling the model again
python experiments/phase3_metrics.py experiments/results/real-model-final

# Tests
cd work\dsh-neuron
python -m unittest discover -s tests
```
