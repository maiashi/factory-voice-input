-- 1. 設備マスターテーブル（成形機などを管理）
CREATE TABLE IF NOT EXISTS m_equipments (
    equipment_id VARCHAR(20) PRIMARY KEY, -- 'EQ-03' などのコード値
    equipment_name VARCHAR(50) NOT NULL, -- '成形機No.03'
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL
);

-- 2. 工程マスターテーブル（加工などを管理）
CREATE TABLE IF NOT EXISTS m_processes (
    process_id VARCHAR(20) PRIMARY KEY,   -- 'PROC-01' などのコード値
    process_name VARCHAR(50) NOT NULL,   -- '加工'
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL
);

-- 3. 不良原因マスターテーブル（ショートなどを管理）
CREATE TABLE IF NOT EXISTS m_defect_reasons (
    reason_id VARCHAR(20) PRIMARY KEY,    -- 'DEF-01' などのコード値
    reason_name VARCHAR(50) NOT NULL,    -- 'ショート'
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL
);

-- 4. 生産実績トランザクションテーブル（音声から抽出したデータの保存先）
CREATE TABLE IF NOT EXISTS t_production_records (
    record_id BIGSERIAL PRIMARY KEY,                    -- 自動採番ID
    
    -- マスター連携用の外部キー（Python側でSQLを組み立てて結合・逆引きする対象）
    equipment_id VARCHAR(20) REFERENCES m_equipments(equipment_id),
    process_id VARCHAR(20) REFERENCES m_processes(process_id),
    
    -- 生産数量データ（マイナス値の入力を防ぐCHECK制約）
    good_count INT NOT NULL DEFAULT 0 CHECK (good_count >= 0),   -- 良品数（448個）
    defect_count INT NOT NULL DEFAULT 0 CHECK (defect_count >= 0), -- 不良数（2個）
    
    -- 不良原因の紐付け
    defect_reason_id VARCHAR(20) REFERENCES m_defect_reasons(reason_id),
    
    -- 時間データ（タイムゾーン付きタイムスタンプ。本日日付＋音声内の時間をPythonでマージして登録）
    start_at TIMESTAMP WITH TIME ZONE NOT NULL, -- 開始時間
    end_at TIMESTAMP WITH TIME ZONE NOT NULL,   -- 終了時間
    
    -- メタデータ（監査・ハルシネーション確認用の証跡）
    raw_voice_text TEXT NOT NULL,                -- 音声書き起こしの生テキスト
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP NOT NULL,
    
    -- データ整合性チェック：開始時間が終了時間より前であることを保証
    CONSTRAINT check_work_time CHECK (start_at < end_at)
);

-- 5. 初期マスターデータの投入 (デモ・動作検証用)
INSERT INTO m_equipments (equipment_id, equipment_name) VALUES 
('EQ-01', '成形機No.01'),
('EQ-02', '成形機No.02'),
('EQ-03', '成形機No.03'),
('EQ-03A', '成形機No.03-A'),
('EQ-04', '成形機No.04'),
('EQ-05', '組立機A'),
('EQ-06', '組立機B'),
('EQ-07', '検査装置1'),
('EQ-08', '検査装置2'),
('EQ-09', '包装機1'),
('EQ-10', '包装機2');

INSERT INTO m_processes (process_id, process_name) VALUES 
('PROC-01', '成形'),
('PROC-02', '加工'),
('PROC-03', '組立'),
('PROC-04', '検査'),
('PROC-05', '包装'),
('PROC-06', '洗浄');

INSERT INTO m_defect_reasons (reason_id, reason_name) VALUES 
('DEF-01', 'ショート'),
('DEF-02', 'キズ'),
('DEF-03', 'バリ'),
('DEF-04', 'ヒケ'),
('DEF-05', '変形'),
('DEF-06', '寸法不良'),
('DEF-07', '色ムラ'),
('DEF-08', 'ガタ');

