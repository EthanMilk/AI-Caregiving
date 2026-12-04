CREATE TABLE ai_edu_reader_state (
 child_id varchar(32) NOT NULL,
 age_stage varchar(20) NOT NULL,
 revision bigint NOT NULL,
 last_book_id varchar(64) NOT NULL,
 PRIMARY KEY(child_id,age_stage),
 FOREIGN KEY(child_id) REFERENCES ai_edu_profile(child_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
