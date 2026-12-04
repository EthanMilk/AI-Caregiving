-- Durable session rest/recovery; existing account, event and session times are retained.
CREATE TABLE IF NOT EXISTS ai_monitor_rest (
  id varchar(32) NOT NULL,
  session_id varchar(32) NOT NULL,
  child_id varchar(32) NOT NULL,
  device_mac varchar(64) NOT NULL,
  original_external_id varchar(80) NOT NULL,
  policy_version int NOT NULL,
  sharing_version int NOT NULL,
  state varchar(16) NOT NULL DEFAULT 'REQUIRED',
  notice_claimed tinyint NOT NULL DEFAULT 0,
  started_at datetime(3) NOT NULL,
  resumed_at datetime(3) DEFAULT NULL,
  resumed_session_id varchar(32) DEFAULT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uk_monitor_rest_session (session_id),
  KEY idx_monitor_rest_device_state (child_id,device_mac,state,started_at),
  CONSTRAINT fk_monitor_rest_child FOREIGN KEY (child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE,
  CONSTRAINT fk_monitor_rest_session FOREIGN KEY (session_id) REFERENCES ai_monitor_session(id) ON DELETE CASCADE,
  CONSTRAINT fk_monitor_rest_resumed FOREIGN KEY (resumed_session_id) REFERENCES ai_monitor_session(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
