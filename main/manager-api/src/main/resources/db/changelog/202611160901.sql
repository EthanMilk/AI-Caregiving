-- Preserve all accounts, device rows and child history. Only current primary
-- assignments are exclusive; retired hardware remains available as history.
ALTER TABLE ai_device ADD COLUMN mac_identity VARCHAR(50)
  GENERATED ALWAYS AS (LOWER(REPLACE(REPLACE(REPLACE(TRIM(mac_address),':',''),'-',''),'.',''))) STORED,
  ADD UNIQUE INDEX uk_device_mac_identity(mac_identity);

CREATE TABLE ai_child_primary_device (
  child_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
  agent_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
  device_mac VARCHAR(17) CHARACTER SET ascii COLLATE ascii_bin NULL UNIQUE,
  generation BIGINT NOT NULL DEFAULT 1,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE ai_child_device_transfer (
  id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
  child_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  agent_id VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  old_mac VARCHAR(17) CHARACTER SET ascii COLLATE ascii_bin NULL,
  new_mac VARCHAR(17) CHARACTER SET ascii COLLATE ascii_bin NULL,
  expected_generation BIGINT NOT NULL,
  client_id VARCHAR(160) NOT NULL,
  public_key VARCHAR(130) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  credential_revision CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
  state VARCHAR(16) NOT NULL,
  actor_id BIGINT NOT NULL,
  expires_at DATETIME(3) NOT NULL,
  completed_at DATETIME(3) NULL,
  created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  pending_child VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin
    GENERATED ALWAYS AS (IF(state='PENDING',child_id,NULL)) STORED UNIQUE,
  pending_mac VARCHAR(17) CHARACTER SET ascii COLLATE ascii_bin
    GENERATED ALWAYS AS (IF(state='PENDING',new_mac,NULL)) STORED UNIQUE,
  INDEX child_transfer_history(child_id,created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- A conflicting pre-existing child binding fails the migration rather than
-- discarding a device or silently choosing one. Preflight checks run before deploy.
INSERT INTO ai_child_primary_device(child_id,agent_id,device_mac)
SELECT c.id,c.agent_id,LOWER(REPLACE(d.mac_address,'-',':'))
FROM ai_monitor_child c JOIN ai_agent a ON BINARY a.id=BINARY c.agent_id
LEFT JOIN ai_device d ON BINARY d.agent_id=BINARY c.agent_id
WHERE c.state<>'DELETED' AND c.agent_id IS NOT NULL;
