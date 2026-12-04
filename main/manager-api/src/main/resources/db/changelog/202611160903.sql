-- Direct knowledge games do not require a feed. Events survive safe network retries.
ALTER TABLE ai_pet_challenge MODIFY feed_id varchar(32) NULL,
 ADD event_id varchar(64) NULL,
 ADD solution_shown tinyint NOT NULL DEFAULT 0,
 ADD human_score int NULL,
 ADD human_feedback varchar(600) NULL,
 ADD UNIQUE KEY pet_game_event(child_id,event_id);
ALTER TABLE ai_pet_reward ADD knowledge_label varchar(160) NULL;
