-- Keep reward deduplication after a guardian clears pet activity history.
ALTER TABLE ai_pet_profile ADD COLUMN reward_after datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3);
