# システム設計・実装仕様書

音声入力をLLM（Gemma）によって構造化データに変換し、基幹データベースへ安全に保存するシステム。

## アーキテクチャ概要

- **Frontend**: Node.js + Vue 3 (Composition API) + Vite
  - ブラウザの Web Speech API を活用したリアルタイム音声テキスタライズ。
  - 単一画面（ProductionInput.vue）で音声録音・テキスト確認・送信を行う。
- **Backend**: Python 3.11 + FastAPI + Ollama + psycopg2
  - Ollama (Gemma2:2b) による構造化JSON出力（Pydanticスキーマ強制）。
  - psycopg2 ConnectionPool による型安全な SQL 発行とマスターデータの完全一致検索。
  - `/health` エンドポイントで DB・Ollama の死活を監視。
- **Database**: PostgreSQL 17
  - CHECK制約・外部キー制約でデータ整合性を担保。
  - docker-entrypoint-initdb.d による初期化SQL（V1, V2）でスキーマ管理。
- **LLM**: Ollama (Gemma2:2b)
  - プロンプトにマスタ名リストを付与し、正規形出力を強制。
  - Pydantic JSONスキーマを `format` パラメータで渡す。

---

## データベース設計 (PostgreSQL 17)

### V1: テーブル定義 + 初期マスターデータ

- `m_equipments` — 設備マスター（equipment_id PK, equipment_name, created_at）
- `m_processes` — 工程マスター（process_id PK, process_name, created_at）
- `m_defect_reasons` — 不良原因マスター（reason_id PK, reason_name, created_at）
- `t_production_records` — 生産実績トランザクション
  - record_id BIGSERIAL PK
  - equipment_id FK → m_equipments, process_id FK → m_processes, defect_reason_id FK → m_defect_reasons
  - good_count INT CHECK(>=0), defect_count INT CHECK(>=0)
  - start_at/end_at TIMESTAMPTZ, CHECK(start_at < end_at)
  - raw_voice_text TEXT（音声書き起こし証跡）, created_at TIMESTAMPTZ

初期マスターデータ: 設備11件、工程6件、不良原因8件。

### V2: UNIQUE制約 + インデックス追加

- マスター名にUNIQUE制約（重複防止）
- t_production_recordsの外部キーカラムにインデックス（equipment_id, process_id, defect_reason_id）
- 時間範囲検索用インデックス（start_at, end_at）

※ docker-compose.yml は V1・V2 の両方を docker-entrypoint-initdb.d にマウントしており、**新規（空）ボリューム**では自動で V1 → V2 の順に適用される。
※ ただし docker-entrypoint-initdb.d はデータディレクトリが空のときのみ実行されるため、**既存ボリュームでは V2 は適用されない**。既存環境へ V2 を適用するには手動で実行する（例: `psql -f database/V2__add_unique_constraints_and_indexes.sql`）か、`docker compose down -v` でボリュームを作り直すこと。

---

## AI解析・データ抽出ロジック

### 1. 抽出用データ構造（Pydanticモデル）

`ProductionVoiceResult` — equipmentName, processName, goodCount, defectCount, defectReason(Optional), startTime, endTime

### 2. LLM プロンプト戦略

- Ollamaの `gemma2:2b` モデルに `format` パラメータで Pydantic JSONスキーマを渡す
- プロンプトにマスタ名リストを付与（`get_master_names()` でDBから動的取得、TTLキャッシュ `MASTER_CACHE_TTL_SECONDS` 秒）
- 「現在時刻」と「音声テキスト」を同時に送信
- 言い直しが含まれる場合は最終値を優先するよう指示

### 3. マスター検索ロジック

- 表記揺れ正規化（`_normalize_name`：NFKC + 空白除去）した上で、
  `WHERE REPLACE(REPLACE(name, '　', ''), ' ', '') = %s` で検索 + `fetchall()` で件数判定
- 0件 → 400エラー / 2件以上 → 400エラー / 1件 → 正常処理
- 設備・工程・不良原因の全マスター検索に適用

### 4. 時間処理

- `DB_TZ` 環境変数でタイムゾーン指定（デフォルト `Asia/Tokyo`）
- `zoneinfo.ZoneInfo` で明示的なタイムゾーン認識
- startTime == endTime の場合は startTime を endTime - 1時間 に自動補正
- コロン欠落時は startTime → "00:00" / endTime → 現在時刻 にデフォルト

---

## API エンドポイント

### GET /health

DBとOllamaの死活チェック。

```json
// 正常時
{ "status": "ok", "database": "ok", "ollama": "ok" }
// 異常時
{ "status": "ok", "database": "error: Connection refused", "ollama": "ok" }
```

### POST /api/voice/analyze

音声テキストを解析してDBに保存。

```
Request:  {"text": "加工完了。成形機No.01。良品448、不良2（ショート）。9時から今終わり。"}
Response: {"status": "success", "message": "実績を正常に自動登録しました。"}
```

---

## 環境変数

`.env.example` を `.env` にコピーして使用。

| 変数名 | 説明 | デフォルト |
|--------|------|-----------|
| DB_HOST | PostgreSQLホスト | localhost |
| DB_PORT | PostgreSQLポート | 5432 |
| DB_NAME | データベース名 | factory_production_db |
| DB_USER | ユーザ名 | factory_user |
| DB_PASSWORD | パスワード | factory_password |
| OLLAMA_BASE_URL | Ollama API URL | http://localhost:11434 |
| OLLAMA_MODEL | Ollamaモデル名 | gemma2:2b |
| CORS_ORIGINS | CORS許可オリジン（カンマ区切り） | http://localhost:3000 |
| DB_TZ | タイムゾーン | Asia/Tokyo |

---

## テスト

```bash
make test
```

pytest で 23件のテスト（正常系4、エラー系5、境界値14）。

---

## 起動方法

```bash
# 全体起動
make all-up

# 個別起動 / 終了 / ログ
make db-up        make db-down        make db-log
make ollama-up    make ollama-down    make ollama-log
make backend-up   make backend-down   make backend-log
make frontend-up  make frontend-down  make frontend-log

# 全体終了
make all-down

# 完全クリーン（ボリューム含め）
make clean

# 再ビルド
make build

# プロダクション構成
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```
