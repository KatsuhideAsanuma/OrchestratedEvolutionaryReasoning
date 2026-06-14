#!/usr/bin/env python3
"""オーケストレータCLI: 3サブプロセスをターミナルから実行する。

例:
  # 競合推論: claude×2 + codex×1 が推論 -> claude が判定 -> claude が統合
  python run.py competitive --task "..." \
      --workers claude:reasoning:2 codex:reasoning:1 \
      --judge claude --integrate claude

  # 協働推論
  python run.py collaborative --task-file t.txt \
      --workers claude:reasoning:2 --expanders codex:expansion:2 \
      --judge claude --rejector claude --integrate claude --max-rounds 3

  # パイプライン（JSON定義）
  python run.py pipeline --spec pipeline.json --task "..."

  # オフライン検証（API不要）
  python run.py competitive --task "..." --workers claude:reasoning:2 --mock
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from orchestrator import CLIAdapter, MockAdapter, IdGen
from orchestrator.subprocesses import competitive, collaborative, Pipeline


def parse_worker(spec: str):
    """"service:role[:count[:model]]" -> (service, role, count, model)"""
    parts = spec.split(":")
    if len(parts) < 2:
        raise argparse.ArgumentTypeError(f"invalid worker spec: {spec!r} (service:role[:count[:model]])")
    service, role = parts[0], parts[1]
    count = int(parts[2]) if len(parts) > 2 and parts[2] else 1
    model = parts[3] if len(parts) > 3 and parts[3] else None
    return (service, role, count, model)


def get_task(args) -> str:
    if args.task:
        return args.task
    if args.task_file:
        return Path(args.task_file).read_text(encoding="utf-8")
    return sys.stdin.read()


def make_adapter(args):
    if args.mock:
        return MockAdapter()
    log_dir = Path(args.log_dir) if args.log_dir else None
    return CLIAdapter(timeout=args.timeout, max_retries=args.max_retries, log_dir=log_dir)


def cmd_competitive(args):
    adapter = make_adapter(args)
    return competitive(
        adapter, get_task(args),
        workers=[parse_worker(w) for w in args.workers],
        judge_service=args.judge,
        integrate_service=args.integrate,
        finalize="select" if args.select else "integrate",
        max_workers=args.max_workers,
    )


def cmd_collaborative(args):
    adapter = make_adapter(args)
    return collaborative(
        adapter, get_task(args),
        workers=[parse_worker(w) for w in args.workers],
        expanders=[parse_worker(w) for w in args.expanders],
        judge_service=args.judge,
        rejector_service=args.rejector,
        integrate_service=args.integrate,
        max_rounds=args.max_rounds,
        keep_n=args.keep_n,
        max_workers=args.max_workers,
    )


def cmd_pipeline(args):
    adapter = make_adapter(args)
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    pipe = Pipeline(spec.get("name", "pipeline"))
    for st in spec["stages"]:
        pipe.add(
            st["role"], service=st["service"], model=st.get("model"),
            fanout=st.get("fanout", 1), allow_tools=st.get("allow_tools", False),
            gate_criteria=st.get("gate_criteria"), max_attempts=st.get("max_attempts", 2),
        )
    return pipe.run(adapter, get_task(args), max_workers=args.max_workers)


def add_common(p):
    p.add_argument("--task", help="タスク本文")
    p.add_argument("--task-file", help="タスク本文のファイル")
    p.add_argument("--mock", action="store_true", help="オフライン検証（API不要）")
    p.add_argument("--timeout", type=int, default=600)
    p.add_argument("--max-retries", type=int, default=2)
    p.add_argument("--max-workers", type=int, default=8)
    p.add_argument("--log-dir", help="各エージェントの生出力を保存するディレクトリ")
    p.add_argument("--out", help="結果JSONの保存先（既定: stdout）")


def main(argv=None):
    ap = argparse.ArgumentParser(description="OrchestratedEvolutionaryReasoning runner")
    sub = ap.add_subparsers(dest="cmd", required=True)

    pc = sub.add_parser("competitive", help="競合推論")
    add_common(pc)
    pc.add_argument("--workers", nargs="+", required=True, help="service:role[:count[:model]] ...")
    pc.add_argument("--judge", default="claude")
    pc.add_argument("--integrate", default=None, help="統合サービス（既定: judgeと同じ）")
    pc.add_argument("--select", action="store_true", help="統合の代わりに単一選定")
    pc.set_defaults(func=cmd_competitive)

    po = sub.add_parser("collaborative", help="協働推論")
    add_common(po)
    po.add_argument("--workers", nargs="+", required=True)
    po.add_argument("--expanders", nargs="+", required=True)
    po.add_argument("--judge", default="claude")
    po.add_argument("--rejector", default=None)
    po.add_argument("--integrate", default=None)
    po.add_argument("--max-rounds", type=int, default=3)
    po.add_argument("--keep-n", type=int, default=None)
    po.set_defaults(func=cmd_collaborative)

    pp = sub.add_parser("pipeline", help="パイプライン")
    add_common(pp)
    pp.add_argument("--spec", required=True, help="パイプライン定義JSON")
    pp.set_defaults(func=cmd_pipeline)

    args = ap.parse_args(argv)
    result = args.func(args)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
