-- MySQL commits each DDL separately. If a previous run stopped between the two
-- statements, accept the exact column left by that run and finish the table.
SET @monitor_calendar_column_ddl = IF(EXISTS (
    SELECT 1 FROM information_schema.columns WHERE table_schema=DATABASE()
      AND table_name='ai_monitor_session' AND column_name='calendar_revision'
      AND data_type='int' AND column_type NOT LIKE '%unsigned%' AND is_nullable='NO' AND column_default='-1'
), 'SELECT 1', 'ALTER TABLE ai_monitor_session ADD COLUMN calendar_revision int NOT NULL DEFAULT -1');
PREPARE monitor_calendar_add_column FROM @monitor_calendar_column_ddl;
EXECUTE monitor_calendar_add_column;
DEALLOCATE PREPARE monitor_calendar_add_column;

-- One contribution to both calendar reports. Correcting or erasing the source
-- invalidates the contribution; no second copy of the transcript is retained.
CREATE TABLE IF NOT EXISTS ai_monitor_calendar_segment (
  session_id varchar(32) NOT NULL,
  report_day date NOT NULL,
  report_month date NOT NULL,
  child_id varchar(32) NOT NULL,
  source_revision int NOT NULL,
  event_id varchar(64) NOT NULL,
  occurred_at datetime(3) NOT NULL,
  grade varchar(8) NOT NULL,
  scene varchar(24) NOT NULL,
  PRIMARY KEY (session_id,report_day),
  INDEX monitor_calendar_day (child_id,report_day),
  INDEX monitor_calendar_month (child_id,report_month),
  FOREIGN KEY (session_id) REFERENCES ai_monitor_session(id) ON DELETE CASCADE,
  FOREIGN KEY (event_id) REFERENCES ai_monitor_event(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
