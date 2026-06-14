"""3つのサブプロセス: 競合推論 / 協働推論 / パイプライン。

各サブプロセスはオーケストレータが管理し、CLIアダプタ経由でサブエージェントを投入する。
ワーカー指定は (service, role, count, model) のタプル列で表す。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Sequence

from .candidates import Candidate, IdGen, build_task_message

WorkerSpec = tuple  # (service: str, role: str, count: int, model: str | None)


# --------------------------------------------------------------------- #
# 共通ヘルパ
# --------------------------------------------------------------------- #
def _jobs_from_specs(specs: Sequence[WorkerSpec]) -> list[dict]:
    jobs = []
    for service, role, count, model in specs:
        for _ in range(count):
            jobs.append({"service": service, "role": role, "model": model})
    return jobs


def _parallel(adapter, jobs: list[dict], message: str, *, max_workers: int = 8,
              allow_tools: bool = False) -> list:
    """同一メッセージを複数ジョブへ並列投入し、AgentResult列を返す。"""
    if not jobs:
        return []
    results: list = [None] * len(jobs)
    with ThreadPoolExecutor(max_workers=min(max_workers, len(jobs))) as ex:
        futs = {
            ex.submit(adapter.run, j["service"], j["role"], message,
                      model=j.get("model"), allow_tools=j.get("allow_tools", allow_tools)): i
            for i, j in enumerate(jobs)
        }
        for fut in futs:
            i = futs[fut]
            results[i] = fut.result()
    return results


def _to_candidates(results, idgen: IdGen, *, round: int = 0) -> list[Candidate]:
    """ワーカー結果を候補へ変換（失敗は除外）。"""
    out = []
    for r in results:
        if r and r.ok and r.data is not None:
            out.append(Candidate(
                id=idgen.next(f"c-{r.service}"),
                service=r.service, role=r.role, data=r.data, round=round,
            ))
    return out


def _expansions_to_candidates(results, idgen: IdGen, *, round: int) -> list[Candidate]:
    """展開結果（expansions配列）を平坦化して候補へ変換。"""
    out = []
    for r in results:
        if not (r and r.ok and r.data):
            continue
        for item in r.data.get("expansions", []):
            out.append(Candidate(
                id=idgen.next("x"),
                service=r.service, role="expansion", data=item, round=round,
                parent_ids=list(item.get("parent_ids", [])),
            ))
    return out


# --------------------------------------------------------------------- #
# 1) 競合推論
# --------------------------------------------------------------------- #
def competitive(
    adapter,
    task: str,
    workers: Sequence[WorkerSpec],
    *,
    judge_service: str = "claude",
    integrate_service: str | None = None,
    finalize: str = "integrate",   # "integrate" | "select"
    judge_model: str | None = None,
    final_model: str | None = None,
    idgen: IdGen | None = None,
    max_workers: int = 8,
) -> dict:
    idgen = idgen or IdGen()
    integrate_service = integrate_service or judge_service

    msg = build_task_message(task)
    results = _parallel(adapter, _jobs_from_specs(workers), msg, max_workers=max_workers)
    candidates = _to_candidates(results, idgen, round=0)
    if not candidates:
        raise RuntimeError("competitive: 全ワーカーが失敗しました")

    judge = adapter.run(judge_service, "judge-competitive",
                        build_task_message(task, candidates=candidates), model=judge_model)

    final_role = "selection" if finalize == "select" else "integrate-competitive"
    fmsg = build_task_message(task, candidates=candidates,
                              context={"judge": judge.data})
    final = adapter.run(integrate_service, final_role, fmsg, model=final_model)

    return {
        "subprocess": "competitive",
        "task": task,
        "candidates": [c.view() for c in candidates],
        "judge": judge.data,
        "final": final.data,
        "ok": final.ok,
    }


# --------------------------------------------------------------------- #
# 2) 協働推論
# --------------------------------------------------------------------- #
def collaborative(
    adapter,
    task: str,
    workers: Sequence[WorkerSpec],
    expanders: Sequence[WorkerSpec],
    *,
    judge_service: str = "claude",
    rejector_service: str | None = None,
    integrate_service: str | None = None,
    max_rounds: int = 3,
    keep_n: int | None = None,
    idgen: IdGen | None = None,
    max_workers: int = 8,
) -> dict:
    idgen = idgen or IdGen()
    rejector_service = rejector_service or judge_service
    integrate_service = integrate_service or judge_service

    # round 0: 初期候補
    init = _to_candidates(
        _parallel(adapter, _jobs_from_specs(workers), build_task_message(task), max_workers=max_workers),
        idgen, round=0,
    )
    if not init:
        raise RuntimeError("collaborative: 初期ワーカーが全て失敗しました")

    pool = init           # 現在生きている候補
    history: list[Candidate] = []
    guidance = ""
    rounds_log = []

    for r in range(1, max_rounds + 1):
        # 展開
        emsg = build_task_message(
            task, history=pool,
            context={"round": r, "guidance_for_next_round": guidance, "max_rounds": max_rounds},
        )
        expansions = _expansions_to_candidates(
            _parallel(adapter, _jobs_from_specs(expanders), emsg, max_workers=max_workers),
            idgen, round=r,
        )

        # 協働判定（継続/終了）
        judge = adapter.run(
            judge_service, "judge-collaborative",
            build_task_message(task, candidates=expansions, history=history + pool,
                               context={"round": r, "max_rounds": max_rounds}),
        )
        cont = bool(judge.data and judge.data.get("continue"))
        guidance = (judge.data or {}).get("guidance_for_next_round", "")
        rounds_log.append({"round": r, "judge": judge.data,
                           "expansions": [c.view() for c in expansions]})

        if not cont:
            pool = expansions + pool   # 最新展開を含めて確定
            break

        # 棄却（品質の低い案を除外し残余を履歴へ）
        candidate_pool = pool + expansions
        rej = adapter.run(
            rejector_service, "rejection",
            build_task_message(task, candidates=candidate_pool,
                               context={"round": r, "keep_n": keep_n, "judge": judge.data}),
        )
        kept_ids = set((rej.data or {}).get("kept", []))
        survivors = [c for c in candidate_pool if c.id in kept_ids]
        rejected = [c for c in candidate_pool if c.id not in kept_ids]
        history += rejected            # 棄却された案は履歴として保持
        pool = survivors or expansions  # 空棄却を防ぐ

    # 統合
    final = adapter.run(
        integrate_service, "integrate-collaborative",
        build_task_message(task, candidates=pool, history=history,
                           context={"rounds": len(rounds_log)}),
    )

    return {
        "subprocess": "collaborative",
        "task": task,
        "initial": [c.view() for c in init],
        "rounds": rounds_log,
        "final_pool": [c.view() for c in pool],
        "final": final.data,
        "ok": final.ok,
    }


# --------------------------------------------------------------------- #
# 3) パイプライン
# --------------------------------------------------------------------- #
@dataclass
class Stage:
    role: str
    service: str
    model: str | None = None
    fanout: int = 1
    allow_tools: bool = False
    gate_criteria: str | None = None   # judge-pipeline のときの合格基準
    max_attempts: int = 2              # gate retry 上限


class Pipeline:
    """エージェント種別とシステムプロンプトのシーケンスを登録して実行する。

    - 通常ステージ: 直前ステージ出力を <CANDIDATES> として受け、fanout 個を並列生成。
    - judge-pipeline ステージ: 品質ゲート。pass=通過 / retry=直前ステージ再実行 / fail=中断。
    - integrate-pipeline ステージ: 通常ステージとして合流（fanout=1 推奨）。
    """

    def __init__(self, name: str) -> None:
        self.name = name
        self.stages: list[Stage] = []

    def add(self, role: str, *, service: str, model: str | None = None,
            fanout: int = 1, allow_tools: bool = False,
            gate_criteria: str | None = None, max_attempts: int = 2) -> "Pipeline":
        self.stages.append(Stage(role, service, model, fanout, allow_tools,
                                 gate_criteria, max_attempts))
        return self

    def run(self, adapter, task: str, *, idgen: IdGen | None = None,
            max_workers: int = 8) -> dict:
        idgen = idgen or IdGen()
        current: list[Candidate] = []
        prev_producer: Stage | None = None
        log = []

        def produce(stage: Stage, inputs: list[Candidate], feedback: str = "") -> list[Candidate]:
            ctx: dict[str, Any] = {"stage": stage.role}
            if feedback:
                ctx["feedback"] = feedback
            msg = build_task_message(
                task, candidates=inputs or None, context=ctx,
            )
            jobs = [{"service": stage.service, "role": stage.role,
                     "model": stage.model, "allow_tools": stage.allow_tools}
                    for _ in range(stage.fanout)]
            results = _parallel(adapter, jobs, msg, max_workers=max_workers)
            return _to_candidates(results, idgen, round=len(log))

        for idx, stage in enumerate(self.stages):
            if stage.role == "judge-pipeline":
                attempts = 0
                while True:
                    attempts += 1
                    gate = adapter.run(
                        stage.service, "judge-pipeline",
                        build_task_message(task, candidates=current,
                                           context={"stage": f"#{idx}", "attempt": attempts,
                                                    "max_attempts": stage.max_attempts,
                                                    "gate_criteria": stage.gate_criteria}),
                        model=stage.model,
                    )
                    decision = (gate.data or {}).get("decision", "fail")
                    log.append({"stage": idx, "role": stage.role, "decision": decision,
                                "data": gate.data})
                    if decision == "pass":
                        passed = set((gate.data or {}).get("passed_ids", []))
                        if passed:
                            current = [c for c in current if c.id in passed] or current
                        break
                    if decision == "fail" or attempts > stage.max_attempts or prev_producer is None:
                        return {"subprocess": "pipeline", "name": self.name, "task": task,
                                "log": log, "ok": False,
                                "error": f"gate '{stage.role}' decision={decision}"}
                    # retry: 直前プロデューサを feedback 付きで再実行
                    current = produce(prev_producer, _prev_inputs(log, current),
                                      feedback=(gate.data or {}).get("feedback", ""))
            else:
                inputs = current
                current = produce(stage, inputs)
                if not current:
                    return {"subprocess": "pipeline", "name": self.name, "task": task,
                            "log": log, "ok": False,
                            "error": f"stage #{idx} '{stage.role}' produced no valid output"}
                prev_producer = stage
                log.append({"stage": idx, "role": stage.role,
                            "produced": [c.view() for c in current]})

        return {"subprocess": "pipeline", "name": self.name, "task": task,
                "log": log, "final": [c.view() for c in current], "ok": True}


def _prev_inputs(log, current):
    """gate retry 時、直前プロデューサへ渡す入力（直近の produced の前段）を推定。"""
    produced_stages = [e for e in log if "produced" in e]
    if len(produced_stages) >= 2:
        return [Candidate(**_strip(v)) for v in produced_stages[-2]["produced"]]
    return []


def _strip(view: dict) -> dict:
    return {"id": view["id"], "service": view["service"], "role": view["role"],
            "data": view["data"], "round": view.get("round", 0),
            "parent_ids": view.get("parent_ids", [])}
