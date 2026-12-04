package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** Additive backfill pins only missing snapshots. No historical answers or grades are reinterpreted. */
@Component @RequiredArgsConstructor
public class EducationLegacySnapshots {
    private final JdbcTemplate db;
    private final EducationCatalog catalog;
    private final ObjectMapper json;
    @Scheduled(initialDelay=1000,fixedDelay=60000)
    public void pinLegacy() {
        for(var row:db.queryForList("SELECT id,lesson_id FROM ai_edu_run WHERE lesson_snapshot IS NULL ORDER BY updated_at DESC LIMIT 100")) {
            try {
                String snapshot=catalog.lesson(row.get("lesson_id").toString()).toString();
                db.update("UPDATE ai_edu_run SET lesson_snapshot=?,lesson_version=? WHERE id=? AND lesson_snapshot IS NULL",snapshot,EducationLearningFlow.digest(snapshot),row.get("id"));
            } catch(xiaozhi.common.exception.RenException unavailable) { /* Missing old materials require guardian review, not a fabricated replacement. */ }
        }
        for(var row:db.queryForList("SELECT id,lesson_ids FROM ai_edu_plan WHERE lesson_snapshots IS NULL ORDER BY created_at DESC LIMIT 30")) {
            try {
                var snapshots=json.createObjectNode();
                for(var id:json.readTree(row.get("lesson_ids").toString()))snapshots.set(id.asText(),catalog.lesson(id.asText()));
                db.update("UPDATE ai_edu_plan SET lesson_snapshots=? WHERE id=? AND lesson_snapshots IS NULL",snapshots.toString(),row.get("id"));
            } catch(Exception unavailable) { /* Preserve an incomplete legacy plan until its sources are checked. */ }
        }
    }
}
