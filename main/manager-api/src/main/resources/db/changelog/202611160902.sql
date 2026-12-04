-- Concrete accompaniment plans, evidence-linked execution and period reviews.
ALTER TABLE ai_monitor_child ADD COLUMN sharing_version int NOT NULL DEFAULT 1;
ALTER TABLE ai_monitor_session ADD COLUMN sharing_notice_version int NOT NULL DEFAULT 0;
ALTER TABLE ai_monitor_plan
 ADD COLUMN spec_json mediumtext NULL,
 ADD COLUMN revision int NOT NULL DEFAULT 1,
 ADD COLUMN source_session_id varchar(32) NULL,
 ADD COLUMN source_revision int NULL,
 ADD COLUMN source_evidence_json mediumtext NULL,
 ADD COLUMN source_review_id varchar(32) NULL,
 ADD COLUMN review_day date NULL,
 ADD INDEX monitor_plan_review(status,review_day);

CREATE TABLE ai_monitor_plan_progress (
 plan_id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL,
 state varchar(16) NOT NULL DEFAULT 'READY', step_index int NOT NULL DEFAULT 0,
 invited_at datetime(3) NULL, invitation_event_id varchar(64) NULL, session_id varchar(32) NULL,
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 FOREIGN KEY(plan_id) REFERENCES ai_monitor_plan(id) ON DELETE CASCADE,
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE ai_monitor_plan_activity (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, plan_id varchar(32) NOT NULL,
 event_id varchar(64) NULL, kind varchar(32) NOT NULL, step_index int NOT NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 UNIQUE(plan_id,event_id,kind), INDEX monitor_activity_child(child_id,created_at),
 FOREIGN KEY(plan_id) REFERENCES ai_monitor_plan(id) ON DELETE CASCADE,
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE,
 FOREIGN KEY(event_id) REFERENCES ai_monitor_event(id) ON DELETE CASCADE
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE ai_monitor_delivery (
 event_id varchar(64) PRIMARY KEY, child_id varchar(32) NOT NULL,
 sentence_id varchar(64) NOT NULL, state varchar(24) NOT NULL DEFAULT 'GENERATED',
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 FOREIGN KEY(event_id) REFERENCES ai_monitor_event(id) ON DELETE CASCADE,
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE ai_monitor_review (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, plan_id varchar(32) NOT NULL,
 requested_by bigint NOT NULL, state varchar(16) NOT NULL DEFAULT 'PENDING',
 source_hash varchar(64) NULL, body_json mediumtext NULL, restricted_to bigint NULL,
 attempts int NOT NULL DEFAULT 0, lease_token varchar(32) NULL, error_code varchar(40) NULL,
 available_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), completed_at datetime(3) NULL,
 INDEX monitor_review_jobs(state,available_at), INDEX monitor_review_child(child_id,created_at),
 FOREIGN KEY(plan_id) REFERENCES ai_monitor_plan(id) ON DELETE CASCADE,
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE TABLE ai_monitor_notification (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, recipient_id bigint NOT NULL,
 source_type varchar(16) NOT NULL, source_id varchar(64) NOT NULL,
 level varchar(16) NOT NULL, state varchar(16) NOT NULL DEFAULT 'UNREAD',
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), read_at datetime(3) NULL,
 handled_at datetime(3) NULL, note varchar(500) NULL,
 UNIQUE(recipient_id,source_type,source_id), INDEX monitor_inbox(recipient_id,state,created_at),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
