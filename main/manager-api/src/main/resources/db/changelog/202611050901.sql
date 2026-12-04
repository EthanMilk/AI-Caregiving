CREATE TABLE ai_pet_reminder (
 child_id varchar(32) NOT NULL,
 kind varchar(12) NOT NULL,
 remind_at varchar(5) NOT NULL,
 last_dispatched_day date NULL,
 PRIMARY KEY(child_id,kind),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
