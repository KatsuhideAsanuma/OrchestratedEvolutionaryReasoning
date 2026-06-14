"""CLIサブエージェントの起動アダプタ。

claude / codex を非対話モードで起動し、役割スキーマで出力JSONを検証して返す。
- codex : `--output-schema` で出力を強制（OpenAI structured outputs）。
- claude: 出力強制フラグが無いため `--output-format json` を受け、こちらでスキーマ検証＋リトライ。

AGENTS.md/CLAUDE.md 汚染の回避:
- codex はリポジトリ外の一時 cwd で実行（git-root 探索の打ち切りを利用）。
- claude は `--setting-sources ""` で全 CLAUDE.md を無効化。
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jsonschema

from . import prompts

# claude CLI は settings.json を inotify 監視する。並列起動で
# fs.inotify.max_user_instances を枯渇させ ENOSPC で落ちる環境があるため、
# claude プロセスの同時数を絞り、ENOSPC は一時障害として待機・再試行する。
_CLAUDE_SEMAPHORE = threading.Semaphore(2)
_ENOSPC = "ENOSPC"


@dataclass
class AgentResult:
    ok: bool
    service: str
    role: str
    data: dict | None = None
    raw: str = ""
    error: str | None = None
    attempts: int = 0
    cmd: list[str] = field(default_factory=list)


_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


def _extract_json(text: str) -> dict:
    """テキストから単一JSONオブジェクトを取り出す（フェンス/前後文に頑健）。"""
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    m = _FENCE.search(text)
    if m:
        return json.loads(m.group(1))
    # 最初の { から最後の } までを試す
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(text[start : end + 1])
    raise json.JSONDecodeError("no JSON object found", text, 0)


class CLIAdapter:
    """claude / codex を起動する本番アダプタ。"""

    def __init__(
        self,
        *,
        timeout: int = 600,
        max_retries: int = 2,
        codex_sandbox: str = "read-only",
        codex_reasoning_effort: str | None = "medium",
        env_retries: int = 5,
        env_backoff: float = 3.0,
        log_dir: Path | None = None,
    ) -> None:
        self.timeout = timeout
        self.max_retries = max_retries
        # inotify 枯渇(ENOSPC)等の一時障害に対する待機付き再試行
        self.env_retries = env_retries
        self.env_backoff = env_backoff
        self.codex_sandbox = codex_sandbox
        # ユーザ config の model_reasoning_effort=xhigh 等は非常に低速なため、
        # サブエージェントでは既定で medium へ上書きする（None で上書きしない）。
        self.codex_reasoning_effort = codex_reasoning_effort
        self.log_dir = log_dir
        self._log_seq = 0

    # ---- public API -------------------------------------------------
    def run(
        self,
        service: str,
        role: str,
        task: str,
        *,
        model: str | None = None,
        allow_tools: bool = False,
        cwd: str | None = None,
    ) -> AgentResult:
        sp = prompts.system_prompt(role)
        sch = prompts.schema(role)
        attempt_task = task
        last_err = None
        raw = ""
        cmd: list[str] = []
        for attempt in range(1, self.max_retries + 2):
            try:
                if service == "claude":
                    raw, cmd = self._run_claude(sp, attempt_task, model, allow_tools, cwd)
                elif service == "codex":
                    raw, cmd = self._run_codex(role, sp, attempt_task, model, allow_tools, cwd)
                else:
                    return AgentResult(False, service, role, error=f"unknown service: {service}")
                data = _extract_json(raw)
                jsonschema.validate(data, sch)
                self._log(service, role, attempt, raw, ok=True)
                return AgentResult(True, service, role, data=data, raw=raw, attempts=attempt, cmd=cmd)
            except (json.JSONDecodeError, jsonschema.ValidationError) as e:
                last_err = f"{type(e).__name__}: {e}"
                self._log(service, role, attempt, raw, ok=False, err=last_err)
                # スキーマ違反は修正指示を添えて再試行
                attempt_task = (
                    f"{task}\n\n<CORRECTION>\n前回の出力はスキーマ検証に失敗しました: {last_err}\n"
                    "スキーマに厳密に従い、JSONオブジェクトのみを返してください。\n</CORRECTION>"
                )
            except subprocess.TimeoutExpired:
                last_err = f"timeout after {self.timeout}s"
                self._log(service, role, attempt, raw, ok=False, err=last_err)
            except subprocess.CalledProcessError as e:
                last_err = f"CLI exited {e.returncode}: {(e.stderr or '')[:500]}"
                self._log(service, role, attempt, raw, ok=False, err=last_err)
        return AgentResult(False, service, role, raw=raw, error=last_err, attempts=self.max_retries + 1, cmd=cmd)

    # ---- claude -----------------------------------------------------
    def _run_claude(self, sp, task, model, allow_tools, cwd):
        cmd = [
            "claude", "-p", task,
            "--output-format", "json",
            "--append-system-prompt", sp,
            "--setting-sources", "",
        ]
        if model:
            cmd += ["--model", model]
        if allow_tools:
            cmd += ["--permission-mode", "acceptEdits"]
            if cwd:
                cmd += ["--add-dir", cwd]
        else:
            cmd += ["--disallowed-tools", "Bash", "Edit", "Write", "NotebookEdit"]
        # claude は inotify を使うため同時数を絞り、ENOSPC は待機して再試行
        for env_try in range(self.env_retries + 1):
            with _CLAUDE_SEMAPHORE:
                proc = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=self.timeout, cwd=cwd,
                )
            if proc.returncode == 0:
                break
            if _ENOSPC in (proc.stderr or "") and env_try < self.env_retries:
                time.sleep(self.env_backoff * (env_try + 1))
                continue
            raise subprocess.CalledProcessError(proc.returncode, cmd, proc.stdout, proc.stderr)
        envelope = json.loads(proc.stdout)
        # claude -p --output-format json は {result: "..."} を返す
        return envelope.get("result", proc.stdout), cmd

    # ---- codex ------------------------------------------------------
    def _run_codex(self, role, sp, task, model, allow_tools, cwd):
        full = f"{sp}\n\n{task}"
        sandbox = "workspace-write" if allow_tools else self.codex_sandbox
        with tempfile.TemporaryDirectory(prefix="oer-codex-") as tmp:
            out_file = Path(tmp) / "out.json"
            run_cwd = cwd or tmp  # リポジトリ外で実行し AGENTS.md 汚染を避ける
            cmd = [
                "codex", "exec", full,
                "--json",
                "--output-schema", str(prompts.schema_path(role)),
                "-o", str(out_file),
                "-s", sandbox,
                "--skip-git-repo-check",
                "-C", run_cwd,
            ]
            if self.codex_reasoning_effort:
                cmd += ["-c", f"model_reasoning_effort={self.codex_reasoning_effort}"]
            if model:
                cmd += ["-m", model]
            subprocess.run(
                cmd, capture_output=True, text=True, timeout=self.timeout, check=True,
                stdin=subprocess.DEVNULL,
            )
            return out_file.read_text(encoding="utf-8"), cmd

    # ---- logging ----------------------------------------------------
    def _log(self, service, role, attempt, raw, *, ok, err=None):
        if not self.log_dir:
            return
        self._log_seq += 1
        self.log_dir.mkdir(parents=True, exist_ok=True)
        status = "ok" if ok else "fail"
        p = self.log_dir / f"{self._log_seq:03d}-{service}-{role}-a{attempt}-{status}.json"
        rec = {"service": service, "role": role, "attempt": attempt, "ok": ok, "error": err, "raw": raw}
        p.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")


class MockAdapter:
    """オフラインで制御フローを検証するためのモック。

    役割スキーマから最小の妥当インスタンスを生成して返す（API不要）。
    judge.continue は False になるため協働ループは1ラウンドで停止する。
    """

    def __init__(self, **_: Any) -> None:
        pass

    def run(self, service, role, task, *, model=None, allow_tools=False, cwd=None) -> AgentResult:
        sch = prompts.schema(role)
        data = _mock_instance(sch)
        # 参照系の役割は候補IDを尊重するよう、taskから最初のidを拾う
        first_id = _first_candidate_id(task)
        if role == "selection" and first_id:
            data["selected_id"] = first_id
        if role == "judge-competitive" and first_id:
            data["best_id"] = first_id
            data["rankings"] = [{
                "id": first_id, "rank": 1, "score": 80,
                "strengths": ["mock"], "weaknesses": [], "rationale": "mock",
            }]
        if role == "rejection" and first_id:
            data["kept"] = [first_id]
        try:
            jsonschema.validate(data, sch)
        except jsonschema.ValidationError as e:
            return AgentResult(False, service, role, error=str(e))
        return AgentResult(True, service, role, data=data, raw=json.dumps(data), attempts=1)


def _first_candidate_id(task: str) -> str | None:
    m = re.search(r'"id"\s*:\s*"([^"]+)"', task)
    return m.group(1) if m else None


def _mock_instance(schema: dict) -> Any:
    t = schema.get("type")
    if "enum" in schema:
        return schema["enum"][0]
    if t == "object":
        out = {}
        props = schema.get("properties", {})
        for key in schema.get("required", list(props)):
            out[key] = _mock_instance(props.get(key, {}))
        return out
    if t == "array":
        return []
    if t == "string" or (isinstance(t, list) and "string" in t):
        return "mock"
    if t == "integer":
        return 0
    if t == "number":
        return 0.5
    if t == "boolean":
        return False
    if isinstance(t, list) and "null" in t:
        return None
    return "mock"
