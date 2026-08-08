# 📋 工場音声入力システム ソースコードレビュー・改善TODOリスト

このファイルは、工場音声入力システム（API・フロントエンド・DB）のソースレビューに基づく、効率化、最適化、および不具合修正のタスク一覧です。
各項目の進捗を確認できるようチェックボックスを設けています。対応状況に応じて `[ ]` を `[x]` に更新してください。

---

## 1. バックエンド（FastAPI / Python）

### 1.1 致命的な不具合の修正
- [x] **タイムゾーン・オフセット符号の修正**
  - **現状**: `tz_offset_str = f"+{tz_offset[1:3]}:{tz_offset[3:5]}"` のように符号が `+` に固定されていました。負のオフセット（例: `-0500`）を持つタイムゾーンを指定した場合に間違った時刻で保存されるバグがありました。
  - **改善**: 実際の符号（`tz_offset[0]`）を動的に利用してオフセットを構築するよう実装を修正しました。`tz_offset_str = f"{tz_offset[0]}{tz_offset[1:3]}:{tz_offset[3:5]}"` に修正。
- [x] **日付をまたぐ夜勤シフトの時間逆転によるCHECK制約エラーの回避**
  - **現状**: 22:00（開始）から翌日02:00（終了）のような夜勤実績を音声入力した際、日付が同じ `Y-m-d` で結合されるため、`start_at`（22:00）> `end_at`（02:00）となり、DBの `check_work_time` CHECK制約に違反して500エラー（DBエラー）になります。
  - **改善**: `startTime` が `endTime` より大きい場合は日付またぎが発生したと判断し、`end_at` の日付を翌日（`today + 1日`）にする自動補正ロジックを実装しました。

### 1.2 アーキテクチャ・効率化の改善
- [x] **マスターデータの二重定義の解消（Source of Truth の一本化）**
  - **現状**: `main.py` 内に `EQUIPMENT_NAMES`、`PROCESS_NAMES`、`DEFECT_REASON_NAMES` がリストとしてハードコードされており、データベース（PostgreSQL）のマスタ定義と二重管理になっています。マスタレコードがDB側で追加・変更された場合、Python側を書き直さないとプロンプトに反映されず、不整合が生じます。
  - **改善**: アプリケーション起動時、またはリクエスト受信時にデータベースからマスタ名を動的に `SELECT` してプロンプトの組み立てに使用する実装に変更します（負荷低減のため、適度なキャッシュ層の導入も検討）。
  - **対応**: `_fetch_master_names()` でDBから動的取得し、`get_master_names()` でTTLキャッシュ（`MASTER_CACHE_TTL_SECONDS`、デフォルト300秒）する実装に変更。ハードコードリストを削除。PR #10。
- [x] **マスタ検索処理のロバスト性向上**
  - **現状**: `WHERE equipment_name = %s` による完全一致でマスタIDを逆引きしています。LLMの出力に微小な表記揺れ（半角・全角スペースの混入、大文字・小文字、数字の半角全角など）があった場合、マッチせず 400エラーになります。
  - **改善**: LLM出力のトリム（不要な空白除去）、またはDB検索時に `REPLACE` 関数などを組み合わせた部分曖昧マッチや、正規化テーブルを利用したソフトマッチ機構を導入します。
  - **対応**: `_normalize_name()`（NFKC正規化 + 空白除去）と、DB側 `REPLACE(REPLACE(name, '　', ''), ' ', '')` 比較で表記揺れを吸収。設備・工程・不良原因の3検索に適用。PR #9。

### 1.3 堅牢性・設定の最適化
- [x] **CORS設定（CORS_ORIGINS）のパース処理の安全化**
  - **現状**: 環境変数 `CORS_ORIGINS` をカンマで分割する際、`.split(",")` のみを実行していました。`.env` で `"http://localhost:3000, http://example.com"` のようにスペースを挟んで記述されていた場合、余分なスペースが含まれてしまいCORSが失敗しました。
  - **改善**: 各オリジンに対して `.strip()` を実行し、余分な前後の空白を取り除くように修正しました。`CORS_ORIGINS = [origin.strip() for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")]` に修正。
- [x] **コロン欠落時の時刻パースの最適化**
  - **現状**: LLMがコロンを忘れて `"0900"` などの時間表記を出力した場合、現行はコロンがないためデフォルト値（`"00:00"` や `current_time_str`）にフォールバックされます。
  - **改善**: `"0900"` や `"1700"` のような4桁、または `"900"` のような3桁の数字列であれば、自動で `"09:00"` や `"17:00"` にフォーマット補正して解析に引き渡すヘルパー関数を導入します。
  - **対応**: `_parse_hhmm()` を導入。4桁/3桁のコロン欠落を補正し、不正値（`25:00` 等）はフォールバック。PR #7。
- [x] **DB接続切れ（コネクション切断）対策の追加**
  - **現状**: 長時間リクエストがない場合やDBサーバーの一時的な再起動により、コネクションプール内の接続が切れて `InterfaceError` が発生する可能性があります。
  - **改善**: プールから接続を取得する際、または利用前に `SELECT 1` を実行して生存確認（Ping）を行う仕組み、もしくは `psycopg2` の再接続リトライ処理をコンテキストマネージャーに追加します。
  - **対応**: `get_db_connection()` に `SELECT 1` による生存確認と、切断時は close 付き破棄 → 再接続1回試行を追加。PR #8。

---

## 2. フロントエンド（Vue / Node.js）

- [x] **Web Speech API 自動停止時の `isRecording` ステータス同期**
  - **現状**: ブラウザの音声認識機能（Web Speech API）は、一定時間無音が続いたりネットワーク接続が不安定になったりすると、自動的に停止します（`onend` が発火）。しかし、Vue の `isRecording` ステータスは `true` のままであるため、画面上は「録音中」に見えるのに実際には音声を拾っていないという乖離が発生しました。
  - **改善**: `recognition.onend` イベントハンドラを実装し、音声認識が停止した際には自動的に `isRecording.value = false` に切り替えて、UIの表示状態と同期させました。
- [x] **音声認識エラー時のユーザー体験（UX）向上**
  - **現状**: 音声認識中にエラーが発生した際、`statusMessage` に英語のエラーメッセージがそのまま表示されるため、現場の作業員が理解しづらい場合があります（例: `no-speech`, `audio-capture` などのエラーコード）。
  - **改善**: 主要なエラーコード（`no-speech`, `network`, `not-allowed` 等）を親切な日本語メッセージに翻訳して表示するマッピングを用意しました。
- [x] **Web Speech API の `onend` イベントハンドラの欠如**
  - **現状**: `recognition.onend` イベントハンドラが実装されておらず、音声認識が自動的に停止した際に `isRecording` ステータスが `true` のままになるバグがありました。
  - **改善**: `recognition.onend` イベントハンドラを追加し、音声認識が停止した際に `isRecording.value = false` に切り替えるように修正しました。

---

## 3. データベース（PostgreSQL）

- [x] **マイグレーション V2 の自動適用または docker-compose.yml への統合**
  - **現状**: `AGENTS.md` に「docker-compose.ymlではV1のみが自動ロードされる」と記載があり、インデックスやUNIQUE制約を追加する V2 マイグレーションが手動実行に依存していました。
  - **改善**: ローカル開発環境の起動時に V2 マイグレーションも自動的に適用されるよう、`docker-compose.yml` 内の初期化スクリプトの設定に V2 マイグレーションファイルを追加しました。`./database/V2__add_unique_constraints_and_indexes.sql:/docker-entrypoint-initdb.d/11_v2_migration.sql:r` を追加。

---

## 4. 追加のソースレビューで見つかった問題

### 4.1 バックエンド（FastAPI / Python）
- [x] **タイムゾーンオフセットの符号固定バグ**
  - **現状**: `main.py` の 302-303行目で `tz_offset_str = f"+{tz_offset[1:3]}:{tz_offset[3:5]}"` のように符号が `+` に固定されていました。実際のオフセット符号は `tz_offset[0]` で取得すべきです。
  - **改善**: `tz_offset_str = f"{tz_offset[0]}{tz_offset[1:3]}:{tz_offset[3:5]}"` に修正し、負のオフセットにも対応しました。
- [x] **夜勤シフトの時間逆転によるCHECK制約エラー**
  - **現状**: 22:00（開始）から翌日02:00（終了）のような夜勤実績を音声入力した際、日付が同じ `Y-m-d` で結合されるため、`start_at`（22:00）> `end_at`（02:00）となり、DBの `check_work_time` CHECK制約に違反して500エラーになります。
  - **改善**: `startTime` が `endTime` より大きい場合は日付またぎが発生したと判断し、`end_at` の日付を翌日（`today + 1日`）にする自動補正ロジックを実装しました。
- [x] **CORS設定のパース処理の安全化不足**
  - **現状**: `main.py` の 27行目で `CORS_ORIGINS = os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")` のようにスペースを挟んで記述されていた場合、余分なスペースが含まれてしまいCORSが失敗します。
  - **改善**: `CORS_ORIGINS = [origin.strip() for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")]` に修正し、各オリジンに対して `.strip()` を実行しました。

### 4.2 フロントエンド（Vue / Node.js）
- [x] **Web Speech API の `onend` イベントハンドラの欠如**
  - **現状**: `ProductionInput.vue` の 63-90行目で `recognition.onresult` と `recognition.onerror` は実装されているが、`recognition.onend` が実装されていませんでした。
  - **改善**: `recognition.onend` イベントハンドラを追加し、音声認識が停止した際に `isRecording.value = false` に切り替えるように修正しました。
- [x] **音声認識エラー時のユーザー体験（UX）向上不足**
  - **現状**: `ProductionInput.vue` の 84-89行目でエラー発生時に英語のエラーメッセージがそのまま表示されていました。
  - **改善**: 主要なエラーコード（`no-speech`, `network`, `not-allowed` 等）を親切な日本語メッセージに翻訳して表示するマッピングを用意しました。

### 4.3 データベース（PostgreSQL）
- [x] **マイグレーション V2 の自動適用不足**
  - **現状**: `docker-compose.yml` の 14行目で `./database/V1__create_tables.sql:/docker-entrypoint-initdb.d/10_init.sql:r` しか指定されておらず、V2のマイグレーションが手動実行に依存していました。
  - **改善**: `docker-compose.yml` に `./database/V2__add_unique_constraints_and_indexes.sql:/docker-entrypoint-initdb.d/11_v2_migration.sql:r` を追加し、V2マイグレーションも自動的に適用されるようにしました。