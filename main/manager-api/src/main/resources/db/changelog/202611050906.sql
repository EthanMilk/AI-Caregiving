CREATE TABLE ai_edu_offline_pack (
 id varchar(32) NOT NULL PRIMARY KEY,
 child_id varchar(32) NOT NULL,
 user_id bigint NOT NULL,
 age_stage varchar(16) NOT NULL,
 grade int NOT NULL,
 revision varchar(64) NOT NULL,
 items_json text NOT NULL,
 expires_at datetime(3) NOT NULL,
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 UNIQUE KEY offline_pack_version(child_id,user_id,age_stage,grade,revision),
 KEY offline_pack_expiry(expires_at),
 CONSTRAINT fk_edu_pack_child FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
);
