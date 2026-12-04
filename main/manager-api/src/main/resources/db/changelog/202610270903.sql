ALTER TABLE ai_monitor_session
  ADD COLUMN notice_at DATETIME(3) NULL,
  ADD COLUMN notice_version INT NOT NULL DEFAULT 0;
