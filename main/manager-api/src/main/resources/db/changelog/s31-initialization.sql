CREATE TABLE ai_s31_initialization (
    device_id VARCHAR(32) NOT NULL PRIMARY KEY,
    agent_id VARCHAR(32) NOT NULL,
    owner_id BIGINT NOT NULL,
    child_id VARCHAR(32) NOT NULL,
    credential_revision CHAR(64) NOT NULL,
    pet_name VARCHAR(64) NOT NULL,
    state VARCHAR(16) NOT NULL,
    attempt_id CHAR(32) NULL,
    speaker_id CHAR(32) NULL,
    expires_at DATETIME(3) NULL,
    similarity DECIMAL(8,7) NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
