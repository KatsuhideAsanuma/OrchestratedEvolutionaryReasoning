"""候補(Candidate)モデルと、エージェントへ渡す入力ブロックの組み立て。

オーケストレータ -> エージェント の入力は prompts/README.md の規約に従う:
  <TASK> ... </TASK>
  <CANDIDATES> [json...] </CANDIDATES>
  <HISTORY>    [json...] </HISTORY>
  <CONTEXT>    {json...} </CONTEXT>
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from itertools import count
from typing import Any


@dataclass
class Candidate:
    id: str
    service: str          # "claude" | "codex" | "mock"
    role: str             # 生成役割 (reasoning / expansion / ...)
    data: dict            # スキーマ検証済みの出力JSON
    round: int = 0        # 生成ラウンド (協働推論用)
    parent_ids: list[str] = field(default_factory=list)

    def view(self) -> dict:
        """エージェントへ渡す候補表現（id を保持させる）。"""
        return {
            "id": self.id,
            "service": self.service,
            "role": self.role,
            "round": self.round,
            "parent_ids": self.parent_ids,
            "data": self.data,
        }


class IdGen:
    """一意な候補IDを発番する。"""

    def __init__(self) -> None:
        self._counters: dict[str, count] = {}

    def next(self, prefix: str) -> str:
        c = self._counters.setdefault(prefix, count(1))
        return f"{prefix}-{next(c)}"


def _block(tag: str, payload: Any) -> str:
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    return f"<{tag}>\n{body}\n</{tag}>"


def build_task_message(
    task: str,
    candidates: list[Candidate] | None = None,
    history: list[Candidate] | None = None,
    context: dict | None = None,
) -> str:
    """エージェントへ渡す user メッセージ本文を組み立てる。"""
    parts = [f"<TASK>\n{task}\n</TASK>"]
    if candidates:
        parts.append(_block("CANDIDATES", [c.view() for c in candidates]))
    if history:
        parts.append(_block("HISTORY", [c.view() for c in history]))
    if context:
        parts.append(_block("CONTEXT", context))
    return "\n".join(parts)
