-- Dictionary study targets, immutable word exercises and explicitly observed learning events.
ALTER TABLE ai_edu_review ADD COLUMN target_json text NULL;
ALTER TABLE ai_edu_event ADD COLUMN detail_json text NULL;
ALTER TABLE ai_edu_event ADD COLUMN event_key varchar(64) NULL;
CREATE UNIQUE INDEX edu_event_dedup ON ai_edu_event(child_id,source,event_key);
CREATE TABLE ai_edu_word_lesson (
 id varchar(64) PRIMARY KEY,child_id varchar(32) NOT NULL,age_stage varchar(20) NOT NULL,
 target_key char(64) NOT NULL,target_json text NOT NULL,snapshot_json mediumtext NOT NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 UNIQUE KEY edu_word_target(child_id,age_stage,target_key),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
