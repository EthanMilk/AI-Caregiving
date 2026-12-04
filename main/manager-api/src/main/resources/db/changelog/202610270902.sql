CREATE TABLE IF NOT EXISTS ai_device_diagnostic_state (
  mac VARCHAR(64) NOT NULL PRIMARY KEY,
  connection_id VARCHAR(64) NOT NULL,
  started_at BIGINT NOT NULL,
  sequence_no BIGINT NOT NULL,
  state VARCHAR(24) NOT NULL,
  last_seen_at BIGINT NOT NULL,
  last_activity_at BIGINT NOT NULL,
  reason VARCHAR(40) NULL,
  received_at BIGINT NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE IF NOT EXISTS ai_device_diagnostic_event (
  id VARCHAR(64) NOT NULL PRIMARY KEY,
  mac VARCHAR(64) NOT NULL,
  connection_id VARCHAR(64) NOT NULL,
  kind VARCHAR(12) NOT NULL,
  occurred_at BIGINT NOT NULL,
  body_json JSON NOT NULL,
  INDEX idx_device_diagnostic_event_mac_time (mac, occurred_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
