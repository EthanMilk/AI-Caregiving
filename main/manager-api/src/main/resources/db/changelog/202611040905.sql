ALTER TABLE ai_edu_bookmark
    ADD COLUMN revision bigint NOT NULL DEFAULT 0,
    ADD COLUMN last_operation_id varchar(36) NULL;

UPDATE ai_edu_bookmark b
LEFT JOIN ai_edu_reader_state s ON s.child_id=b.child_id AND s.age_stage=b.age_stage
SET b.revision=GREATEST(COALESCE(s.revision,0),1);
