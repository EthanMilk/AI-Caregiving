ALTER TABLE ai_agent_voice_print
    ADD COLUMN voice_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN voice_state_version BIGINT NOT NULL DEFAULT 0;
