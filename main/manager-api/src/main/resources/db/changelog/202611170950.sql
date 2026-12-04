-- Durable knowledge preparation only. No existing account, food or lesson rows are replaced.
CREATE TABLE IF NOT EXISTS ai_pet_knowledge_job (
  id varchar(32) NOT NULL,
  child_id varchar(32) NOT NULL,
  event_id varchar(64) NOT NULL,
  feed_id varchar(32) DEFAULT NULL,
  device_mac varchar(64) NOT NULL,
  policy_version varchar(160) NOT NULL,
  game_token varchar(64) NOT NULL,
  status varchar(16) NOT NULL DEFAULT 'PREPARING',
  reason varchar(48) NOT NULL DEFAULT 'PREPARING',
  retryable tinyint NOT NULL DEFAULT 0,
  attempts int NOT NULL DEFAULT 0,
  lease_id varchar(32) DEFAULT NULL,
  challenge_id varchar(32) DEFAULT NULL,
  created_at timestamp(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  updated_at timestamp(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (id),
  UNIQUE KEY uk_pet_knowledge_event (child_id,event_id),
  UNIQUE KEY uk_pet_knowledge_feed (feed_id),
  KEY idx_pet_knowledge_child_time (child_id,updated_at),
  CONSTRAINT fk_pet_knowledge_child FOREIGN KEY (child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE,
  CONSTRAINT fk_pet_knowledge_feed FOREIGN KEY (feed_id) REFERENCES ai_pet_feed(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
