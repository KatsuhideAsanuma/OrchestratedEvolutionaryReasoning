# prompts — CLIサブエージェント用システムプロンプト

各ファイルはCLIサブエージェントに投入するシステムプロンプト本体。役割ごとに分類。

```
prompts/
  roles/        ワーカー・派生・補助役割（サービス非依存・サブプロセス共通）
    reasoning.md      推論
    evaluation.md     評価
    coding.md         コーディング
    expansion.md      展開
    selection.md      選定
    rejection.md      棄却
  judge/        判定（サブプロセスごとに1種）
    judge-competitive.md
    judge-collaborative.md
    judge-pipeline.md
  integrate/    統合（サブプロセスごとに1種）
    integrate-competitive.md
    integrate-collaborative.md
    integrate-pipeline.md
```

## 共通規約（全役割が従う）

1. **出力は単一のJSONオブジェクトのみ**。前後に説明文・コードフェンス（```）・挨拶を付けない。
2. JSONは各プロンプトに定義された **出力契約（スキーマ）** に厳密に従う。未知のキーを足さない。
3. `content` 等の自由記述は **入力タスクの言語** に合わせる。
4. オーケストレータが付与した候補 `id` は **改変せずそのまま参照** する。
5. 指示がない限り外部ツール・ファイル編集は行わない（`coding` で必要な場合を除く）。
6. `confidence` は 0.0–1.0 の自己評価。根拠のない高評価を避ける。

## 入力フォーマット（オーケストレータ → エージェント）

オーケストレータは task 本文の後に、必要に応じて以下のJSONブロックを付して渡す:

```
<TASK>
（元のタスク/プロンプト）
</TASK>
<CANDIDATES>
[{"id":"c-claude-1","role":"reasoning","content":"...","confidence":0.7}, ...]
</CANDIDATES>
<HISTORY>
[ ...過去ラウンドの残余候補... ]
</HISTORY>
<CONTEXT>
{ "round": 2, "criteria": "...", "k": 3, ... }
</CONTEXT>
```

各役割は自分が必要とするブロックのみ参照する。
