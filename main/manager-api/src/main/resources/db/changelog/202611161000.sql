-- Education v2: immutable teaching evidence and daily learning / review ownership.
ALTER TABLE ai_edu_run
 ADD COLUMN purpose varchar(16) NOT NULL DEFAULT 'PRACTICE',
 ADD COLUMN plan_id varchar(32) NULL,
 ADD COLUMN review_id varchar(32) NULL,
 ADD COLUMN task_id varchar(32) NULL,
 ADD COLUMN lesson_snapshot mediumtext NULL,
 ADD COLUMN lesson_version varchar(64) NULL,
 ADD COLUMN completed_at datetime(3) NULL,
 ADD INDEX edu_run_plan(plan_id,purpose,status),
 ADD INDEX edu_run_review(review_id,completed_at);
ALTER TABLE ai_edu_plan
 ADD COLUMN lesson_snapshots mediumtext NULL,
 ADD COLUMN daily_new_limit tinyint unsigned NOT NULL DEFAULT 2,
 ADD COLUMN daily_review_limit tinyint unsigned NOT NULL DEFAULT 3,
 ADD COLUMN include_reviews tinyint NOT NULL DEFAULT 1,
 ADD COLUMN workflow_version tinyint NOT NULL DEFAULT 1;
ALTER TABLE ai_edu_review
 ADD COLUMN schedule_revision int NOT NULL DEFAULT 1,
 ADD COLUMN last_run_id varchar(32) NULL,
 ADD COLUMN last_result_at datetime(3) NULL;
CREATE TABLE ai_edu_daily_task (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, age_stage varchar(20) NOT NULL,
 grade tinyint NOT NULL, study_day date NOT NULL, task_key varchar(64) NOT NULL,
 plan_id varchar(32) NULL, purpose varchar(16) NOT NULL, lesson_id varchar(64) NOT NULL,
 review_id varchar(32) NULL, review_revision int NULL, lesson_snapshot mediumtext NOT NULL,
 minutes tinyint NOT NULL, position_index int NOT NULL, run_id varchar(32) NULL,
 status varchar(24) NOT NULL DEFAULT 'READY', outcome varchar(24) NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 UNIQUE(child_id,age_stage,study_day,task_key), INDEX edu_task_day(child_id,age_stage,study_day),
 FOREIGN KEY(child_id) REFERENCES ai_edu_profile(child_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_edu_review_attempt (
 run_id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, review_id varchar(32) NOT NULL,
 base_interval int NOT NULL, evidence_version varchar(64) NULL, score int NULL,
 result varchar(24) NOT NULL DEFAULT 'WAITING', applied tinyint NOT NULL DEFAULT 0,
 completed_at datetime(3) NOT NULL, updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 FOREIGN KEY(run_id) REFERENCES ai_edu_run(id) ON DELETE CASCADE,
 FOREIGN KEY(child_id) REFERENCES ai_edu_profile(child_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_edu_answer_history (
 id varchar(32) PRIMARY KEY, answer_id varchar(32) NOT NULL, child_id varchar(32) NOT NULL,
 revision int NOT NULL, snapshot_json mediumtext NOT NULL, changed_by varchar(32) NOT NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), UNIQUE(answer_id,revision),
 FOREIGN KEY(answer_id) REFERENCES ai_edu_answer(id) ON DELETE CASCADE,
 FOREIGN KEY(child_id) REFERENCES ai_edu_profile(child_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_edu_teaching_event (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, run_id varchar(32) NOT NULL,
 step_index int NOT NULL, event_id varchar(64) NOT NULL, kind varchar(16) NOT NULL,
 request_text varchar(1000) NOT NULL, reply_text text NOT NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), UNIQUE(run_id,event_id),
 FOREIGN KEY(run_id) REFERENCES ai_edu_run(id) ON DELETE CASCADE,
 FOREIGN KEY(child_id) REFERENCES ai_edu_profile(child_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_edu_course (
 id varchar(64) PRIMARY KEY, child_id varchar(32) NOT NULL, age_stage varchar(20) NOT NULL,
 revision int NOT NULL DEFAULT 1, draft_json mediumtext NOT NULL, published_json mediumtext NULL,
 published_at datetime(3) NULL, created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), INDEX edu_course_child(child_id,age_stage),
 FOREIGN KEY(child_id) REFERENCES ai_edu_profile(child_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
