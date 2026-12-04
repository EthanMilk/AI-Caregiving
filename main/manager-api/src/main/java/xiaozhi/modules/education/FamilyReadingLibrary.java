package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import xiaozhi.common.exception.RenException;

/** Family-owned originals and child-specific shelf assignments. */
@Repository
@RequiredArgsConstructor
class FamilyReadingLibrary {
    private final JdbcTemplate db;
    private final ObjectMapper json;

    List<Map<String, Object>> materials(String familyId, String childId) {
        return db.queryForList("""
            SELECT b.id,b.title,b.author,b.created_at,a.min_grade,a.max_grade,a.published_at,
                   JSON_LENGTH(JSON_EXTRACT(b.body_json,'$.paragraphs')) AS paragraph_count
            FROM ai_edu_book b
            LEFT JOIN ai_edu_book_assignment a ON a.book_id=b.id AND a.child_id=?
            WHERE b.family_id=? ORDER BY b.created_at DESC,b.id
            """, childId, familyId);
    }

    List<Map<String, Object>> shelf(String familyId, String childId, int grade, String query) {
        return db.queryForList("""
            SELECT b.id,b.title,b.author,
                   JSON_LENGTH(JSON_EXTRACT(b.body_json,'$.paragraphs')) AS paragraph_count,
                   COALESCE(JSON_UNQUOTE(JSON_EXTRACT(b.body_json,'$.source')),'家庭导入') AS source,
                   ? AS license,'家长已上架 · 可逐段听读' AS reason
            FROM ai_edu_book b JOIN ai_edu_book_assignment a ON a.book_id=b.id AND a.child_id=?
            WHERE b.family_id=? AND a.published_at IS NOT NULL AND ? BETWEEN a.min_grade AND a.max_grade
              AND (LOCATE(?,b.title)>0 OR LOCATE(?,b.author)>0)
            ORDER BY a.published_at DESC,b.id
            """, ReadingMaterials.LICENSE, childId, familyId, grade, query, query);
    }

    Map<String, Object> find(String familyId, String childId, String bookId, boolean lock) {
        return db.queryForList("""
            SELECT b.*,a.min_grade,a.max_grade,a.published_at
            FROM ai_edu_book b
            LEFT JOIN ai_edu_book_assignment a ON a.book_id=b.id AND a.child_id=?
            WHERE b.family_id=? AND b.id=?
            """ + (lock ? " FOR UPDATE" : ""), childId, familyId, bookId).stream().findFirst().orElse(null);
    }

    String saveDraft(String familyId, String childId, String title, String author, List<String> paragraphs,
                     int minGrade, int maxGrade) {
        db.queryForList("SELECT id FROM ai_monitor_family WHERE id=? FOR UPDATE", familyId);
        String body = json.createObjectNode().put("source", ReadingMaterials.SOURCE)
            .set("paragraphs", json.valueToTree(paragraphs)).toString();
        String hash = RagReadingSource.sha256(json.valueToTree(paragraphs).toString().getBytes(StandardCharsets.UTF_8));
        var existing = db.queryForList("""
            SELECT id FROM ai_edu_book WHERE family_id=? AND content_hash=? AND title=? AND author=?
            ORDER BY created_at,id LIMIT 1 FOR UPDATE
            """, String.class, familyId, hash, title, author);
        String id;
        if (existing.isEmpty()) {
            var ids = db.queryForList("SELECT id FROM ai_edu_book WHERE family_id=? LIMIT 50 FOR UPDATE", String.class, familyId);
            if (ids.size() >= 50) throw new RenException("每个家庭最多保存50份阅读资料");
            id = EducationService.id();
            db.update("INSERT INTO ai_edu_book(id,family_id,title,author,body_json,content_hash) VALUES(?,?,?,?,?,?)",
                id, familyId, title, author, body, hash);
        } else {
            id = existing.getFirst();
        }
        db.update("""
            INSERT INTO ai_edu_book_assignment(child_id,book_id,min_grade,max_grade)
            VALUES(?,?,?,?) ON DUPLICATE KEY UPDATE book_id=ai_edu_book_assignment.book_id
            """, childId, id, minGrade, maxGrade);
        return id;
    }

    void publish(String childId, String bookId, int minGrade, int maxGrade) {
        db.update("""
            INSERT INTO ai_edu_book_assignment(child_id,book_id,min_grade,max_grade,published_at)
            VALUES(?,?,?,?,CURRENT_TIMESTAMP(3)) ON DUPLICATE KEY UPDATE
            min_grade=VALUES(min_grade),max_grade=VALUES(max_grade),
            published_at=COALESCE(published_at,VALUES(published_at))
            """, childId, bookId, minGrade, maxGrade);
    }

    void unpublish(String childId, String bookId) {
        db.update("UPDATE ai_edu_book_assignment SET published_at=NULL WHERE child_id=? AND book_id=?", childId, bookId);
    }

    void delete(String familyId, String bookId) {
        db.update("""
            DELETE b FROM ai_edu_bookmark b JOIN ai_monitor_child c ON c.id=b.child_id
            WHERE c.family_id=? AND b.book_id=?
            """, familyId, bookId);
        db.update("""
            DELETE r FROM ai_edu_reading_material r JOIN ai_monitor_child c ON c.id=r.child_id
            WHERE c.family_id=? AND r.id=? AND r.rag_source_json IS NULL
            """, familyId, bookId);
        db.update("DELETE FROM ai_edu_book WHERE family_id=? AND id=?", familyId, bookId);
    }

    JsonNode book(Map<String, Object> row) {
        try {
            var body = json.readTree(row.get("body_json").toString());
            return json.createObjectNode().put("title", row.get("title").toString())
                .put("author", row.get("author").toString())
                .put("source", body.path("source").asText(ReadingMaterials.SOURCE))
                .put("license", ReadingMaterials.LICENSE)
                .set("paragraphs", body.path("paragraphs"));
        } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
            throw new RenException("这份资料的原文无法读取");
        }
    }
}
