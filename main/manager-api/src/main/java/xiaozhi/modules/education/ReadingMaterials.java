package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import lombok.RequiredArgsConstructor;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import xiaozhi.common.exception.RenException;

/** Ordered original text for the knowledge page's reading collection. */
@Repository
@RequiredArgsConstructor
class ReadingMaterials {
    static final String SOURCE = "知识库阅读资料";
    static final String LICENSE = "监护成员确认具备家庭使用权";
    private final JdbcTemplate db;
    private final ObjectMapper json;

    List<Map<String, Object>> list(String childId) {
        return db.queryForList("""
            SELECT id,title,author,min_grade,max_grade,created_at,published_at,
                   JSON_LENGTH(paragraphs_json) AS paragraph_count,
                   JSON_UNQUOTE(JSON_EXTRACT(rag_source_json,'$.datasetName')) AS rag_dataset_name,
                   JSON_UNQUOTE(JSON_EXTRACT(rag_source_json,'$.version')) AS source_version
            FROM ai_edu_reading_material WHERE child_id=? AND rag_source_json IS NOT NULL ORDER BY created_at DESC LIMIT 50
            """, childId);
    }

    String create(String childId, String title, String author, int minGrade, int maxGrade, List<String> paragraphs,
                  RagReadingSource.Origin origin) {
        String id = EducationService.id();
        String encoded = json.valueToTree(paragraphs).toString();
        String hash = origin == null ? RagReadingSource.sha256(encoded.getBytes(StandardCharsets.UTF_8)) : sourceKey(origin);
        try {
            db.update("""
                INSERT INTO ai_edu_reading_material
                  (id,child_id,title,author,min_grade,max_grade,paragraphs_json,content_hash,rag_source_json)
                VALUES (?,?,?,?,?,?,?,?,?)
                """, id, childId, title, author, minGrade, maxGrade, encoded, hash,
                origin == null ? null : json.valueToTree(origin).toString());
        } catch (DuplicateKeyException e) {
            throw new RenException("这份原文已存在，请在资料列表中查看");
        }
        return id;
    }

    String existingRevision(String childId, RagReadingSource.Origin origin) {
        return db.queryForList("SELECT id FROM ai_edu_reading_material WHERE child_id=? AND content_hash=? FOR UPDATE",
            String.class, childId, sourceKey(origin)).stream().findFirst().orElse(null);
    }

    void requireCapacity(String childId) {
        var savedIds = db.queryForList("SELECT id FROM ai_edu_reading_material WHERE child_id=? AND rag_source_json IS NOT NULL ORDER BY id LIMIT 50 FOR UPDATE",
            String.class, childId);
        if (savedIds.size() >= 50) throw new RenException("每个孩子最多保存50份阅读资料");
    }

    private String sourceKey(RagReadingSource.Origin origin) {
        String key = "ragflow:" + origin.datasetId() + ":" + origin.documentId() + ":" + origin.version();
        return RagReadingSource.sha256(key.getBytes(StandardCharsets.UTF_8));
    }

    Map<String, Object> find(String childId, String id) {
        return db.queryForList("SELECT * FROM ai_edu_reading_material WHERE child_id=? AND id=? AND rag_source_json IS NOT NULL", childId, id)
            .stream().findFirst().orElse(null);
    }

    void publish(String childId, String id) {
        db.update("""
            UPDATE ai_edu_reading_material SET published_at=CURRENT_TIMESTAMP(3)
            WHERE child_id=? AND id=? AND published_at IS NULL
            """, childId, id);
    }

    void publishRevision(String childId, String id, RagReadingSource.Origin origin) {
        if (origin != null) {
            db.update("""
                UPDATE ai_edu_reading_material SET published_at=NULL
                WHERE child_id=? AND id<>? AND published_at IS NOT NULL
                  AND JSON_UNQUOTE(JSON_EXTRACT(rag_source_json,'$.datasetId'))=?
                  AND JSON_UNQUOTE(JSON_EXTRACT(rag_source_json,'$.documentId'))=?
                """, childId, id, origin.datasetId(), origin.documentId());
        }
        publish(childId, id);
    }

    void changeGrades(String childId, String id, int minGrade, int maxGrade) {
        db.update("UPDATE ai_edu_reading_material SET min_grade=?,max_grade=? WHERE child_id=? AND id=?",
            minGrade, maxGrade, childId, id);
    }

    void unpublish(String childId, String id) {
        db.update("UPDATE ai_edu_reading_material SET published_at=NULL WHERE child_id=? AND id=?", childId, id);
    }

    List<Map<String, Object>> books(String childId, int grade, String query) {
        return db.queryForList("""
            SELECT id,title,author,'RAGFlow 知识库' AS source,JSON_LENGTH(paragraphs_json) AS paragraph_count,
                   ? AS license,'知识库已上架 · 可逐段听读' AS reason
            FROM ai_edu_reading_material
            WHERE child_id=? AND rag_source_json IS NOT NULL AND published_at IS NOT NULL AND ? BETWEEN min_grade AND max_grade
              AND (LOCATE(?, title)>0 OR LOCATE(?, author)>0)
            ORDER BY published_at DESC LIMIT 50
            """, LICENSE, childId, grade, query, query);
    }

    JsonNode book(Map<String, Object> material) {
        try {
            var origin = origin(material);
            var book = json.createObjectNode()
                .put("title", material.get("title").toString())
                .put("author", material.get("author").toString())
                .put("source", origin == null ? SOURCE : "RAGFlow 知识库")
                .put("license", LICENSE);
            book.set("paragraphs", json.readTree(material.get("paragraphs_json").toString()));
            if (origin != null) {
                book.set("ragOrigin", json.valueToTree(origin));
            }
            return book;
        } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
            throw new RenException("这份资料的原文无法读取");
        }
    }

    RagReadingSource.Origin origin(Map<String, Object> material) {
        Object source = material.get("rag_source_json");
        if (source == null) return null;
        try {
            return json.readValue(source.toString(), RagReadingSource.Origin.class);
        } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
            throw new RenException("这份资料的来源无法读取");
        }
    }
}
