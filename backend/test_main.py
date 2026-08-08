"""
工場音声入力APIのテスト
- 正常系: 有効な音声入力 → 正常な解析・保存
- エラー系: 空テキスト, AI失敗, DB失敗
- 閾値境界: 同一時間, カラム欠落, 0件, 大規模数値, 未登録マスター
"""

import json
import pytest
import psycopg2
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock
from conftest import _make_mock_db, _make_mock_conn_with_defaults
import main

# ============================================================
# 正常系 (Happy Path)
# ============================================================

class TestHappyPath:
    """有効な音声入力に対する正常系のテスト"""

    def test_正常系_基本的な音声入力(self, client, mock_db, sample_voice_text):
        """標準的な発話 → 200 + レコード插入"""
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
            [{"reason_id": "def_default", "reason_name": "ショート"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": sample_voice_text})

        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "success"
        assert "自動登録" in body["message"]
        # INSERTパラメータの検証
        insert_call = mock_cursor.execute.call_args
        assert insert_call is not None
        params = insert_call[0][1]  # execute(sql, params) のparams
        assert params[0] == "eq_default"  # equipment_id
        assert params[1] == "proc_default"  # process_id
        assert params[2] == 448  # good_count
        assert params[3] == 2  # defect_count
        assert params[4] == "def_default"  # defect_reason_id
        assert params[7] == sample_voice_text  # raw_voice_text

    def test_正常系_不良原因なし(self, client, mock_db, mock_ollama_client, sample_json_response_no_defect):
        """不良原因がnullの場合 → 200 + defect_reason_id=NULL"""
        mock_ollama_client.chat.return_value = {
            "message": {"content": json.dumps(sample_json_response_no_defect)}
        }
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "組立"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "組立完了。成形機No.01。良品100個。"})

        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "success"
        # INSERTパラメータの検証 - defect_reason_idがNoneであることを確認
        insert_call = mock_cursor.execute.call_args
        params = insert_call[0][1]
        assert params[4] is None  # defect_reason_id

    def test_正常系_言い直しを含む音声(self, client, mock_db, mock_ollama_client):
        """「あ、450、あ、448」のような言い直し → 最終値が反映される"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "検査",
            "goodCount": 448,
            "defectCount": 2,
            "defectReason": "バリ",
            "startTime": "08:00",
            "endTime": "12:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "検査"}],
            [{"reason_id": "def_default", "reason_name": "バリ"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={
                "text": "検査完了。成形機No.01。良品450個。あ、すいません、448個です。不良2個（バリ）。8時から12時。"
            })

        assert resp.status_code == 200

    def test_正常系_マスター未登録は400エラー(self, client, mock_db, mock_ollama_client):
        """設備・工程・不良原因がマスターに存在しない場合 → 400エラー"""
        response_data = {
            "equipmentName": "存在しない設備",
            "processName": "存在しない工程",
            "goodCount": 10,
            "defectCount": 0,
            "defectReason": "存在しない原因",
            "startTime": "09:00",
            "endTime": "10:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            # equipment lookup - not found
            [],
        ]

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 400
        assert "登録されていません" in resp.json()["detail"]


# ============================================================
# エラー系 (Error Cases)
# ============================================================

class TestErrorCases:
    """エラーケースのテスト"""

    def test_エラー系_空テキスト(self, client):
        """空文字列 → 400"""
        resp = client.post("/api/voice/analyze", json={"text": ""})
        assert resp.status_code == 400
        assert "空" in resp.json()["detail"]

    def test_エラー系_空白のみのテキスト(self, client):
        """空白のみの文字列 → 400"""
        resp = client.post("/api/voice/analyze", json={"text": "   "})
        assert resp.status_code == 400

    def test_エラー系_AI解析失敗(self, client, mock_ollama_client):
        """Ollamaが例外を返す → 500"""
        mock_ollama_client.chat.side_effect = Exception("Connection refused")

        resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 500
        assert "AI" in resp.json()["detail"]

    def test_エラー系_AIのJSONパース失敗(self, client, mock_ollama_client):
        """LLMが有効なJSONを返さない → 500"""
        mock_ollama_client.chat.return_value = {"message": {"content": "これはJSONではありません"}}

        resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 500
        assert "AI" in resp.json()["detail"]

    def test_エラー系_DB接続失敗(self):
        """DB接続で例外 → 500"""
        from fastapi.testclient import TestClient
        from main import app
        client = TestClient(app)

        with patch("main.get_db_connection", side_effect=Exception("Connection refused")):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 500
        assert "データベース" in resp.json()["detail"]


# ============================================================
# カウント値バリデーション (LLMが不正な数値を返した場合)
# ============================================================

class TestCountValidation:
    """LLMが不正なカウント値（負数・INT超過）を返した場合のバリデーション"""

    def test_境界_良品数が負数(self, client, mock_ollama_client):
        """LLMが負の良品数を返す → 400エラー（DB CHECK制約に丸投げしない）"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": -5,
            "defectCount": 2,
            "defectReason": "ショート",
            "startTime": "09:00",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}

        resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 400
        assert "数値" in resp.json()["detail"]

    def test_境界_不良数が負数(self, client, mock_ollama_client):
        """LLMが負の不良数を返す → 400エラー"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": -3,
            "defectReason": "キズ",
            "startTime": "09:00",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}

        resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 400
        assert "数値" in resp.json()["detail"]

    def test_境界_良品数がINT超過(self, client, mock_ollama_client):
        """LLMがINT上限を超える良品数を返す → 400エラー（DBのinteger out of rangeに丸投げしない）"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 2147483648,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "09:00",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}

        resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 400
        assert "数値" in resp.json()["detail"]


# ============================================================
# 時間処理 (タイムゾーン・夜勤シフト・時間逆転)
# ============================================================

class _FakeDatetime:
    """main.py の datetime 呼び出しを固定時刻で制御するモック。

    now()      → ホストローカル相当（EDT 19:00）
    now(db_tz) → DB_TZ(Asia/Tokyo) 変換後 2026-08-08 08:00
    """

    fixed = datetime(2026, 8, 7, 19, 0, tzinfo=timezone(timedelta(hours=-4)))

    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return cls.fixed
        return cls.fixed.astimezone(tz)

    @classmethod
    def strptime(cls, s, fmt):
        return datetime.strptime(s, fmt)


class TestTimeHandling:
    """タイムゾーン・夜勤シフト・時間逆転のテスト"""

    def _response_data(self, **overrides):
        data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "09:00",
            "endTime": "17:00",
        }
        data.update(overrides)
        return data

    def _find_insert_params(self, mock_cursor):
        insert_call = next(
            c for c in mock_cursor.execute.call_args_list if "INSERT INTO" in c.args[0]
        )
        return insert_call.args[1]

    def test_時間_コロン欠落のendTimeデフォルトはDB_TZ基準(self, client, mock_ollama_client, mock_db):
        """endTimeにコロンがない場合、デフォルトはDB_TZの現在時刻になる（ホストTZではない）"""
        mock_ollama_client.chat.return_value = {
            "message": {"content": json.dumps(self._response_data(startTime="07:00", endTime=""))}
        }
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn), patch("main.datetime", _FakeDatetime):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200
        assert self._find_insert_params(mock_cursor)[6] == "2026-08-08 08:00:00+09:00"

    def test_時間_夜勤シフトは翌日扱い(self, client, mock_ollama_client, mock_db):
        """23時→2時の夜勤 → 200 + end_at が翌日になる"""
        mock_ollama_client.chat.return_value = {
            "message": {"content": json.dumps(self._response_data(startTime="23:00", endTime="02:00"))}
        }
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn), patch("main.datetime", _FakeDatetime):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200
        params = self._find_insert_params(mock_cursor)
        assert params[5] == "2026-08-08 23:00:00+09:00"
        assert params[6] == "2026-08-09 02:00:00+09:00"

    def test_時間_誤抽出の時間逆転は400(self, client, mock_ollama_client, mock_db):
        """15時→9時など夜勤らしからぬ時間逆転は誤抽出として400（未来日付を黙って永続化しない）"""
        mock_ollama_client.chat.return_value = {
            "message": {"content": json.dumps(self._response_data(startTime="15:00", endTime="09:00"))}
        }
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn), patch("main.datetime", _FakeDatetime):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 400
        assert "開始時間" in resp.json()["detail"]

    def test_時間_夜勤シフト12時間ちょうどは許容(self, client, mock_ollama_client, mock_db):
        """18時→6時（ちょうど12時間の夜勤）→ 200"""
        mock_ollama_client.chat.return_value = {
            "message": {"content": json.dumps(self._response_data(startTime="18:00", endTime="06:00"))}
        }
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn), patch("main.datetime", _FakeDatetime):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200
        assert self._find_insert_params(mock_cursor)[6] == "2026-08-09 06:00:00+09:00"

    def test_時間_12時間超の時間逆転は400(self, client, mock_ollama_client, mock_db):
        """17時→6時（13時間の逆転）→ 400"""
        mock_ollama_client.chat.return_value = {
            "message": {"content": json.dumps(self._response_data(startTime="17:00", endTime="06:00"))}
        }
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn), patch("main.datetime", _FakeDatetime):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 400
        assert "開始時間" in resp.json()["detail"]

    def test_時間_同時刻補正の0時跨ぎは前日扱い(self, client, mock_ollama_client, mock_db):
        """start==end=='00:00' → 自動補正でstart=前日23:00・end=本日00:00（未来日付にならない）"""
        mock_ollama_client.chat.return_value = {
            "message": {"content": json.dumps(self._response_data(startTime="00:00", endTime="00:00"))}
        }
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn), patch("main.datetime", _FakeDatetime):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200
        params = self._find_insert_params(mock_cursor)
        assert params[5] == "2026-08-07 23:00:00+09:00"
        assert params[6] == "2026-08-08 00:00:00+09:00"

    def test_時間_同時刻補正は同日を維持(self, client, mock_ollama_client, mock_db):
        """start==end=='10:00'（0時跨ぎなし）→ start=本日09:00・end=本日10:00"""
        mock_ollama_client.chat.return_value = {
            "message": {"content": json.dumps(self._response_data(startTime="10:00", endTime="10:00"))}
        }
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn), patch("main.datetime", _FakeDatetime):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200
        params = self._find_insert_params(mock_cursor)
        assert params[5] == "2026-08-08 09:00:00+09:00"
        assert params[6] == "2026-08-08 10:00:00+09:00"

    def test_時間_コロン欠落は自動フォーマット補正(self, client, mock_ollama_client, mock_db):
        """startTime='0900' / endTime='1730' → 自動で '09:00' / '17:30' に補正される"""
        mock_ollama_client.chat.return_value = {
            "message": {"content": json.dumps(self._response_data(startTime="0900", endTime="1730"))}
        }
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn), patch("main.datetime", _FakeDatetime):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200
        params = self._find_insert_params(mock_cursor)
        assert params[5] == "2026-08-08 09:00:00+09:00"
        assert params[6] == "2026-08-08 17:30:00+09:00"

    def test_時間_3桁のコロン欠落も補正(self, client, mock_ollama_client, mock_db):
        """startTime='900'（3桁）→ '09:00' に補正される"""
        mock_ollama_client.chat.return_value = {
            "message": {"content": json.dumps(self._response_data(startTime="900", endTime="1700"))}
        }
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn), patch("main.datetime", _FakeDatetime):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200
        assert self._find_insert_params(mock_cursor)[5] == "2026-08-08 09:00:00+09:00"


# ============================================================
# 時間文字列パース (コロン欠落・不正値フォールバック)
# ============================================================

class TestTimeParsing:
    """_parse_hhmm ヘルパーの単体テスト"""

    def test_コロンありの時刻はそのまま(self):
        from main import _parse_hhmm
        assert _parse_hhmm("09:00", "00:00") == "09:00"
        assert _parse_hhmm("17:30", "00:00") == "17:30"

    def test_4桁のコロン欠落を補正(self):
        from main import _parse_hhmm
        assert _parse_hhmm("0900", "00:00") == "09:00"
        assert _parse_hhmm("1730", "00:00") == "17:30"

    def test_3桁のコロン欠落を補正(self):
        from main import _parse_hhmm
        assert _parse_hhmm("900", "00:00") == "09:00"
        assert _parse_hhmm("930", "00:00") == "09:30"

    def test_空文字はフォールバック(self):
        from main import _parse_hhmm
        assert _parse_hhmm("", "00:00") == "00:00"
        assert _parse_hhmm(None, "08:00") == "08:00"

    def test_不正な値はフォールバック(self):
        from main import _parse_hhmm
        assert _parse_hhmm("25:00", "00:00") == "00:00"
        assert _parse_hhmm("2500", "00:00") == "00:00"
        assert _parse_hhmm("abc", "00:00") == "00:00"
        assert _parse_hhmm("9:99", "00:00") == "00:00"


class TestBoundaryCases:
    """境界値・エッジケースのテスト"""

    def test_境界_開始終了時間が同一の場合(self, client, mock_ollama_client):
        """startTime == endTime の場合 → startTime が endTime - 1時間になる"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "10:00",
            "endTime": "10:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, _ = _make_mock_conn_with_defaults()

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200

    def test_境界_時間のコロン欠落(self, client, mock_ollama_client):
        """startTime/endTime にコロンがない → デフォルト値になる"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "0900",
            "endTime": "1700",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, _ = _make_mock_conn_with_defaults()

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200

    def test_境界_良品数0(self, client, mock_ollama_client):
        """goodCount = 0 → 正常に保存される"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 0,
            "defectCount": 5,
            "defectReason": "キズ",
            "startTime": "09:00",
            "endTime": "10:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, mock_cursor = _make_mock_conn_with_defaults()
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
            [{"reason_id": "def_default", "reason_name": "キズ"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200

    def test_境界_不良数0(self, client, mock_ollama_client):
        """defectCount = 0 → 正常に保存される"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 500,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "09:00",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, _ = _make_mock_conn_with_defaults()

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200

    def test_境界_ゼロゼロ(self, client, mock_ollama_client):
        """goodCount=0 かつ defectCount=0 → 正常に保存される"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 0,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "09:00",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, _ = _make_mock_conn_with_defaults()

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200

    def test_境界_大規模数値(self, client, mock_ollama_client):
        """非常に大きな数値 → 正常に保存される"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 999999,
            "defectCount": 999999,
            "defectReason": "キズ",
            "startTime": "00:00",
            "endTime": "23:59",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, mock_cursor = _make_mock_conn_with_defaults()
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
            [{"reason_id": "def_default", "reason_name": "キズ"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200

    def test_境界_午夜の時間(self, client, mock_ollama_client):
        """startTime=00:00, endTime=23:59 → 正常に保存される"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 1,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "00:00",
            "endTime": "23:59",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, _ = _make_mock_conn_with_defaults()

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200

    def test_境界_日付またぎ(self, client, mock_ollama_client):
        """startTime=23:00, endTime=01:00 → end_at の日付が翌日になる"""
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 10,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "23:00",
            "endTime": "01:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, mock_cursor = _make_mock_conn_with_defaults()

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200
        insert_call = mock_cursor.execute.call_args
        params = insert_call[0][1]
        start_at: str = params[5]
        end_at: str = params[6]
        # end_at の日付部分が start_at より1日後であることを確認（JST基準）
        today_jst = datetime.now(ZoneInfo("Asia/Tokyo")).date()
        tomorrow_str = (today_jst + timedelta(days=1)).strftime("%Y-%m-%d")
        assert end_at.startswith(tomorrow_str), f"end_at={end_at} は翌日({tomorrow_str})で始まるべき"
        assert "23:00" in start_at

    def test_境界_設備名の完全一致(self, client, mock_ollama_client):
        """equipmentNameがマスターと完全一致 → 正常にマッチする"""
        response_data = {
            "equipmentName": "成形機No.03",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "09:00",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, mock_cursor = _make_mock_conn_with_defaults()
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_003", "equipment_name": "成形機No.03"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200

    def test_境界_設備名の複数一致(self, client, mock_ollama_client):
        """equipmentNameがマスターで複数該当 → 400エラー"""
        response_data = {
            "equipmentName": "成形機No.03",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "09:00",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, mock_cursor = _make_mock_conn_with_defaults()
        mock_cursor.fetchall.side_effect = [
            [
                {"equipment_id": "eq_003", "equipment_name": "成形機No.03"},
                {"equipment_id": "eq_003a", "equipment_name": "成形機No.03-A"},
            ],
        ]

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 400
        assert "複数" in resp.json()["detail"]

    def test_境界_設備名の未登録(self, client, mock_ollama_client):
        """equipmentNameがマスターに存在しない → 400エラー"""
        response_data = {
            "equipmentName": "存在しない設備",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "09:00",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, mock_cursor = _make_mock_conn_with_defaults()
        mock_cursor.fetchall.side_effect = [
            [],
        ]

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 400
        assert "登録されていません" in resp.json()["detail"]

    def test_境界_特殊文字を含むテキスト(self, client, mock_ollama_client):
        """絵文字・記号・改行を含むテキスト → 正常に保存される"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "09:00",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, _ = _make_mock_conn_with_defaults()
        text = "加工完了！成形機No.01。良品100個。\n改行あり\n🔧🔩"

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": text})

        assert resp.status_code == 200

    def test_境界_非常に長いテキスト(self, client, mock_ollama_client):
        """非常に長い音声テキスト → 正常に保存される"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "09:00",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, _ = _make_mock_conn_with_defaults()
        long_text = " ".join(["加工"] * 5000)

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": long_text})

        assert resp.status_code == 200

    def test_境界_endTimeのみの指定(self, client, mock_ollama_client):
        """endTimeのみが指定され、startTimeが空の場合 → startTime=00:00

        NOTE: LLMがstartTimeを空文字で返すのは稀だが、Pydanticスキーマが
        空文字列を許容するためこのケースをテストしている。
        実装上、\"\" の場合コロンが含まれないためデフォルト \"00:00\" になる。
        """
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, _ = _make_mock_conn_with_defaults()

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200

    def test_境界_両方コロン欠落(self, client, mock_ollama_client):
        """startTimeとendTimeの両方にコロンがない → 両方デフォルト"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "0900",
            "endTime": "1700",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, _ = _make_mock_conn_with_defaults()

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200


# ============================================================
# DBコネクションプール (接続生存確認・再接続)
# ============================================================

class TestDbConnectionPool:
    """get_db_connection のコネクション生存確認・再接続テスト"""

    def test_正常時はSELECT1で生存確認して接続を返す(self):
        mock_pool = MagicMock()
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_pool.getconn.return_value = mock_conn

        with patch("main.get_db_pool", return_value=mock_pool):
            with main.get_db_connection() as conn:
                assert conn is mock_conn

        mock_cursor.execute.assert_called_once_with("SELECT 1")
        mock_pool.putconn.assert_called_once_with(mock_conn)

    def test_切断済みコネクションは破棄して再接続する(self):
        mock_pool = MagicMock()
        dead_conn = MagicMock()
        dead_conn.cursor.return_value.execute.side_effect = psycopg2.InterfaceError("connection already closed")
        good_conn = MagicMock()
        good_conn.cursor.return_value = MagicMock()
        mock_pool.getconn.side_effect = [dead_conn, good_conn]

        with patch("main.get_db_pool", return_value=mock_pool):
            with main.get_db_connection() as conn:
                assert conn is good_conn

        # 死んだコネクションはclose付きで破棄、生存確認済みの接続はそのまま返却
        mock_pool.putconn.assert_any_call(dead_conn, close=True)
        mock_pool.putconn.assert_any_call(good_conn)

    def test_2回とも失敗ならOperationalErrorを送出(self):
        mock_pool = MagicMock()
        bad_conn = MagicMock()
        bad_conn.cursor.return_value.execute.side_effect = psycopg2.OperationalError("server closed the connection unexpectedly")
        mock_pool.getconn.side_effect = [bad_conn, bad_conn]

        with patch("main.get_db_pool", return_value=mock_pool):
            with pytest.raises(psycopg2.OperationalError):
                with main.get_db_connection():
                    pass


# ============================================================
# マスタ検索のロバスト性 (表記揺れ正規化)
# ============================================================

class TestMasterSearch:
    """マスタ名の表記揺れ（空白・全角半角）を吸収する正規化のテスト"""

    def test_正規化_前後と内部の空白を除去(self):
        from main import _normalize_name
        assert _normalize_name(" 成形機No.01 ") == "成形機No.01"
        assert _normalize_name("成形機 No.01") == "成形機No.01"
        assert _normalize_name("成形機　No.01") == "成形機No.01"

    def test_正規化_全角を半角へ(self):
        from main import _normalize_name
        assert _normalize_name("ＡＢＣ") == "ABC"
        assert _normalize_name("３号機") == "3号機"

    def test_正規化_空はそのまま(self):
        from main import _normalize_name
        assert _normalize_name("") == ""
        assert _normalize_name(None) is None

    def test_表記揺れ付き設備名で正規化SQLとパラメータを使う(self, client, mock_ollama_client, mock_db):
        """LLMが '成形機 No.01'（空白入り）を返しても正規化されてマッチする"""
        response_data = {
            "equipmentName": "成形機 No.01",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": 0,
            "defectReason": None,
            "startTime": "09:00",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200
        equipment_sql, equipment_params = mock_cursor.execute.call_args_list[0][0]
        assert "REPLACE" in equipment_sql
        assert equipment_params[0] == "成形機No.01"

    def test_表記揺れ付き不良原因も正規化される(self, client, mock_ollama_client, mock_db):
        """defectReason に全角スペース入りの表記 → 正規化されてマッチする"""
        response_data = {
            "equipmentName": "成形機No.01",
            "processName": "加工",
            "goodCount": 100,
            "defectCount": 2,
            "defectReason": "ショート ",
            "startTime": "09:00",
            "endTime": "17:00",
        }
        mock_ollama_client.chat.return_value = {"message": {"content": json.dumps(response_data)}}
        mock_conn, mock_cursor = mock_db
        mock_cursor.fetchall.side_effect = [
            [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
            [{"process_id": "proc_default", "process_name": "加工"}],
            [{"reason_id": "def_default", "reason_name": "ショート"}],
        ]

        with patch("main.get_db_connection", return_value=mock_conn):
            resp = client.post("/api/voice/analyze", json={"text": "テスト"})

        assert resp.status_code == 200
        defect_sql, defect_params = mock_cursor.execute.call_args_list[2][0]
        assert "REPLACE" in defect_sql
        assert defect_params[0] == "ショート"


# ============================================================
# マスタ名のDB動的取得・キャッシュ (二重定義の解消)
# ============================================================

class TestMasterNamesCache:
    """DBからのマスタ名動的取得とTTLキャッシュのテスト"""

    def test_fetchは3テーブルからマスタ名を取得(self):
        mock_conn = MagicMock()
        mock_cursor = MagicMock()
        mock_cursor.fetchall.side_effect = [
            [{"equipment_name": "成形機No.01"}, {"equipment_name": "成形機No.02"}],
            [{"process_name": "加工"}, {"process_name": "成形"}],
            [{"reason_name": "ショート"}],
        ]
        mock_conn.cursor.return_value = mock_cursor
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)

        with patch("main.get_db_connection", return_value=mock_conn):
            eqs, procs, reasons = main._fetch_master_names()

        assert eqs == ["成形機No.01", "成形機No.02"]
        assert procs == ["加工", "成形"]
        assert reasons == ["ショート"]
        sqls = [c[0][0] for c in mock_cursor.execute.call_args_list]
        assert "m_equipments" in sqls[0]
        assert "m_processes" in sqls[1]
        assert "m_defect_reasons" in sqls[2]

    def test_初回は取得し2回目はキャッシュを返す(self):
        with patch("main._fetch_master_names", return_value=(["A"], ["B"], ["C"])) as mock_fetch, \
             patch("main._master_cache", {"ts": 0.0, "names": None}):
            assert main.get_master_names() == (["A"], ["B"], ["C"])
            assert main.get_master_names() == (["A"], ["B"], ["C"])
        mock_fetch.assert_called_once()

    def test_TTL経過後は再取得(self):
        with patch("main._fetch_master_names", return_value=(["A"], ["B"], ["C"])) as mock_fetch, \
             patch("main._master_cache", {"ts": 0.0, "names": None}):
            main.get_master_names()
            main._master_cache["ts"] = -1000.0
            main.get_master_names()
        assert mock_fetch.call_count == 2
