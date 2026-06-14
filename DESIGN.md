# DESIGN — オーケストレーテッド進化的推論

3つのサブプロセスと、それらが投入するCLIサブエージェントの役割（システムプロンプト）を定義する。
サブプロセスはオーケストレータ（ツール）が管理し、各役割は `prompts/` 配下のシステムプロンプトとして
`claude` / `codex` の CLI サブエージェントに投入される。

## 用語

- **ワーカー役割**: `推論(reasoning)` / `評価(evaluation)` / `コーディング(coding)`。
  同一プロンプトを投げて候補（候補=candidate）を生成する基本ユニット。
- **展開(expansion)**: 既存候補を入力に、新しい方向へ派生案を生む役割（協働推論で使用）。
- **判定(judge)**: 候補群を採点・順位付け、または継続/終了・通過/再試行を決定する役割。サブプロセスごとに1種。
- **統合(integrate)**: 候補群＋判定を合成し最終成果物を作る役割。サブプロセスごとに1種。
- **選定(selection)**: 合成せず「最良の1案」を選ぶ役割（統合の代替）。
- **棄却(rejection)**: 品質の低い候補をプールから除外し、残余を履歴として返す役割（協働推論で使用）。

すべての役割は **構造化出力（単一JSONオブジェクト）** を返す。これによりオーケストレータが
決定論的にエージェント間でデータを受け渡せる。

## 候補ID規約

オーケストレータは各候補に一意な `id`（例 `c-claude-1`, `c-codex-2`, `x-1`）を付与して
下流エージェントに渡す。判定/統合/選定/棄却の各役割は **与えられた id を保持して参照** する。

---

## サブプロセス1: 競合推論 (competitive)

同一プロンプトを指定数のワーカー（claude×X, codex×Y）に並列投入 → 指定サービスの判定エージェントが
採点・順位付け → 統合エージェントが合成。

```mermaid
flowchart LR
  P[同一プロンプト] --> W1[claude × X]
  P --> W2[codex × Y]
  W1 --> J[判定 competitive]
  W2 --> J
  J --> I[統合 competitive]
  I --> OUT[最終成果物]
```

使用役割: ワーカー（推論|評価|コーディング）, `judge-competitive`, `integrate-competitive`
（合成ではなく単一選択にしたい場合は `integrate-competitive` の代わりに `selection`）。

---

## サブプロセス2: 協働推論 (collaborative)

同一プロンプトをワーカー群に投入 → 初期候補を展開エージェント群に投入 → 協働判定が継続/終了を判断
→ 継続なら棄却エージェントが品質の低い初期案/展開案を除外し残余を履歴として送る → 再展開 …
→ 判定が終了と判断したら統合。

```mermaid
flowchart TD
  P[同一プロンプト] --> W[ワーカー claude×X / codex×Y]
  W --> E[展開 × M]
  E --> J{判定 collaborative<br/>継続?}
  J -- 終了 --> I[統合 collaborative] --> OUT[最終成果物]
  J -- 継続 --> R[棄却] -- 残余=履歴 --> E
```

ループ本体 = 展開 → 判定 →（継続時）棄却 → 履歴付きで再展開。
使用役割: ワーカー, `expansion`, `judge-collaborative`, `rejection`, `integrate-collaborative`。

---

## サブプロセス3: パイプライン (pipeline)

オーケストレータがエージェント種別とシステムプロンプトをシーケンスとして指定し、パイプラインを登録。
必要時にプロンプトとともに呼び出すと、各ステージの出力が次ステージの入力になる。

```mermaid
flowchart LR
  IN[入力プロンプト] --> S1[ステージ1<br/>種別+SP] --> S2[ステージ2<br/>種別+SP] --> S3[ステージ3<br/>...] --> OUT[出力]
```

- ステージにはどの役割でも置ける（推論/評価/コーディング/展開/選定/統合 等）。
- `judge-pipeline` は **品質ゲート**（通過 / 再試行 / 失敗）としてステージ間に挿入できる。
- `integrate-pipeline` は **ファンアウト後の合流**（複数入力→1出力）に使う。

使用役割: 任意の役割 + `judge-pipeline`, `integrate-pipeline`。

---

## CLIへの投入方法

各 `prompts/**/*.md` はシステムプロンプト本体。CLIごとの注入方法:

- **Claude**: `claude -p "<task>" --output-format json --append-system-prompt "$(cat prompts/roles/reasoning.md)"`
  （親 CLAUDE.md を排除したい場合は `--setting-sources ""` を併用）
- **Codex**: `--append-system-prompt` 相当が無いため、システムプロンプトを task の先頭に連結するか、
  実験ディレクトリの `AGENTS.md` に配置する。構造化出力は `--output-schema <schema.json> --json`。

出力契約の詳細は各プロンプトファイル内に記載。共通規約は `prompts/README.md` を参照。
各役割の出力JSON Schemaは `schemas/`（`prompts/` と同構成）にあり、Codex は `--output-schema` で
出力を強制、Claude はオーケストレータ側で照合検証する。詳細は `schemas/README.md`。
