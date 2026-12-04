CREATE TABLE ai_edu_book_assignment (
 child_id varchar(32) NOT NULL,
 book_id varchar(32) NOT NULL,
 min_grade tinyint NOT NULL,
 max_grade tinyint NOT NULL,
 published_at datetime(3) NULL,
 PRIMARY KEY(child_id,book_id),
 FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE,
 FOREIGN KEY(book_id) REFERENCES ai_edu_book(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Preserve existing family imports for children who already had access.
INSERT INTO ai_edu_book_assignment(child_id,book_id,min_grade,max_grade,published_at)
SELECT c.id,b.id,1,12,b.created_at
FROM ai_edu_book b JOIN ai_monitor_child c ON c.family_id=b.family_id
WHERE c.state<>'DELETED';

-- Keep existing local book IDs and paragraphs so bookmarks remain valid.
INSERT INTO ai_edu_book(id,family_id,title,author,body_json,content_hash,created_at)
SELECT r.id,c.family_id,r.title,r.author,
       JSON_OBJECT('paragraphs',CAST(r.paragraphs_json AS JSON),'source','知识库阅读资料'),
       r.content_hash,r.created_at
FROM ai_edu_reading_material r JOIN ai_monitor_child c ON c.id=r.child_id
WHERE r.rag_source_json IS NULL;

INSERT INTO ai_edu_book_assignment(child_id,book_id,min_grade,max_grade,published_at)
SELECT child_id,id,min_grade,max_grade,published_at
FROM ai_edu_reading_material WHERE rag_source_json IS NULL;
