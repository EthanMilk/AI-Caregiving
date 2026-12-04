CREATE TABLE ai_pet_reminder_delivery (
 id varchar(32) NOT NULL PRIMARY KEY,
 child_id varchar(32) NOT NULL,
 kind varchar(12) NOT NULL,
 reminder_day date NOT NULL,
 device_mac varchar(17) NOT NULL,
 state varchar(16) NOT NULL DEFAULT 'OFFERED',
 attempts tinyint NOT NULL DEFAULT 1,
 expires_at datetime(3) NOT NULL,
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 UNIQUE KEY reminder_occurrence(child_id,kind,reminder_day),
 CONSTRAINT fk_pet_reminder_delivery_child FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
);
CREATE TABLE ai_pet_growth_memory (
 id varchar(32) NOT NULL PRIMARY KEY, child_id varchar(32) NOT NULL,
 age_stage varchar(16) NOT NULL, category varchar(16) NOT NULL,
 content varchar(240) NOT NULL, source varchar(12) NOT NULL,
 status varchar(12) NOT NULL, revision int NOT NULL DEFAULT 1,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 KEY memory_child(child_id,status,age_stage),
 CONSTRAINT fk_pet_growth_child FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
);
CREATE TABLE ai_pet_followup (
 id varchar(32) NOT NULL PRIMARY KEY, child_id varchar(32) NOT NULL,
 age_stage varchar(16) NOT NULL, plan_id varchar(32) NULL,
 question varchar(240) NOT NULL, due_day date NOT NULL,
 status varchar(16) NOT NULL DEFAULT 'PLANNED',
 child_response varchar(600) NULL, parent_observation varchar(600) NULL,
 revision int NOT NULL DEFAULT 1,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 KEY followup_child(child_id,age_stage,status,due_day),
 CONSTRAINT fk_pet_followup_child FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
);
