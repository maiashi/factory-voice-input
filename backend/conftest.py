import pytest
from unittest.mock import patch, MagicMock

# ============================================================
# Ollamaモック（モジュールレベルのollama_clientをパッチ）
# ============================================================

@pytest.fixture(autouse=True)
def mock_ollama_client():
    """全テストでollama_clientのchat()をモック化。
    テストで上書きしたい場合は mock_ollama_client.chat.return_value = ..."""
    default_response = {
        "message": {
            "content": (
                '{"equipmentName":"成形機No.01","processName":"加工",'
                '"goodCount":448,"defectCount":2,"defectReason":"ショート",'
                '"startTime":"09:00","endTime":"17:00"}'
            )
        }
    }
    mock_client = MagicMock()
    mock_client.chat.return_value = default_response

    with patch("main.ollama_client", mock_client):
        yield mock_client


# ============================================================
# DBモック
# ============================================================

@pytest.fixture
def mock_db():
    """DB接続モックを生成。get_db_connectionをパッチする。
    テスト側で mock_cursor.fetchall.side_effect を設定する。"""
    mock_conn, mock_cursor = _make_mock_db()
    return mock_conn, mock_cursor


def _make_mock_db():
    """モックDB接続を生成（テスト共通のヘルパー）"""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_cursor.__enter__.return_value = mock_cursor
    mock_conn.cursor.return_value = mock_cursor
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    return mock_conn, mock_cursor


def _make_mock_cursor_with_defaults():
    """デフォルトのfetchall.side_effectを持つモックカーソルを生成"""
    mock_cursor = MagicMock()
    mock_cursor.__enter__.return_value = mock_cursor
    mock_cursor.fetchall.side_effect = [
        [{"equipment_id": "eq_default", "equipment_name": "成形機No.01"}],
        [{"process_id": "proc_default", "process_name": "加工"}],
        [{"reason_id": "def_default", "reason_name": "ショート"}],
    ]
    return mock_cursor


def _make_mock_conn_with_defaults(mock_cursor=None):
    """デフォルトのfetchall.side_effectを持つモックDB接続を生成"""
    if mock_cursor is None:
        mock_cursor = _make_mock_cursor_with_defaults()
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    return mock_conn, mock_cursor


# ============================================================
# FastAPI TestClient
# ============================================================

@pytest.fixture
def client():
    """FastAPI TestClient。
    マスタ名取得（main.get_master_names）をモック化し、DBアクセスなしで
    プロンプト組み立て・リクエスト処理をテストできるようにする。"""
    from fastapi.testclient import TestClient
    from main import app
    masters = (
        [
            "成形機No.01", "成形機No.02", "成形機No.03", "成形機No.03-A",
            "成形機No.04", "組立機A", "組立機B", "検査装置1", "検査装置2",
            "包装機1", "包装機2",
        ],
        ["成形", "加工", "組立", "検査", "包装", "洗浄"],
        ["ショート", "キズ", "バリ", "ヒケ", "変形", "寸法不良", "色ムラ", "ガタ"],
    )
    with patch("main.get_master_names", return_value=masters):
        yield TestClient(app)


# ============================================================
# サンプルデータ
# ============================================================

@pytest.fixture
def sample_voice_text():
    return "加工完了。成形機No.01。良品448個、不良2個（ショート）。朝9時から今終わり。"

@pytest.fixture
def sample_json_response_no_defect():
    return {
        "equipmentName": "成形機No.01",
        "processName": "組立",
        "goodCount": 100,
        "defectCount": 0,
        "defectReason": None,
        "startTime": "10:00",
        "endTime": "15:00",
    }
