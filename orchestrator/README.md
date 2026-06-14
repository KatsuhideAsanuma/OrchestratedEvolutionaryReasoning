# orchestrator — 実装

3サブプロセスを管理し、`claude` / `codex` をCLIサブエージェントとして投入する。

## 構成

| ファイル | 役割 |
|---|---|
| `prompts.py` | 役割名 → システムプロンプト / JSON Schema の解決 |
| `candidates.py` | `Candidate` モデル、ID発番、`<TASK>/<CANDIDATES>/<HISTORY>/<CONTEXT>` ブロック生成 |
| `cli.py` | `CLIAdapter`（claude/codex起動＋スキーマ検証＋リトライ）, `MockAdapter`（オフライン検証） |
| `subprocesses.py` | `competitive` / `collaborative` / `Pipeline` |
| `../run.py` | ターミナルからの実行エントリ |

## CLI起動の要点（cli.py）

- **codex**: `codex exec <SP+task> --json --output-schema <schema> -o out.json -s read-only --skip-git-repo-check -C <tmp>`
  リポジトリ外の一時 cwd で実行し、親 AGENTS.md の混入を防ぐ。出力はスキーマ強制。
- **claude**: `claude -p <task> --output-format json --append-system-prompt <SP> --setting-sources ""`
  CLAUDE.md を無効化。`.result` を取り出しスキーマ検証、失敗時は修正指示を添えて再試行。
- 非コーディング役割はツール無効（claude `--disallowed-tools`, codex `read-only`）。
  `allow_tools=True` で書込/実行を許可（claude `acceptEdits`+`--add-dir`, codex `workspace-write`）。

## 使い方

```bash
pip install -r requirements.txt

# 競合推論
python run.py competitive --task "..." \
    --workers claude:reasoning:2 codex:reasoning:1 \
    --judge claude --integrate claude
# 単一選定にする場合: --select

# 協働推論
python run.py collaborative --task-file t.txt \
    --workers claude:reasoning:2 --expanders codex:expansion:2 \
    --judge claude --rejector claude --integrate claude --max-rounds 3

# パイプライン（定義JSONは experiments/exp01/pipeline.example.json 参照）
python run.py pipeline --spec pipeline.json --task "..."

# オフライン検証（API不要・制御フロー確認）
python run.py competitive --task "..." --workers claude:reasoning:2 --mock
```

ワーカー指定書式: `service:role[:count[:model]]`（例 `codex:coding:2:gpt-5.5`）。

## Python API

```python
from orchestrator import CLIAdapter, competitive, Pipeline

adapter = CLIAdapter(log_dir=Path("runs/r1"))
res = competitive(adapter, "課題", workers=[("claude","reasoning",2,None),
                                            ("codex","reasoning",1,None)],
                  judge_service="claude", integrate_service="claude")
print(res["final"])
```

## パイプライン定義（JSON）

```json
{
  "name": "reason-gate-integrate",
  "stages": [
    {"role": "reasoning", "service": "claude", "fanout": 2},
    {"role": "judge-pipeline", "service": "claude", "gate_criteria": "...", "max_attempts": 2},
    {"role": "integrate-pipeline", "service": "claude"}
  ]
}
```

- 通常ステージは直前出力を `<CANDIDATES>` で受け、`fanout` 個を並列生成。
- `judge-pipeline` は品質ゲート（pass/retry/fail）。retry時は直前プロデューサを再実行。
