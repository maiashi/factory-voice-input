# Factory Voice Input API

音声入力をLLM（Gemma）によって構造化データに変換し、基幹データベースへ安全に保存するシステム。

## アーキテクチャ

- **Frontend**: Node.js + Vue 3 + Vite — Web Speech API によるリアルタイム音声テキスタライズ
- **Backend**: Python 3.11 + FastAPI + Ollama + psycopg2 — Pydanticスキーマ強制の構造化JSON出力
- **Database**: PostgreSQL 17 — CHECK制約・FK制約でデータ整合性担保
- **LLM**: Ollama (Gemma2:2b)

## 起動方法

```bash
# 全体起動
make all-up

# 個別起動
make db-up
make ollama-up
make backend-up
make frontend-up

# 全体終了
make all-down

# 完全クリーン（ボリューム含め）
make clean

# 再ビルド
make build

# プロダクション構成
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

## 環境変数

`.env.example` を `.env` にコピーして必要に応じて変更してください。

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

## テスト

```bash
make test
```

pytest で 23件のテスト（正常系4、エラー系5、境界値14）。
