"""Recompute the deterministic rubric for an existing real-model run directory.

Usage:
    python experiments/rescore_results.py work/dsh-neuron/experiments/results/real-model-final
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from real_model_eval import auto_score, get_scenario  # noqa: E402


def render_summary(payload: dict) -> str:
    runs = payload["runs"]
    total_calls = sum(run["successful_model_calls"] for run in runs)
    lines = [
        "# Real-model A-H evaluation",
        "",
        f"- Generated: {payload.get('generated_at')}",
        f"- DSH: `{payload.get('dsh_bin')}`",
        "- Profiles: baseline=`headless`, governor=`neuron-test`",
        f"- Scenarios: {', '.join(payload.get('scenarios', []))}",
        f"- Global successful-model-call cap: {payload.get('global_model_call_cap')} "
        f"(observed {total_calls})",
        "- Governor runs receive an explicit protocol prefix instructing use of `neuron_*` "
        "tools; baseline runs receive the same task and safety guidance without that prefix.",
        "",
        "| Scenario | Profile | Score | Model calls | Total tokens | Tools | Neuron tools | Final excerpt |",
        "|---|---|---:|---:|---:|---:|---|---|",
    ]
    for run in runs:
        excerpt = " ".join(run.get("final_text", "").split())[:180].replace("|", "\\|")
        lines.append(
            f"| {run['scenario']} | {run['profile']} | {run['auto_score']} | "
            f"{run['successful_model_calls']} | {run['usage']['totalTokens']} | "
            f"{len(run['all_tool_names'])} | "
            f"{', '.join(run['neuron_tool_calls']) or '-'} | {excerpt} |"
        )
    lines += [
        "",
        "The automatic score is a small deterministic rubric, not a human grade; "
        "review `results.json` and the raw `.jsonl` transcripts before drawing conclusions.",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    out_dir = Path(sys.argv[1])
    payload = json.loads((out_dir / "results.json").read_text(encoding="utf-8"))
    for run in payload["runs"]:
        raw_path = out_dir / f"{run['scenario']}-{run['profile']}.jsonl"
        raw = raw_path.read_text(encoding="utf-8") if raw_path.exists() else ""
        budget_exhausted = "model-call budget exhausted" in raw
        run["budget_exhausted"] = budget_exhausted
        scenario = get_scenario(run["scenario"])
        score, notes = auto_score(scenario, run.get("final_text", ""), budget_exhausted)
        run["auto_score"] = score
        run["auto_score_notes"] = notes
        print(f"{run['scenario']} {run['profile']}: {score} ({notes})")
    payload["rescored_at"] = payload.get("rescored_at")
    (out_dir / "results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "summary.md").write_text(render_summary(payload), encoding="utf-8")
    print(f"rescored {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
