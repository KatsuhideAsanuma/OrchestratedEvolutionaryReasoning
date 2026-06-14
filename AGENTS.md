# OrchestratedEvolutionaryReasoning

推論とコーディングにサブエージェント（サブスキル）を利用した、競合的・進化的な推論過程を研究するプロジェクト。

## ゴール

複数サービスのCLIエージェント（Claude Code / Codex）をサブエージェントとして起動し、
それぞれの推論結果を競合・評価・統合する「オーケストレーテッド進化的推論」基盤を構築する。

## 現在の状況（2026-06-15 中断時点 / 再開ポイント）

基盤＋3サブプロセスのオーケストレータまで実装・検証済み。

- ✅ claude / codex CLI のサブエージェント化方針を確定（CLI経由・非対話・構造化I/O）。
- ✅ 3サブプロセスを設計（`DESIGN.md`）: 競合推論 / 協働推論 / パイプライン。
- ✅ 役割別システムプロンプト（`prompts/`）と出力JSON Schema（`schemas/`）を作成。
- ✅ オーケストレータ実装（`orchestrator/` + `run.py`）。
- ✅ 検証: 3サブプロセス全てを mock で制御フロー確認。実機で claude+codex の競合推論を
  end-to-end 成功（`experiments/exp01/runs/comp02/`）。

**未着手（次の再開タスク候補）**:
- 協働推論・パイプラインの **実機** テスト（mock のみ済み）。
- 結果の集計・可視化レポート。
- コーディング役割の書込/実行（`allow_tools`）を伴う実機検証。

## リポジトリ構成

| パス | 内容 |
|---|---|
| `DESIGN.md` | 3サブプロセスの設計（mermaid図・データフロー・候補ID規約） |
| `INSIGHTS.md` | 調査・実験で得た知見（CLI挙動・実証結果・環境制約） |
| `prompts/` | 役割別システムプロンプト（roles/ judge/ integrate/） |
| `schemas/` | 役割別 出力JSON Schema（`prompts/` と同構成・strict準拠） |
| `orchestrator/` | 実装本体（prompts/candidates/cli/subprocesses）＋ README |
| `run.py` | CLI入口（competitive / collaborative / pipeline） |
| `experiments/` | 実験置き場（exp01 は自前gitで隔離済み） |

## 再開手順

```bash
pip install -r requirements.txt   # jsonschema
# まずオフラインで配線確認
python run.py competitive --task "..." --workers claude:reasoning:2 --mock
# 実機（環境制約に注意。下記参照）
python run.py competitive --task "..." \
    --workers claude:reasoning:1 codex:reasoning:1 --judge codex --integrate codex \
    --log-dir runs/r1 --out runs/r1/result.json
```
使い方の詳細は `orchestrator/README.md`。

## 重要な環境制約（実証済み・INSIGHTS.md §5,§6）

- **Codex が激遅**: `~/.codex/config.toml` の `model_reasoning_effort=xhigh` は1呼出 ~9–10分。
  `CLIAdapter` が既定で `-c model_reasoning_effort=medium`（~8秒）へ上書きして回避。
- **claude 並列で ENOSPC**: `fs.inotify.max_user_instances=128`（sudo不可）を claude の
  設定ファイル監視が枯渇させ落ちる。アダプタがセマフォ(同時2)＋ENOSPCバックオフ再試行で緩和。
  恒久対策（要管理者権限）: `sudo sysctl -w fs.inotify.max_user_instances=1024`。

## アーキテクチャ方針

- サブエージェント化は **CLI経由** で行う（アプリ内のTask機能は使わない）。
  コンテキストはオーケストレータ側で明示的に制御する。
- サブエージェントの起動は非対話モードを使う:
  - Claude: `claude -p "<prompt>" --output-format json`
  - Codex:  `codex exec "<prompt>" --json`（構造化したい場合は `--output-schema`）
- エージェント間のデータ受け渡しは構造化出力（JSON / JSON Schema）で行う。

## ディレクトリ規約

- `experiments/` — 実験の置き場。各実験は `experiments/<name>/` 配下に独立させる。
  - 各実験ディレクトリは **自前の `git init`** を行い、Codex のサブエージェントが
    親（本プロジェクト）の AGENTS.md を参照しないように隔離する。
  - Claude のサブエージェントを隔離する場合は `--setting-sources ""` を付け、
    実験固有の指示は `--append-system-prompt` で注入する。
- `INSIGHTS.md` — 調査・実験で得た知見を蓄積する。

## エージェント指示ファイルの扱い（重要）

- **Codex は AGENTS.md のみ** 参照する。探索は git リポジトリのルートで打ち切られる。
- **Claude Code は CLAUDE.md のみ** 参照する。探索は git 境界を無視してディレクトリツリーを上方向に辿る。

詳細・実証結果は [INSIGHTS.md](INSIGHTS.md) を参照。
