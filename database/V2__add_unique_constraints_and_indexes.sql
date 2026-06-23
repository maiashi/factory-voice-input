-- V2: マスターテーブルにUNIQUE制約とインデックスを追加

-- 1. マスター名にUNIQUE制約を追加（重複防止）
ALTER TABLE m_equipments ADD CONSTRAINT uq_m_equipments_name UNIQUE (equipment_name);
ALTER TABLE m_processes ADD CONSTRAINT uq_m_processes_name UNIQUE (process_name);
ALTER TABLE m_defect_reasons ADD CONSTRAINT uq_m_defect_reasons_name UNIQUE (reason_name);

-- 2. 外部キーカラムにインデックスを追加（結合・検索の高速化）
CREATE INDEX idx_t_production_records_equipment_id ON t_production_records (equipment_id);
CREATE INDEX idx_t_production_records_process_id ON t_production_records (process_id);
CREATE INDEX idx_t_production_records_defect_reason_id ON t_production_records (defect_reason_id);

-- 3. 時間範囲検索用インデックス
CREATE INDEX idx_t_production_records_start_at ON t_production_records (start_at);
CREATE INDEX idx_t_production_records_end_at ON t_production_records (end_at);
