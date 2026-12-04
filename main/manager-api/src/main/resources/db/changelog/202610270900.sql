-- Child accompaniment: separate consent, evidence and family-scoped data.
CREATE TABLE ai_monitor_family (
 id varchar(32) PRIMARY KEY, name varchar(80) NOT NULL, owner_id bigint NOT NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3)
);
CREATE TABLE ai_monitor_member (
 family_id varchar(32) NOT NULL, user_id bigint NOT NULL, role varchar(16) NOT NULL,
 joined_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), PRIMARY KEY(family_id,user_id),
 FOREIGN KEY(family_id) REFERENCES ai_monitor_family(id) ON DELETE CASCADE
);
CREATE TABLE ai_monitor_invite (
 token_hash varchar(64) PRIMARY KEY, family_id varchar(32) NOT NULL, role varchar(16) NOT NULL,
 expires_at datetime(3) NOT NULL, used_by bigint NULL,
 FOREIGN KEY(family_id) REFERENCES ai_monitor_family(id) ON DELETE CASCADE
);
CREATE TABLE ai_monitor_child (
 id varchar(32) PRIMARY KEY, family_id varchar(32) NOT NULL, nickname varchar(40) NOT NULL,
 birth_date date NOT NULL, agent_id varchar(32) NULL UNIQUE, state varchar(16) NOT NULL DEFAULT 'DRAFT',
 cloud_consent tinyint NOT NULL DEFAULT 0, share_evidence tinyint NOT NULL DEFAULT 0,
 retention_days int NOT NULL DEFAULT 30, safety_contact_id bigint NULL,
 policy_version int NOT NULL DEFAULT 1, active_plan_id varchar(32) NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 INDEX monitor_child_family(family_id),
 FOREIGN KEY(family_id) REFERENCES ai_monitor_family(id) ON DELETE CASCADE
);
CREATE TABLE ai_monitor_consent (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, actor_id bigint NOT NULL,
 action varchar(32) NOT NULL, scope_json text NOT NULL, policy_version varchar(32) NOT NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
);
CREATE TABLE ai_monitor_session (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, device_mac varchar(64) NOT NULL,
 external_id varchar(80) NOT NULL, assent tinyint NOT NULL DEFAULT 0, applied_version int NOT NULL DEFAULT 0,
 revision int NOT NULL DEFAULT 0, report_revision int NOT NULL DEFAULT 0,
 job_state varchar(16) NOT NULL DEFAULT 'IDLE', attempts int NOT NULL DEFAULT 0,
 available_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), lease_token varchar(32) NULL,
 error_code varchar(80) NULL, created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 UNIQUE(child_id,external_id), INDEX monitor_jobs(job_state,available_at),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
);
CREATE TABLE ai_monitor_event (
 id varchar(64) PRIMARY KEY, child_id varchar(32) NOT NULL, session_id varchar(32) NOT NULL,
 role varchar(16) NOT NULL, content text NOT NULL, correction text NULL,
 excluded tinyint NOT NULL DEFAULT 0, policy_version int NOT NULL,
 source varchar(32) NOT NULL DEFAULT 'DEVICE_CONFIRMED', created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 INDEX monitor_event_session(session_id,created_at),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE,
 FOREIGN KEY(session_id) REFERENCES ai_monitor_session(id) ON DELETE CASCADE
);
CREATE TABLE ai_monitor_report (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, session_id varchar(32) NOT NULL,
 source_revision int NOT NULL, model_id varchar(100) NOT NULL, body_json mediumtext NOT NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), UNIQUE(session_id,source_revision),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE,
 FOREIGN KEY(session_id) REFERENCES ai_monitor_session(id) ON DELETE CASCADE
);
CREATE TABLE ai_monitor_plan (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, goal varchar(40) NOT NULL,
 style varchar(24) NOT NULL, days int NOT NULL, status varchar(16) NOT NULL DEFAULT 'DRAFT',
 version int NULL, author_id bigint NOT NULL, published_at datetime(3) NULL, expires_at datetime(3) NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
);
CREATE TABLE ai_monitor_alert (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, event_id varchar(64) NOT NULL UNIQUE,
 recipient_id bigint NOT NULL, level varchar(16) NOT NULL, category varchar(32) NOT NULL,
 status varchar(16) NOT NULL DEFAULT 'UNREAD', note varchar(500) NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), read_at datetime(3) NULL,
 acknowledged_at datetime(3) NULL, acknowledged_by bigint NULL,
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE,
 FOREIGN KEY(event_id) REFERENCES ai_monitor_event(id) ON DELETE CASCADE
);
CREATE TABLE ai_monitor_feedback (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, report_id varchar(32) NULL,
 actor_id bigint NOT NULL, content varchar(1000) NOT NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE,
 FOREIGN KEY(report_id) REFERENCES ai_monitor_report(id) ON DELETE CASCADE
);
CREATE TABLE ai_monitor_audit (
 id varchar(32) PRIMARY KEY, family_id varchar(32) NOT NULL, actor_id bigint NULL,
 action varchar(40) NOT NULL, object_id varchar(64) NOT NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), INDEX monitor_audit_family(family_id,created_at),
 FOREIGN KEY(family_id) REFERENCES ai_monitor_family(id) ON DELETE CASCADE
);
