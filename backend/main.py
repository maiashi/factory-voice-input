from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, ValidationError
from datetime import datetime, time, timedelta, timezone
from contextlib import contextmanager
from typing import Optional
import os
import re
import time
import logging
import unicodedata
import psycopg2
from psycopg2.extras import DictCursor
from psycopg2 import pool
import ollama
import zoneinfo

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ============================================================
# 環境変数
# ============================================================
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_NAME = os.getenv("DB_NAME", "factory_production_db")
DB_USER = os.getenv("DB_USER", "factory_user")
DB_PASSWORD = os.getenv("DB_PASSWORD", "factory_password")

CORS_ORIGINS = [o for o in (origin.strip() for origin in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")) if o]
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "gemma2:2b")
DB_TZ = os.getenv("DB_TZ", "Asia/Tokyo")

# ============================================================
# マスタ名キャッシュ（DBから動的取得、TTL付き）
# マスタのSource of TruthはDB。ハードコードせず、起動後は
# MASTER_CACHE_TTL_SECONDS ごとにDBから再取得してプロンプトへ反映する。
# ============================================================
MASTER_CACHE_TTL_SECONDS = int(os.getenv("MASTER_CACHE_TTL_SECONDS", "300"))
_master_cache = {"ts": 0.0, "names": None}


def _fetch_master_names():
    """DBから設備・工程・不良原因のマスタ名を取得する。"""
    with get_db_connection() as conn:
        cur = conn.cursor(cursor_factory=DictCursor)
        try:
            cur.execute(
                "SELECT equipment_name FROM m_equipments ORDER BY equipment_id;"
            )
            equipments = [row["equipment_name"] for row in cur.fetchall()]
            cur.execute(
                "SELECT process_name FROM m_processes ORDER BY process_id;"
            )
            processes = [row["process_name"] for row in cur.fetchall()]
            cur.execute(
                "SELECT reason_name FROM m_defect_reasons ORDER BY reason_id;"
            )
            defect_reasons = [row["reason_name"] for row in cur.fetchall()]
        finally:
            cur.close()
    return equipments, processes, defect_reasons


def get_master_names():
    """マスタ名をTTL付きキャッシュで返す。"""
    now = time.monotonic()
    if (
        _master_cache["names"] is None
        or (now - _master_cache["ts"]) >= MASTER_CACHE_TTL_SECONDS
    ):
        _master_cache["names"] = _fetch_master_names()
        _master_cache["ts"] = now
    return _master_cache["names"]

# ============================================================
# タイムゾーン（環境変数から取得、デフォルト: Asia/Tokyo = UTC+9）
try:
    db_tz = zoneinfo.ZoneInfo(DB_TZ)
except Exception:
    db_tz = zoneinfo.ZoneInfo("Asia/Tokyo")

# Ollamaクライアント（モジュールレベルのシングルトン）
ollama_client = ollama.Client(host=OLLAMA_BASE_URL)

# ============================================================
# DBコネクションプール
# ============================================================
_db_pool = None

def get_db_pool():
    """コネクションプールのシングルトンを取得・生成"""
    global _db_pool
    if _db_pool is None:
        _db_pool = pool.ThreadedConnectionPool(
            minconn=1,
            maxconn=10,
            host=DB_HOST,
            port=DB_PORT,
            dbname=DB_NAME,
            user=DB_USER,
            password=DB_PASSWORD,
        )
    return _db_pool

def close_db_pool():
    """コネクションプールをクローズ"""
    global _db_pool
    if _db_pool is not None:
        _db_pool.closeall()
        _db_pool = None

@contextmanager
def get_db_connection():
    """コネクションプールから接続を取得するコンテキストマネージャー。
    取得時に生存確認（SELECT 1）を行い、切断済みの場合は再接続を1回試行する。
    正常終了時はコミット、例外時はロールバック、終了時にプールへ返却。"""
    db_pool = get_db_pool()
    conn = None
    for attempt in range(2):
        try:
            conn = db_pool.getconn()
            cur = conn.cursor()
            cur.execute("SELECT 1")
            cur.close()
            break
        except (psycopg2.InterfaceError, psycopg2.OperationalError):
            if conn is not None:
                db_pool.putconn(conn, close=True)
                conn = None
            if attempt == 1:
                raise
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        db_pool.putconn(conn)

# ============================================================
# FastAPI app
# ============================================================
app = FastAPI(title="Factory Voice Input API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ProductionVoiceResult(BaseModel):
    equipmentName: str = Field(description="設備名")
    processName: str = Field(description="工程名")
    goodCount: int = Field(ge=0, le=2147483647, description="良品数")
    defectCount: int = Field(ge=0, le=2147483647, description="不良数")
    defectReason: Optional[str] = Field(default=None, description="不良原因。無い場合はnull")
    startTime: str = Field(description="開始時間（HH:MM形式）")
    endTime: str = Field(description="終了時間（HH:MM形式）")


def _parse_hhmm(value, fallback):
    """LLM出力の時間文字列を「HH:MM」に正規化する。

    - "09:00" → "09:00"（そのまま）
    - "0900" / "1730" → "09:00" / "17:30"（4桁のコロン欠落を補正）
    - "900" → "09:00"（3桁のコロン欠落を補正）
    - "" / None / 不正な値（"25:00", "2500", "abc"） → fallback
    """
    if not value:
        return fallback
    candidate = value
    if ":" not in value:
        if re.fullmatch(r"\d{3,4}", value):
            padded = value.zfill(4)
            candidate = f"{padded[:2]}:{padded[2:]}"
        else:
            return fallback
    try:
        datetime.strptime(candidate, "%H:%M")
    except ValueError:
        return fallback
    return candidate


def _normalize_name(value):
    """マスタ名の表記揺れを吸収する正規化。

    NFKC で全角を半角に・全角スペースを半角スペースに変換した後、
    前後の空白を除去し、内部の空白もすべて取り除く。
    """
    if not value:
        return value
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value).strip())


class VoiceRequest(BaseModel):
    text: str


@app.get("/health")
async def health_check():
    """ヘルスチェックエンドポイント"""
    result = {"status": "ok"}
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        result["database"] = "ok"
    except Exception as e:
        result["database"] = f"error: {e}"

    try:
        ollama_client.list()
        result["ollama"] = "ok"
    except Exception as e:
        result["ollama"] = f"error: {e}"

    return result


@app.post("/api/voice/analyze")
async def analyze_voice_input(request: VoiceRequest):
    if not request.text.strip():
        raise HTTPException(status_code=400, detail="音声テキストが空です。")

    current_time_str = datetime.now(db_tz).strftime("%H:%M")

    try:
        equipment_names, process_names, defect_reason_names = get_master_names()
    except Exception as e:
        logger.error("Master Fetch Error: %s", e)
        raise HTTPException(
            status_code=500, detail="データベースへの保存に失敗しました。"
        )

    try:
        response = ollama_client.chat(
            model=OLLAMA_MODEL,
            messages=[{
                "role": "user",
                "content": (
                    "あなたは工場の生産実績を記録するアシスタントです。\n"
                    "音声テキストと現在時刻から項目を抽出し、"
                    "指定フォーマットで出力してください。\n\n"
                    "【最重要・時間ルール】\n"
                    "- startTime と endTime は「HH:MM」24時間表記\n"
                    "- 「今終わりました」は現在時刻を適用\n"
                    "- startTime は endTime より前の時間に\n\n"
                    "【補足】言い直しがあった場合は最終値を優先\n\n"
                    "【設備名・工程名・不良原因の出力ルール】\n"
                    "- 以下のマスタ名から選択して出力すること\n"
                    "- 出力フォーマットはPydanticスキーマに従うこと\n\n"
                    "■ 設備名マスタ:\n" +
                    "\n".join(f"  - {name}" for name in equipment_names) +
                    "\n\n■ 工程名マスタ:\n" +
                    "\n".join(f"  - {name}" for name in process_names) +
                    "\n\n■ 不良原因マスタ:\n" +
                    "\n".join(f"  - {name}" for name in defect_reason_names) +
                    "\n\n"
                    f"■ 現在時刻: {current_time_str}\n"
                    f"■ 音声テキスト: {request.text}"
                ),
            }],
            format=ProductionVoiceResult.model_json_schema(),
        )

        extracted_data = ProductionVoiceResult.model_validate_json(
            response["message"]["content"]
        )

    except ValidationError as e:
        if any(
            err["type"] in ("greater_than_equal", "less_than_equal")
            and err.get("loc", (None,))[0] in ("goodCount", "defectCount")
            for err in e.errors()
        ):
            logger.error("AI Output Validation Error: %s", e)
            raise HTTPException(
                status_code=400, detail="AIが抽出した数値が不正です。"
            )
        logger.error("AI Analysis Error: %s", e)
        raise HTTPException(status_code=500, detail="AIでのデータ抽出に失敗しました。")
    except Exception as e:
        logger.error("AI Analysis Error: %s", e)
        raise HTTPException(status_code=500, detail="AIでのデータ抽出に失敗しました。")

    logger.info("AI Parse Result: %s", extracted_data.model_dump_json(indent=2))

    try:
        with get_db_connection() as conn:
            with conn.cursor(cursor_factory=DictCursor) as cur:
                cur.execute(
                    "SELECT equipment_id, equipment_name FROM m_equipments "
                    "WHERE REPLACE(REPLACE(equipment_name, '　', ''), ' ', '') = %s;",
                    (_normalize_name(extracted_data.equipmentName),),
                )
                eq_rows = cur.fetchall()
                if len(eq_rows) == 0:
                    raise HTTPException(
                        status_code=400,
                        detail=f"設備 '{extracted_data.equipmentName}' がマスターに登録されていません。"
                    )
                if len(eq_rows) > 1:
                    matched = [r["equipment_name"] for r in eq_rows]
                    raise HTTPException(
                        status_code=400,
                        detail=f"設備 '{extracted_data.equipmentName}' が複数該当します: {', '.join(matched)}"
                    )
                equipment_id = eq_rows[0]["equipment_id"]

                cur.execute(
                    "SELECT process_id, process_name FROM m_processes "
                    "WHERE REPLACE(REPLACE(process_name, '　', ''), ' ', '') = %s;",
                    (_normalize_name(extracted_data.processName),),
                )
                proc_rows = cur.fetchall()
                if len(proc_rows) == 0:
                    raise HTTPException(
                        status_code=400,
                        detail=f"工程 '{extracted_data.processName}' がマスターに登録されていません。"
                    )
                if len(proc_rows) > 1:
                    matched = [r["process_name"] for r in proc_rows]
                    raise HTTPException(
                        status_code=400,
                        detail=f"工程 '{extracted_data.processName}' が複数該当します: {', '.join(matched)}"
                    )
                process_id = proc_rows[0]["process_id"]

                defect_reason_id = None
                if extracted_data.defectReason:
                    cur.execute(
                        "SELECT reason_id, reason_name FROM m_defect_reasons "
                        "WHERE REPLACE(REPLACE(reason_name, '　', ''), ' ', '') = %s;",
                        (_normalize_name(extracted_data.defectReason),),
                    )
                    def_rows = cur.fetchall()
                    if len(def_rows) == 0:
                        raise HTTPException(
                            status_code=400,
                            detail=f"不良原因 '{extracted_data.defectReason}' がマスターに登録されていません。"
                        )
                    if len(def_rows) > 1:
                        matched = [r["reason_name"] for r in def_rows]
                        raise HTTPException(
                            status_code=400,
                            detail=f"不良原因 '{extracted_data.defectReason}' が複数該当します: {', '.join(matched)}"
                        )
                    defect_reason_id = def_rows[0]["reason_id"]

                today_str = datetime.now(db_tz).strftime("%Y-%m-%d")

                start_time_str = _parse_hhmm(extracted_data.startTime, "00:00")
                end_time_str = _parse_hhmm(extracted_data.endTime, current_time_str)

                start_at_date_str = today_str
                end_at_date_str = today_str
                correction_crossed_midnight = False

                if start_time_str == end_time_str:
                    try:
                        start_time_str = (
                            datetime.strptime(end_time_str, "%H:%M")
                            - timedelta(hours=1)
                        ).strftime("%H:%M")
                        if start_time_str > end_time_str:
                            # 同時刻補正で0時を跨いだ場合: start=前日・end=本日（未来日付にしない）
                            correction_crossed_midnight = True
                            start_at_date_str = (
                                datetime.strptime(today_str, "%Y-%m-%d")
                                - timedelta(days=1)
                            ).strftime("%Y-%m-%d")
                    except Exception:
                        start_time_str = "09:00"

                # 夜勤シフトの時間逆転によるCHECK制約エラーの回避
                # startTime が endTime より大きい場合は日付またぎを判定する。
                # 日付またぎで12時間以内の逆転のみ実際の夜勤シフトとみなし、end_at の日付を翌日にする。
                # 12時間超の逆転はLLMの誤抽出とみなして400エラーにする。
                # （同時刻補正で前日扱い済みの場合はスキップ）
                if not correction_crossed_midnight:
                    try:
                        start_dt = datetime.strptime(start_time_str, "%H:%M")
                        end_dt = datetime.strptime(end_time_str, "%H:%M")
                        if start_dt > end_dt:
                            night_span_hours = (
                                (end_dt - start_dt).total_seconds() / 3600
                            ) + 24
                            if night_span_hours > 12:
                                raise HTTPException(
                                    status_code=400,
                                    detail="開始時間が終了時間より後のため保存できません。",
                                )
                            # 日付またぎの夜勤シフト：end_at の日付を翌日にする
                            today_dt = datetime.strptime(today_str, "%Y-%m-%d")
                            tomorrow_dt = today_dt + timedelta(days=1)
                            end_at_date_str = tomorrow_dt.strftime("%Y-%m-%d")
                    except HTTPException:
                        raise
                    except Exception:
                        pass

                # タイムゾーンを動的に取得
                tz_offset = datetime.now(db_tz).strftime("%z")
                tz_offset_str = f"{tz_offset[0]}{tz_offset[1:3]}:{tz_offset[3:5]}"

                start_at = f"{start_at_date_str} {start_time_str}:00{tz_offset_str}"
                end_at = f"{end_at_date_str} {end_time_str}:00{tz_offset_str}"
                logger.debug("SQL Insert - start_at: %s, end_at: %s", start_at, end_at)

                cur.execute(
                    """
                    INSERT INTO t_production_records
                    (equipment_id, process_id, good_count, defect_count,
                     defect_reason_id, start_at, end_at, raw_voice_text)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
                    """,
                    (
                        equipment_id,
                        process_id,
                        extracted_data.goodCount,
                        extracted_data.defectCount,
                        defect_reason_id,
                        start_at,
                        end_at,
                        request.text,
                    ),
                )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Database Error: %s", e)
        raise HTTPException(
            status_code=500, detail="データベースへの保存に失敗しました。"
        )

    return {"status": "success", "message": "実績を正常に自動登録しました。"}
