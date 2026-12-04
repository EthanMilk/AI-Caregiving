CREATE TABLE ai_edu_offline_view (
 child_id varchar(32) NOT NULL,
 event_id varchar(64) NOT NULL,
 age_stage varchar(16) NOT NULL,
 kind varchar(12) NOT NULL,
 item_id varchar(64) NOT NULL,
 item_index int NOT NULL,
 received_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 PRIMARY KEY(child_id,event_id),
 CONSTRAINT fk_edu_offline_child FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
);
