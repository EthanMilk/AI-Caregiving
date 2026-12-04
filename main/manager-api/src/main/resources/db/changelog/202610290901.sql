-- Personal ESP32 pet settings and non-monetary learning rewards.
CREATE TABLE ai_pet_profile (
 child_id varchar(32) PRIMARY KEY, pet_name varchar(24) NOT NULL DEFAULT '元仔',
 traits_json text NOT NULL, interests_json text NOT NULL, blocked_topics_json text NOT NULL,
 verbosity varchar(16) NOT NULL DEFAULT 'NATURAL', enabled tinyint NOT NULL DEFAULT 1,
 camera_allowed tinyint NOT NULL DEFAULT 1, memory_enabled tinyint NOT NULL DEFAULT 0,
 child_rename_allowed tinyint NOT NULL DEFAULT 1, daily_minutes int NOT NULL DEFAULT 60,
 quiet_start varchar(5) NOT NULL DEFAULT '22:00', quiet_end varchar(5) NOT NULL DEFAULT '07:00',
 favorite_food varchar(24) NOT NULL DEFAULT 'apple', revision int NOT NULL DEFAULT 1,
 updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_pet_food (
 child_id varchar(32) NOT NULL, food_id varchar(24) NOT NULL, quantity int NOT NULL DEFAULT 0,
 PRIMARY KEY(child_id,food_id), FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_pet_reward (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, source_kind varchar(24) NOT NULL,
 source_id varchar(160) NOT NULL, food_id varchar(24) NOT NULL, quantity int NOT NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 UNIQUE(child_id,source_kind,source_id), INDEX pet_reward_day(child_id,created_at),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_pet_feed (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, device_mac varchar(64) NULL,
 event_id varchar(64) NOT NULL, food_id varchar(24) NOT NULL, status varchar(24) NOT NULL DEFAULT 'RESERVED',
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 UNIQUE(child_id,event_id), INDEX pet_feed_child(child_id,created_at),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_pet_challenge (
 id varchar(32) PRIMARY KEY, child_id varchar(32) NOT NULL, feed_id varchar(32) NOT NULL UNIQUE,
 lesson_id varchar(64) NOT NULL, step_json text NOT NULL, grade int NOT NULL,
 status varchar(24) NOT NULL DEFAULT 'OPEN', content varchar(1000) NULL, score int NULL,
 feedback varchar(1600) NULL, ai_status varchar(24) NOT NULL DEFAULT 'WAITING',
 lease_id varchar(32) NULL, attempts int NOT NULL DEFAULT 0, ai_model varchar(100) NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), updated_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 INDEX pet_challenge_jobs(ai_status,updated_at),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
CREATE TABLE ai_pet_usage (
 child_id varchar(32) NOT NULL, usage_day date NOT NULL, used_seconds int NOT NULL DEFAULT 0,
 last_seen datetime(3) NOT NULL, PRIMARY KEY(child_id,usage_day),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
