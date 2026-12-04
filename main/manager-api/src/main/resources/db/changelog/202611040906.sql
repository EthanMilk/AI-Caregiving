ALTER TABLE ai_monitor_feedback ADD COLUMN session_id varchar(32) NULL,
 ADD CONSTRAINT fk_monitor_feedback_session FOREIGN KEY(session_id) REFERENCES ai_monitor_session(id) ON DELETE CASCADE;
UPDATE ai_monitor_feedback f JOIN ai_monitor_report r ON r.id=f.report_id AND r.child_id=f.child_id
 SET f.session_id=r.session_id,f.report_id=NULL;

CREATE TABLE ai_monitor_attention (
 id varchar(32) PRIMARY KEY,
 child_id varchar(32) NOT NULL,
 recipient_id bigint NOT NULL,
 age_stage varchar(20) NOT NULL,
 category varchar(16) NOT NULL,
 signal_day date NOT NULL,
 status varchar(16) NOT NULL DEFAULT 'OPEN',
 handled_at datetime(3) NULL,
 UNIQUE KEY monitor_attention_day(child_id,recipient_id,age_stage,category,signal_day),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE ai_monitor_attention_signal (
 attention_id varchar(32) NOT NULL,
 event_id varchar(64) NOT NULL PRIMARY KEY,
 explicit_signal tinyint NOT NULL,
 INDEX monitor_attention_evidence(attention_id),
 FOREIGN KEY(attention_id) REFERENCES ai_monitor_attention(id) ON DELETE CASCADE,
 FOREIGN KEY(event_id) REFERENCES ai_monitor_event(id) ON DELETE CASCADE
) DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
