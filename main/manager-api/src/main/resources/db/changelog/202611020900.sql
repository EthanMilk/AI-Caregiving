-- Immutable age-stage attribution. Viewing history never changes a device policy.

CREATE TABLE ai_child_age_stage (
 child_id varchar(32) NOT NULL, stage_key varchar(20) NOT NULL, note varchar(1000) NOT NULL DEFAULT '',
 revision int NOT NULL DEFAULT 1, updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 PRIMARY KEY(child_id,stage_key), FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE ai_monitor_session ADD COLUMN age_stage varchar(20) NOT NULL DEFAULT 'UNCLASSIFIED';

UPDATE ai_monitor_session t JOIN ai_monitor_child c ON c.id=t.child_id SET t.age_stage=CASE WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 3 AND 5 THEN '3-5' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 6 AND 9 THEN '6-9' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 10 AND 13 THEN '10-13' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 14 AND 17 THEN '14-17' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 18 AND 20 THEN '18-20' ELSE 'UNCLASSIFIED' END;

CREATE INDEX ai_monitor_session_stage ON ai_monitor_session(child_id,age_stage,created_at);

ALTER TABLE ai_monitor_plan ADD COLUMN age_stage varchar(20) NOT NULL DEFAULT 'UNCLASSIFIED';

UPDATE ai_monitor_plan t JOIN ai_monitor_child c ON c.id=t.child_id SET t.age_stage=CASE WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 3 AND 5 THEN '3-5' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 6 AND 9 THEN '6-9' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 10 AND 13 THEN '10-13' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 14 AND 17 THEN '14-17' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 18 AND 20 THEN '18-20' ELSE 'UNCLASSIFIED' END;

CREATE INDEX ai_monitor_plan_stage ON ai_monitor_plan(child_id,age_stage,created_at);

ALTER TABLE ai_monitor_feedback ADD COLUMN age_stage varchar(20) NOT NULL DEFAULT 'UNCLASSIFIED';

UPDATE ai_monitor_feedback t JOIN ai_monitor_child c ON c.id=t.child_id SET t.age_stage=CASE WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 3 AND 5 THEN '3-5' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 6 AND 9 THEN '6-9' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 10 AND 13 THEN '10-13' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 14 AND 17 THEN '14-17' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 18 AND 20 THEN '18-20' ELSE 'UNCLASSIFIED' END;

CREATE INDEX ai_monitor_feedback_stage ON ai_monitor_feedback(child_id,age_stage,created_at);

ALTER TABLE ai_edu_plan ADD COLUMN age_stage varchar(20) NOT NULL DEFAULT 'UNCLASSIFIED';

UPDATE ai_edu_plan t JOIN ai_monitor_child c ON c.id=t.child_id SET t.age_stage=CASE WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 3 AND 5 THEN '3-5' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 6 AND 9 THEN '6-9' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 10 AND 13 THEN '10-13' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 14 AND 17 THEN '14-17' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 18 AND 20 THEN '18-20' ELSE 'UNCLASSIFIED' END;

CREATE INDEX ai_edu_plan_stage ON ai_edu_plan(child_id,age_stage,created_at);

ALTER TABLE ai_edu_run ADD COLUMN age_stage varchar(20) NOT NULL DEFAULT 'UNCLASSIFIED';

UPDATE ai_edu_run t JOIN ai_monitor_child c ON c.id=t.child_id SET t.age_stage=CASE WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 3 AND 5 THEN '3-5' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 6 AND 9 THEN '6-9' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 10 AND 13 THEN '10-13' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 14 AND 17 THEN '14-17' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 18 AND 20 THEN '18-20' ELSE 'UNCLASSIFIED' END;

CREATE INDEX ai_edu_run_stage ON ai_edu_run(child_id,age_stage,created_at);

ALTER TABLE ai_edu_event ADD COLUMN age_stage varchar(20) NOT NULL DEFAULT 'UNCLASSIFIED';

UPDATE ai_edu_event t JOIN ai_monitor_child c ON c.id=t.child_id SET t.age_stage=CASE WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 3 AND 5 THEN '3-5' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 6 AND 9 THEN '6-9' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 10 AND 13 THEN '10-13' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 14 AND 17 THEN '14-17' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.created_at)) BETWEEN 18 AND 20 THEN '18-20' ELSE 'UNCLASSIFIED' END;

CREATE INDEX ai_edu_event_stage ON ai_edu_event(child_id,age_stage,created_at);

ALTER TABLE ai_edu_review ADD COLUMN age_stage varchar(20) NOT NULL DEFAULT 'UNCLASSIFIED';

UPDATE ai_edu_review t JOIN ai_monitor_child c ON c.id=t.child_id SET t.age_stage=CASE WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.updated_at)) BETWEEN 3 AND 5 THEN '3-5' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.updated_at)) BETWEEN 6 AND 9 THEN '6-9' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.updated_at)) BETWEEN 10 AND 13 THEN '10-13' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.updated_at)) BETWEEN 14 AND 17 THEN '14-17' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.updated_at)) BETWEEN 18 AND 20 THEN '18-20' ELSE 'UNCLASSIFIED' END;

ALTER TABLE ai_edu_bookmark ADD COLUMN age_stage varchar(20) NOT NULL DEFAULT 'UNCLASSIFIED';

UPDATE ai_edu_bookmark t JOIN ai_monitor_child c ON c.id=t.child_id SET t.age_stage=CASE WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.updated_at)) BETWEEN 3 AND 5 THEN '3-5' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.updated_at)) BETWEEN 6 AND 9 THEN '6-9' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.updated_at)) BETWEEN 10 AND 13 THEN '10-13' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.updated_at)) BETWEEN 14 AND 17 THEN '14-17' WHEN TIMESTAMPDIFF(YEAR,c.birth_date,DATE(t.updated_at)) BETWEEN 18 AND 20 THEN '18-20' ELSE 'UNCLASSIFIED' END;

-- An already saved report age wins over today's age; conflicting saved ages remain unclassified.
UPDATE ai_monitor_session s JOIN (
 SELECT child_id,session_id,COUNT(DISTINCT saved_stage) AS variants,MIN(saved_stage) AS saved_stage FROM (
  SELECT child_id,session_id,REPLACE(REPLACE(REPLACE(REPLACE(JSON_UNQUOTE(JSON_EXTRACT(CASE WHEN JSON_VALID(body_json) THEN body_json ELSE '{}' END,'$.ageBand')),'岁',''),' ',''),'—','-'),'–','-') AS saved_stage
  FROM ai_monitor_report
 ) ages WHERE saved_stage IN ('3-5','6-9','10-13','14-17','18-20') GROUP BY child_id,session_id
) saved ON saved.child_id=s.child_id AND saved.session_id=s.id
SET s.age_stage=IF(saved.variants=1,saved.saved_stage,'UNCLASSIFIED');

UPDATE ai_monitor_feedback f JOIN ai_monitor_report r ON r.id=f.report_id AND r.child_id=f.child_id
JOIN ai_monitor_session s ON s.id=r.session_id SET f.age_stage=s.age_stage;

ALTER TABLE ai_edu_review DROP INDEX child_id, ADD UNIQUE KEY edu_review_stage(child_id,age_stage,item_type,item_key);

ALTER TABLE ai_edu_bookmark DROP PRIMARY KEY, ADD PRIMARY KEY(child_id,age_stage,book_id);
