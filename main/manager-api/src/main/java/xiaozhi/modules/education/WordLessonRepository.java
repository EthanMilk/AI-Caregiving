package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import xiaozhi.common.exception.RenException;

/** Owner and age-stage are checked by callers before a lesson is started or planned. */
@Component @RequiredArgsConstructor
public class WordLessonRepository {
    private final JdbcTemplate db;private final ObjectMapper json;
    public JsonNode find(String id){if(!id.matches("word-[a-f0-9]{32}"))return null;var rows=db.queryForList("SELECT snapshot_json FROM ai_edu_word_lesson WHERE id=?",id);if(rows.isEmpty())return null;try{return json.readTree(rows.getFirst().get("snapshot_json").toString());}catch(Exception e){throw new RenException("字词练习资料暂时不可读取");}}
    public List<Map<String,Object>> list(String child,String stage){
        List<Map<String,Object>> values=new ArrayList<>();for(var row:db.queryForList("SELECT id,snapshot_json FROM ai_edu_word_lesson WHERE child_id=? AND age_stage=? ORDER BY created_at DESC,id DESC LIMIT 60",child,stage)){
            JsonNode lesson;try{lesson=json.readTree(row.get("snapshot_json").toString());}catch(Exception e){continue;}
            var item=new LinkedHashMap<String,Object>();item.put("id",lesson.path("id").asText());item.put("title",lesson.path("title").asText());item.put("subject","字词练习");item.put("minutes",3);item.put("steps",lesson.path("steps").size());item.put("source","来自所选词条与学习目标 · 内容评分不含发音准确度");item.put("wordTarget",lesson.path("wordTarget"));values.add(item);
        }return values;
    }
}
