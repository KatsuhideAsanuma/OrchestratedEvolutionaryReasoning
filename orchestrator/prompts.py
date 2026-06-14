"""役割名から システムプロンプト と JSON Schema を解決する。

役割の分類はプレフィックスで決まる:
  judge-*      -> prompts/judge/,     schemas/judge/
  integrate-*  -> prompts/integrate/, schemas/integrate/
  それ以外     -> prompts/roles/,     schemas/roles/
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = ROOT / "prompts"
SCHEMAS_DIR = ROOT / "schemas"

ROLES = {
    "reasoning", "evaluation", "coding", "expansion", "selection", "rejection",
    "judge-competitive", "judge-collaborative", "judge-pipeline",
    "integrate-competitive", "integrate-collaborative", "integrate-pipeline",
}


def _subdir(role: str) -> str:
    if role.startswith("judge-"):
        return "judge"
    if role.startswith("integrate-"):
        return "integrate"
    return "roles"


def _check(role: str) -> None:
    if role not in ROLES:
        raise KeyError(f"unknown role: {role!r}. known: {sorted(ROLES)}")


@lru_cache(maxsize=None)
def system_prompt(role: str) -> str:
    _check(role)
    path = PROMPTS_DIR / _subdir(role) / f"{role}.md"
    return path.read_text(encoding="utf-8")


@lru_cache(maxsize=None)
def schema_path(role: str) -> Path:
    _check(role)
    return SCHEMAS_DIR / _subdir(role) / f"{role}.schema.json"


@lru_cache(maxsize=None)
def schema(role: str) -> dict:
    return json.loads(schema_path(role).read_text(encoding="utf-8"))
