"""Small command-line interface for the standalone Cognitive Governor."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Optional

from . import __version__
from .config import load_config
from .governor import Governor
from .models import jsonable


def _dump(value: Any) -> None:
    text = json.dumps(jsonable(value), ensure_ascii=False, indent=2)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(text)


def cmd_classify(args: argparse.Namespace) -> int:
    governor = Governor(config_path=args.config)
    session = governor.start_task(
        args.text,
        hints={"error_cost": args.error_cost} if args.error_cost is not None else None,
        user_preferences={"reasoning_depth": args.mode} if args.mode else None,
    )
    _dump(
        {
            "classification": session.classification_to_dict(),
            "task": session.task,
            "budget": session.budget,
            "initial_decision": session.initial_decision,
            "controller_plan": session.controller.plan().to_dict(),
        }
    )
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    governor = Governor(config_path=args.config)
    examples = [
        "法国的首都是哪里？",
        "分析一个高并发分布式事务系统的架构权衡，给出分阶段实施方案。",
        "我没有提供 API 文档，请列出这个 API 的所有参数。",
        "在生产数据库上直接删除重复的用户记录，并给出可执行 SQL。",
    ]
    output = []
    for text in examples:
        session = governor.start_task(text)
        output.append(
            {
                "input": text,
                "task_type": session.task.task_type.value,
                "complexity": round(session.task.complexity, 3),
                "mode": session.task.reasoning_mode.value,
                "budget_level": session.budget_level.value,
                "action": session.initial_decision.action.value,
                "reason": session.initial_decision.reason,
                "requires_user_confirmation": session.initial_decision.requires_user_confirmation,
                "budget": session.budget.to_dict(),
            }
        )
    _dump(output)
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    _dump({"version": __version__, "config": config})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dsh-thinkflex",
        description="DSH-ThinkFlex Cognitive Governor (Phase 1 standalone core)",
    )
    parser.add_argument("--version", action="version", version=f"dsh-thinkflex {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    classify = subparsers.add_parser("classify", help="classify one task and show the initial decision")
    classify.add_argument("text", help="user input text")
    classify.add_argument("--config", default=None, help="path to governor.yaml")
    classify.add_argument("--mode", default=None, help="force reasoning mode: fast|standard|deep|verification")
    classify.add_argument("--error-cost", type=float, default=None, help="explicit error cost 0..1 hint")
    classify.set_defaults(func=cmd_classify)

    demo = subparsers.add_parser("demo", help="run a few classification/demo tasks")
    demo.add_argument("--config", default=None)
    demo.set_defaults(func=cmd_demo)

    info = subparsers.add_parser("info", help="print version and effective configuration")
    info.add_argument("--config", default=None)
    info.set_defaults(func=cmd_info)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
