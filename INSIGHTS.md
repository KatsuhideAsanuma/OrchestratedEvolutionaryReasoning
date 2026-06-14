# INSIGHTS

本プロジェクトで得られた調査・実験の知見を蓄積する。

---

## 1. CLI サブエージェント基盤（claude / codex）

検証日: 2026-06-15 / claude 2.0.0 (Claude Code) / codex-cli 0.140.0-alpha.2

両CLIともCLI経由でコンテキストを外部制御したサブエージェント化が可能。

| 項目 | Claude Code | Codex |
|---|---|---|
| 非対話実行 | `claude -p "<prompt>"` | `codex exec "<prompt>"` |
| 構造化出力 | `--output-format json\|stream-json` | `--json` / `--output-schema <file>` |
| 作業ディレクトリ | cwd 依存（`-C` なし） | `-C/--cd <dir>` |
| コンテキスト注入 | `--append-system-prompt`, `--add-dir`, `--agents <json>` | `-c key=value`, `-p/--profile`, `--add-dir` |
| 設定の取捨 | `--setting-sources user,project,local`, `--strict-mcp-config` | `--ignore-user-config`, `--ignore-rules`, `--ephemeral` |
| サンドボックス | `--permission-mode`, `--allowedTools/--disallowedTools` | `-s read-only\|workspace-write\|danger-full-access` |
| セッション制御 | `--session-id`, `--resume`, `--fork-session` | `resume`, `fork` |

エージェント間チェーンには構造化I/O（claude `--output-format json` / codex `--output-schema`+`--json`）を用いる。

---

## 2. AGENTS.md / CLAUDE.md の参照挙動（実証）

`/tmp/agtest` に親・子ディレクトリを作り、各指示ファイルに固有マーカーを埋め込み、
「コンテキストに入ったマーカーを列挙させる」プローブで実測した結果。

### どのファイルを読むか

- **Codex は AGENTS.md のみ**（CLAUDE.md は無視）
- **Claude Code は CLAUDE.md のみ**（AGENTS.md は無視）
- 両者はデフォルトでは指示ファイルを共有しない。

### 探索スコープ（決定的な差異）

| | 探索の起点・範囲 | git 境界 |
|---|---|---|
| Codex (AGENTS.md) | git ルートから cwd まで下りながら全 AGENTS.md を連結 | **打ち切る** |
| Claude (CLAUDE.md) | cwd から上方向へ（`~/.claude` まで）全 CLAUDE.md を連結 | **無視する** |

実測:
- Codex・ネスト子（親と同一リポジトリ）→ `PARENT_AGENTS, CHILD_AGENTS`（両方）
- Codex・ネスト子（**自前 .git**）→ `CHILDREPO_AGENTS` のみ（**親が不可視**）
- Claude・ネスト子（自前 .git でも）→ `PARENT_CLAUDE, CHILDREPO_CLAUDE`（親が見える）
- Claude・親ツリー外の standalone → 自分のみ

---

## 3. 子実験プロジェクトを親から隔離する方法（両CLIとも可能）

研究上の問い「子プロジェクトで親の AGENTS.md を見ないようにできるか」→ **可能**。

- **Codex**: 子ディレクトリで `git init` するだけ。ネストしていても親 AGENTS.md は自動的に不可視になる。
- **Claude**: git では止まらないので別手段が必要。
  - `--setting-sources ""`（または `user`）で **全 CLAUDE.md を無効化**（親も子も）。
    CLAUDE.md は「project」設定ソースに紐づくため。ただし all-or-nothing（階層別の粒度なし）。
  - 子固有の指示は `--append-system-prompt "$(cat <子>/CLAUDE.md)"` で再注入する。
  - もしくは子を親ツリーの外に配置する。

---

## 4. Codex `--output-schema` の strict 制約（実証）

検証日: 2026-06-15。`codex exec --output-schema <file>` は OpenAI structured outputs の strict 検証を通す必要があり、
通常のJSON Schemaそのままでは 400 `invalid_json_schema` になる。準拠条件:

- 全オブジェクトに `additionalProperties: false`、`properties` の全キーを `required` に列挙。
- **各プロパティに `type` 必須**。`{"const":"x"}` 単独は不可 → `{"type":"string","enum":["x"]}` にする。
- `enum` のみのプロパティにも `type` を併記。
- 任意項目は `type: ["string","null"]` で表現する。

実測: `reasoning` スキーマで `role` を `const` にした版は 400 → `type+enum` へ修正後、
`codex exec --output-schema ... -o out.json` が exit 0 でスキーマ準拠JSONを出力（余分キー無し）。
本プロジェクトの `schemas/**` は全てこの制約に準拠済み。Claude側は出力強制フラグが無く、
`--output-format json` を受けてオーケストレータが同スキーマで照合検証する運用。

---

## 5. Codex サブエージェントの応答速度（実証）

検証日: 2026-06-15。ユーザの `~/.codex/config.toml` は `model_reasoning_effort = "xhigh"`。
この設定のままだと単純なタスク（"3+4を計算"相当）でも codex exec が **約9〜10分** かかり、
オーケストレータのタイムアウトを誘発する（実際に 550s で打ち切り発生）。

対策: 起動時に `-c model_reasoning_effort=medium` で上書きすると **約7.6秒** に短縮。
（claude reasoning は同条件で約12秒。）`CLIAdapter` は既定で `codex_reasoning_effort="medium"` を
注入する。重い課題のみ役割/ステージ単位で effort を上げる運用にする。

---

## 6. claude 並列起動と inotify 上限（実証・環境制約）

検証日: 2026-06-15。claude CLI は `~/.claude/settings.json` を inotify 監視する。
本環境は `fs.inotify.max_user_instances = 128`（passwordless sudo 不可で引上げ不能）で、
VSCode拡張・chrome 等が常時 ~97 instances を消費。claude サブエージェントを並列起動すると
枯渇し `Error: ENOSPC: System limit for number of file watchers reached` で exit 1 になる
（競合推論の claude ワーカーが3回連続失敗→codexは無影響、で発覚。codex は Rust 製で inotify 非依存）。

対策（`CLIAdapter` に実装済み）:
- claude プロセスの同時数をセマフォで制限（既定2）。
- ENOSPC は一時障害として待機付き再試行（`env_retries=5`, `env_backoff=3s` 漸増）。

恒久対策（要管理者権限）: `sudo sysctl -w fs.inotify.max_user_instances=1024`。

実証: 上記対策後、claude×1＋codex×1 ワーカー → codex 判定 → codex 統合 の競合推論が
end-to-end 成功（claude=98点/codex=94点でランク付け、両案を統合し正答 5050 を生成）。

### 推奨レシピ

```bash
# Codex 子エージェント（親から隔離）
( cd experiments/<name> && git init -q )   # 一度だけ
codex exec -C experiments/<name> --json "<prompt>"

# Claude 子エージェント（親から隔離）
claude -p "<prompt>" --output-format json \
  --setting-sources "" \
  --append-system-prompt "$(cat experiments/<name>/CLAUDE.md)"
```
