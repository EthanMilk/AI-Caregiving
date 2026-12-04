CREATE TABLE ai_s31_first_setup (
    device_id VARCHAR(32) NOT NULL PRIMARY KEY,
    agent_id VARCHAR(32) NOT NULL,
    owner_id BIGINT NOT NULL,
    credential_revision CHAR(64) NOT NULL,
    device_name VARCHAR(64) NOT NULL,
    confirmed_at DATETIME(3) NULL,
    approved_until DATETIME(3) NULL,
    attempt_id CHAR(32) NULL,
    attempt_until DATETIME(3) NULL,
    processing BOOLEAN NOT NULL DEFAULT FALSE,
    speaker_id CHAR(32) NULL,
    enrolled_at DATETIME(3) NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
