# schemas — 役割別 出力JSON Schema

`prompts/` の各役割の出力契約に対応する JSON Schema。構造を強制／検証するために使う。
`prompts/` とディレクトリ構成を一致させてある（`roles/` `judge/` `integrate/`）。

## 使い方

### Codex（出力強制）
`--output-schema` でモデル出力をスキーマに強制できる（OpenAI structured outputs）。
```bash
codex exec --json \
  --output-schema schemas/roles/reasoning.schema.json \
  -o out.json \
  "$(cat prompts/roles/reasoning.md)

<TASK>...</TASK>"
# out.json に最終メッセージ（スキーマ準拠JSON）が書き出される
```

### Claude（検証）
Claude CLI に出力強制フラグは無い。`--output-format json` で受け取り、オーケストレータ側で
このスキーマに照合して検証・リトライする運用にする。
```bash
claude -p "<TASK>" --output-format json \
  --append-system-prompt "$(cat prompts/roles/reasoning.md)" \
  | jq -r '.result'   # ← これを reasoning.schema.json で検証
```

## strict モードの制約（重要・実証済み）

Codex の `--output-schema` は OpenAI structured outputs の strict 検証を通る必要がある:

- すべてのオブジェクトに `additionalProperties: false`。
- `properties` の全キーを `required` に列挙（任意項目は `type: ["...","null"]` で表現）。
- **各プロパティは `type` を必須**。`const` 単独は不可 → `{"type":"string","enum":["値"]}` で表す。
- `enum` だけのプロパティも `type` を併記する。

これらに反すると 400 `invalid_json_schema` になる（reasoning スキーマで実証→修正済み）。
本ディレクトリの全スキーマはこの制約に準拠している。
