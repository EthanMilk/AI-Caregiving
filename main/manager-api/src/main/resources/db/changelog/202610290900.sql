-- Learning is independent from psychological observation; family ownership is checked on every access.
CREATE TABLE ai_edu_profile (
 child_id varchar(32) PRIMARY KEY, grade int NOT NULL, semester varchar(8) NOT NULL DEFAULT '上',
 textbook varchar(100) NOT NULL DEFAULT '通用知识示范', enabled tinyint NOT NULL DEFAULT 0,
 cloud_consent tinyint NOT NULL DEFAULT 0, retention_days int NOT NULL DEFAULT 90,
 active_plan_id varchar(32) NULL, revision int NOT NULL DEFAULT 1,
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_edu_plan (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, title varchar(80) NOT NULL,
 lesson_ids text NOT NULL, minutes int NOT NULL, days int NOT NULL, status varchar(16) NOT NULL DEFAULT 'DRAFT',
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), published_at datetime(3) NULL,
 FOREIGN KEY(child_id) REFERENCES ai_edu_profile(child_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_edu_run (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, lesson_id varchar(64) NOT NULL, grade tinyint NOT NULL,
 device_mac varchar(64) NULL, cursor_index int NOT NULL DEFAULT 0, status varchar(16) NOT NULL DEFAULT 'ACTIVE',
 displayed_step int NOT NULL DEFAULT -1, created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), INDEX edu_run_child(child_id,updated_at),
 FOREIGN KEY(child_id) REFERENCES ai_edu_profile(child_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_edu_answer (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, run_id varchar(32) NOT NULL,
 step_index int NOT NULL, event_id varchar(64) NOT NULL, content varchar(1000) NOT NULL,
 source varchar(16) NOT NULL, rule_score int NULL, ai_score int NULL, ai_feedback varchar(1600) NULL,
 ai_status varchar(16) NOT NULL DEFAULT 'PENDING', ai_model varchar(100) NULL, attempts int NOT NULL DEFAULT 0,
 lease_id varchar(32) NULL, revision int NOT NULL DEFAULT 1, human_score int NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 UNIQUE(run_id,event_id), UNIQUE(run_id,step_index), INDEX edu_answer_jobs(ai_status,updated_at),
 FOREIGN KEY(child_id) REFERENCES ai_edu_profile(child_id) ON DELETE CASCADE,
 FOREIGN KEY(run_id) REFERENCES ai_edu_run(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_edu_review (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, item_type varchar(16) NOT NULL,
 item_key varchar(80) NOT NULL, title varchar(100) NOT NULL, due_at datetime(3) NOT NULL,
 interval_days int NOT NULL DEFAULT 1, status varchar(16) NOT NULL DEFAULT 'DUE',
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), UNIQUE(child_id,item_type,item_key),
 FOREIGN KEY(child_id) REFERENCES ai_edu_profile(child_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_edu_book (
 id varchar(32) PRIMARY KEY, family_id varchar(32) NOT NULL, title varchar(100) NOT NULL,
 author varchar(100) NOT NULL, body_json mediumtext NOT NULL, content_hash varchar(64) NOT NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 FOREIGN KEY(family_id) REFERENCES ai_monitor_family(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_edu_bookmark (
 child_id varchar(32) NOT NULL, book_id varchar(64) NOT NULL, paragraph_index int NOT NULL DEFAULT 0,
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), PRIMARY KEY(child_id,book_id),
 FOREIGN KEY(child_id) REFERENCES ai_edu_profile(child_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_edu_event (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, kind varchar(24) NOT NULL,
 item_id varchar(80) NOT NULL, source varchar(16) NOT NULL, actor_id bigint NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), INDEX edu_event_child(child_id,created_at),
 FOREIGN KEY(child_id) REFERENCES ai_edu_profile(child_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
