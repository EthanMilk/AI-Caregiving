package xiaozhi.modules.mall;

import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.stereotype.Service;
import org.springframework.web.multipart.MultipartFile;
import xiaozhi.modules.education.EducationBooks;

import java.util.List;
import java.util.Map;

import static xiaozhi.modules.mall.MallStore.*;

@Service
public class MallReadingBooks {
    private final MallStore store;

    public MallReadingBooks(MallStore store) {
        this.store = store;
    }

    public Map<String, Object> upload(long actor, String title, String author, MultipartFile file) throws Exception {
        store.allow(actor, "GOODS");
        List<String> paragraphs = EducationBooks.readParagraphs(file);
        var labels = Map.of("title", title, "author", author);
        String version = "mb" + id().substring(2);
        store.db.update("""
                INSERT INTO mall_book_version(id,title,author,paragraphs_json,created_by) VALUES(?,?,?,?,?)
                """, version, required(labels, "title", 100), required(labels, "author", 100),
                store.json(paragraphs), actor);
        return Map.of("id", version, "count", paragraphs.size(), "preview", paragraphs.stream().limit(3).toList());
    }

    // An order line keeps its original version even when the product is edited or unpublished.
    private static final String OWNED = """
            EXISTS (SELECT 1 FROM mall_order_item i JOIN mall_order o ON o.id=i.order_id
                    WHERE i.reading_child_id=? AND i.book_version_id=v.id
                      AND o.paid_at IS NOT NULL AND o.status IN ('PAID','SHIPPED','COMPLETE'))
            """;

    public List<Map<String, Object>> shelf(String child, String search) {
        return store.db.queryForList("""
                SELECT v.id,v.title,v.author,'积分商城' AS source,'已购电子书' AS license,
                       '购买后加入书架' AS reason,JSON_LENGTH(v.paragraphs_json) AS paragraph_count
                FROM mall_book_version v WHERE
                """ + OWNED + " AND (LOCATE(?,v.title)>0 OR LOCATE(?,v.author)>0) ORDER BY v.title,v.id",
                child, search, search);
    }

    public boolean allowed(String child, String version) {
        return store.one("SELECT v.id FROM mall_book_version v WHERE v.id=? AND " + OWNED, version, child) != null;
    }

    public JsonNode read(String child, String version) {
        var row = store.must("SELECT v.title,v.author,v.paragraphs_json FROM mall_book_version v WHERE v.id=? AND " + OWNED,
                version, child);
        try {
            var book = store.mapper.createObjectNode()
                    .put("title", row.get("title").toString()).put("author", row.get("author").toString())
                    .put("source", "积分商城").put("license", "已购电子书");
            book.set("paragraphs", store.mapper.readTree(row.get("paragraphs_json").toString()));
            return book;
        } catch (com.fasterxml.jackson.core.JsonProcessingException e) {
            throw problem("电子书正文暂时无法读取");
        }
    }
}
