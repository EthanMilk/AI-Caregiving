CREATE TABLE ai_edu_reading_material (
 id varchar(32) PRIMARY KEY,
 child_id varchar(32) NOT NULL,
 title varchar(100) NOT NULL,
 author varchar(100) NOT NULL,
 min_grade tinyint NOT NULL,
 max_grade tinyint NOT NULL,
 paragraphs_json mediumtext NOT NULL,
 content_hash char(64) NOT NULL,
 created_at datetime(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 published_at datetime(3) NULL,
 UNIQUE KEY edu_material_content(child_id,content_hash),
 CONSTRAINT edu_material_child FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
