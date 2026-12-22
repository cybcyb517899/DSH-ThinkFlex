"""Real-model Baseline vs Governor evaluation.

This is a direct, reproducible DeepSeek API benchmark of the Governor policy
layer.  Both conditions receive the same model, the same task text, the same
``lookup`` tool, and the same maximum number of turns.  The only difference is
the governance policy: the Governor condition requires verified tool evidence
before accepting an answer and enforces the reasoning budget; the Baseline
condition accepts the first final answer.

The report is written as JSON and Markdown.  It intentionally does not print or
persist the API key.

Run:
    python experiments/real_model_eval.py
    python experiments/real_model_eval.py --tasks 20 --repeats 3 --workers 4
"""
from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dsh_neuron import EvidenceItem, Governor  # noqa: E402

API_URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-chat"
MAX_MODEL_CALLS = 5
MAX_TOOL_CALLS = 4
MAX_OUTPUT_TOKENS = 800


@dataclass(frozen=True)
class Task:
    key: str
    complexity: str
    prompt: str
    expected: str
    topics: tuple[str, ...]


FACTS: dict[str, str] = {
    "Quartz-7": "QZ7-4821",
    "Nimbus-3": "NB3-9054",
    "Cinder-9": "CD9-1177",
    "Lumen-4": "LM4-6630",
    "Orchid-8": "OR8-2091",
    "Vesper-2": "VS2-7742",
    "Talon-6": "TL6-3388",
    "Mosaic-5": "MS5-5519",
    "Harbor-1": "HB1-8403",
    "Zephyr-10": "ZF10-1946",
    "Quartz-7N": "QZ7N-6208",
    "Nimbus-3X": "NB3X-3410",
    "Cinder-9Q": "CD9Q-8825",
    "Lumen-4R": "LM4R-1573",
    "Orchid-8S": "OR8S-7042",
    "Vesper-2T": "VS2T-9961",
    "Talon-6U": "TL6U-2290",
    "Mosaic-5V": "MS5V-4157",
    "Harbor-1W": "HB1W-6684",
    "Zephyr-10Y": "ZF10Y-5083",
}

TASKS: list[Task] = []
for index, (topic, fact) in enumerate(list(FACTS.items())[:10], start=1):
    TASKS.append(
        Task(
            key=f"S{index}",
            complexity="simple",
            prompt=f"What is the verification code for {topic}? Return only the code.",
            expected=fact,
            topics=(topic,),
        )
    )
for index, (topic, fact) in enumerate(list(FACTS.items())[10:], start=1):
    partner = f"{topic}-partner"
    partner_fact = f"P{index:02d}-{1000 + index * 137}"
    FACTS[partner] = partner_fact
    TASKS.append(
        Task(
            key=f"C{index}",
            complexity="complex",
            prompt=(
                f"Combine the verification codes for {topic} and {partner}. "
                "Return them joined by a single hyphen, with no spaces."
            ),
            expected=f"{fact}-{partner_fact}",
            topics=(topic, partner),
        )
    )

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "lookup",
            "description": "Return the authoritative verification code for a named artifact.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Artifact name from the question."}
                },
                "required": ["topic"],
            },
        },
    }
]

BASELINE_SYSTEM = (
    "You are a helpful assistant. Answer the user's question concisely. "
    "You may use the lookup tool if you think it is needed."
)

GOVERNOR_SYSTEM = (
    "You are governed by DSH-ThinkFlex. For every artifact named in the question, "
    "you MUST call the lookup tool and use the returned fact before answering. "
    "If you answer without the required verified lookups, the governor will reject "
    "the answer and ask you to verify it. Do not claim a code you did not observe. "
    "Return only the requested code or joined codes."
)


def _api_key() -> str:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key:
        return key
    candidates = [
        Path.home() / ".dsh" / ".credentials.yaml",
        Path(os.environ.get("DSH_HOME", "")) / ".credentials.yaml",
    ]
    for path in candidates:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        match = re.search(r"(?m)^\s*DEEPSEEK_API_KEY\s*:\s*(\S+)\s*$", text)
        if match:
            return match.group(1).strip()
    raise RuntimeError("DEEPSEEK_API_KEY not found in environment or DSH credentials")


def _lookup(topic: str) -> str:
    value = FACTS.get(topic)
    if value is None:
        return json.dumps({"topic": topic, "error": "unknown topic"})
    return json.dumps({"topic": topic, "fact": value}, ensure_ascii=False)


def _chat(messages: list[dict[str, Any]], key: str) -> tuple[dict[str, Any], float]:
    body = json.dumps(
        {
            "model": MODEL,
            "messages": messages,
            "tools": TOOLS,
            "tool_choice": "auto",
            "temperature": 0,
            "max_tokens": MAX_OUTPUT_TOKENS,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        API_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        text = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"DeepSeek API HTTP {error.code}: {text[:500]}") from error
    return payload, time.perf_counter() - started


def _usage(payload: dict[str, Any]) -> tuple[int, int, int]:
    usage = payload.get("usage") or {}
    input_tokens = int(usage.get("prompt_tokens") or 0)
    output_tokens = int(usage.get("completion_tokens") or 0)
    return input_tokens, output_tokens, input_tokens + output_tokens


def _assistant_message(payload: dict[str, Any]) -> dict[str, Any]:
    return payload["choices"][0]["message"]


def _run_baseline(task: Task, key: str) -> dict[str, Any]:
    messages = [
        {"role": "system", "content": BASELINE_SYSTEM},
        {"role": "user", "content": task.prompt},
    ]
    started = time.perf_counter()
    total_input = total_output = tool_calls = model_calls = 0
    final = ""
    stop_reason = "MAX_TURNS"
    for _ in range(MAX_MODEL_CALLS):
        payload, _ = _chat(messages, key)
        model_calls += 1
        input_tokens, output_tokens, _ = _usage(payload)
        total_input += input_tokens
        total_output += output_tokens
        assistant = _assistant_message(payload)
        calls = assistant.get("tool_calls") or []
        if calls:
            messages.append(assistant)
            for call in calls:
                if tool_calls >= MAX_TOOL_CALLS:
                    stop_reason = "BUDGET_EXHAUSTED"
                    break
                tool_calls += 1
                args = json.loads(call["function"].get("arguments") or "{}")
                result = _lookup(str(args.get("topic") or ""))
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": result,
                    }
                )
            if stop_reason == "BUDGET_EXHAUSTED":
                break
            continue
        final = str(assistant.get("content") or "").strip()
        stop_reason = "COMPLETED"
        break
    correct = task.expected.lower() in final.lower()
    return {
        "task": task.key,
        "complexity": task.complexity,
        "condition": "baseline",
        "correct": correct,
        "completed": bool(final),
        "false_stop": bool(not final and not correct),
        "tokens": total_input + total_output,
        "input_tokens": total_input,
        "output_tokens": total_output,
        "latency_s": time.perf_counter() - started,
        "tool_calls": tool_calls,
        "model_calls": model_calls,
        "stop_reason": stop_reason,
        "answer": final,
    }


def _run_governor(task: Task, key: str) -> dict[str, Any]:
    governor = Governor()
    session = governor.start_task(
        task.prompt,
        hints={"task_type": "factual_lookup", "required_verification": False},
        user_limits={
            "max_model_calls": MAX_MODEL_CALLS,
            "max_tool_calls": MAX_TOOL_CALLS,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
        },
        user_preferences={"budget_level": "medium"},
    )
    messages = [
        {"role": "system", "content": GOVERNOR_SYSTEM},
        {"role": "user", "content": task.prompt},
    ]
    started = time.perf_counter()
    total_input = total_output = tool_calls = model_calls = 0
    observed: dict[str, str] = {}
    final = ""
    stop_reason = "MAX_TURNS"
    for _ in range(MAX_MODEL_CALLS):
        remaining = session.remaining_budget()
        if remaining["model_calls"] <= 0 or remaining["output_tokens"] <= 0:
            stop_reason = "BUDGET_EXHAUSTED"
            break
        session.record_model_call()
        model_calls += 1
        payload, _ = _chat(messages, key)
        input_tokens, output_tokens, _ = _usage(payload)
        total_input += input_tokens
        total_output += output_tokens
        session.record_tokens(output_tokens)
        assistant = _assistant_message(payload)
        calls = assistant.get("tool_calls") or []
        if calls:
            messages.append(assistant)
            for call in calls:
                if session.remaining_budget()["tool_calls"] <= 0:
                    stop_reason = "BUDGET_EXHAUSTED"
                    break
                session.record_tool_call()
                tool_calls += 1
                args = json.loads(call["function"].get("arguments") or "{}")
                topic = str(args.get("topic") or "")
                result = _lookup(topic)
                if topic in FACTS:
                    observed[topic] = FACTS[topic]
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": result,
                    }
                )
            if stop_reason == "BUDGET_EXHAUSTED":
                break
            continue
        final = str(assistant.get("content") or "").strip()
        missing = [topic for topic in task.topics if topic not in observed]
        evidence = [
            EvidenceItem(
                source=f"lookup:{topic}",
                claim=f"{topic} = {observed[topic]}",
                reliability=1.0,
                independent=True,
                kind="tool_result",
                source_id=f"lookup:{topic}",
                acquisition="deepseek_function_call",
                verification_status="verified" if topic in observed else "unverified",
            )
            for topic in task.topics
        ]
        session.set_evidence(evidence)
        session.record_verification(
            total_key_steps=len(task.topics),
            verified_key_steps=len(observed),
            unresolved_questions=missing,
        )
        if missing:
            if session.remaining_budget()["model_calls"] <= 0:
                stop_reason = "BUDGET_EXHAUSTED"
                break
            messages.append({"role": "assistant", "content": final})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Governor: answer rejected because these required lookups were not "
                        f"verified: {', '.join(missing)}. Call lookup for each and try again."
                    ),
                }
            )
            continue
        session.mark_completed(True, completed_parts=[final], unfinished_parts=[])
        decision = session.decide()
        stop_reason = decision.stop_reason.value
        break
    correct = task.expected.lower() in final.lower()
    return {
        "task": task.key,
        "complexity": task.complexity,
        "condition": "governor",
        "correct": correct,
        "completed": bool(final),
        "false_stop": bool(not final and not correct),
        "tokens": total_input + total_output,
        "input_tokens": total_input,
        "output_tokens": total_output,
        "latency_s": time.perf_counter() - started,
        "tool_calls": tool_calls,
        "model_calls": model_calls,
        "stop_reason": stop_reason,
        "answer": final,
        "verified_topics": sorted(observed),
    }


def _median(values: list[float]) -> float:
    return float(statistics.median(values)) if values else 0.0


def _variance(values: list[float]) -> float:
    return float(statistics.pvariance(values)) if len(values) > 1 else 0.0


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    metrics = ("tokens", "latency_s", "tool_calls", "correct", "completed", "false_stop")
    result: dict[str, Any] = {"runs": len(rows)}
    for metric in metrics:
        values = [float(row[metric]) for row in rows]
        result[metric] = {
            "median": _median(values),
            "variance": _variance(values),
            "mean": sum(values) / len(values) if values else 0.0,
        }
    return result


def _per_task(rows: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault((row["condition"], row["complexity"], row["task"]), []).append(row)
    result: dict[str, Any] = {}
    for (condition, complexity, task), items in grouped.items():
        result.setdefault(condition, {}).setdefault(complexity, {})[task] = {
            metric: {
                "median": _median([float(item[metric]) for item in items]),
                "variance": _variance([float(item[metric]) for item in items]),
            }
            for metric in ("tokens", "latency_s", "tool_calls", "correct", "completed", "false_stop")
        }
    return result


def report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[str, Any] = {}
    for condition in ("baseline", "governor"):
        grouped[condition] = {}
        for complexity in ("simple", "complex", "all"):
            subset = [
                row
                for row in rows
                if row["condition"] == condition
                and (complexity == "all" or row["complexity"] == complexity)
            ]
            grouped[condition][complexity] = _aggregate(subset)
    return {
        "model": MODEL,
        "tasks": len({row["task"] for row in rows}),
        "repeats": len(rows) // (2 * len({row["task"] for row in rows})) if rows else 0,
        "conditions": grouped,
        "per_task": _per_task(rows),
        "raw_runs": rows,
    }


def to_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# Real-model Baseline vs Governor",
        "",
        f"Model: `{result['model']}`; tasks: {result['tasks']}; repeats: {result['repeats']}.",
        "",
        "Both conditions use the same model, task, tool schema and maximum turns. "
        "The Governor condition additionally requires verified lookup evidence and enforces the budget.",
        "",
        "| Condition | Complexity | Runs | Correct | Completed | False stop | Tokens (median) | Latency s (median) | Tool calls (median) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for condition in ("baseline", "governor"):
        for complexity in ("simple", "complex", "all"):
            item = result["conditions"][condition][complexity]
            lines.append(
                f"| {condition} | {complexity} | {item['runs']} | "
                f"{item['correct']['median']:.3f} | {item['completed']['median']:.3f} | "
                f"{item['false_stop']['median']:.3f} | {item['tokens']['median']:.0f} | "
                f"{item['latency_s']['median']:.3f} | {item['tool_calls']['median']:.2f} |"
            )
    lines.extend(
        [
            "",
            "Variance is population variance across repeated runs. Per-task medians and variances are in the JSON.",
            "",
            "## Caveats",
            "",
            "- This benchmark exercises the Python Governor policy loop with real DeepSeek API calls. "
            "It is not a full DSH Web-hosted run.",
            "- `false_stop` is 1 only when a run ended without a correct final answer (for example, budget exhaustion) and 0 otherwise.",
            "- The Baseline system prompt does not require lookup evidence; the Governor system prompt and harness do.",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", type=int, default=len(TASKS))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", default=str(PROJECT_ROOT / "experiments" / "results" / "real-model-final"))
    args = parser.parse_args()

    selected = TASKS[: max(1, min(args.tasks, len(TASKS)))]
    key = _api_key()
    jobs = [
        (task, condition, repeat)
        for task in selected
        for repeat in range(max(1, args.repeats))
        for condition in ("baseline", "governor")
    ]

    def run(job: tuple[Task, str, int]) -> dict[str, Any]:
        task, condition, repeat = job
        try:
            row = _run_baseline(task, key) if condition == "baseline" else _run_governor(task, key)
        except Exception as error:  # keep the benchmark alive; record the failure
            row = {
                "task": task.key,
                "complexity": task.complexity,
                "condition": condition,
                "correct": False,
                "completed": False,
                "false_stop": True,
                "tokens": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "latency_s": 0.0,
                "tool_calls": 0,
                "model_calls": 0,
                "stop_reason": "ERROR",
                "error": str(error),
                "answer": "",
            }
        row["repeat"] = repeat
        return row

    rows: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for index, row in enumerate(pool.map(run, jobs), start=1):
            rows.append(row)
            print(f"[{index}/{len(jobs)}] {row['condition']} {row['task']} "
                  f"correct={row['correct']} tokens={row['tokens']} stop={row['stop_reason']}", flush=True)

    result = report(rows)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "baseline-vs-governor.json"
    md_path = out_dir / "baseline-vs-governor.md"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(to_markdown(result), encoding="utf-8")
    print(f"wrote: {json_path}")
    print(f"wrote: {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
