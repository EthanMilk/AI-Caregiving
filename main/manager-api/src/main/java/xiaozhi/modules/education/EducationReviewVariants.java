package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;
import java.util.Map;
import org.springframework.core.io.ClassPathResource;

/** Authored transfer tasks are snapshotted once; old runs are never regenerated. */
final class EducationReviewVariants {
    private EducationReviewVariants() {}
    private static final JsonNode CATALOG=load();
    private static JsonNode load(){
        try(var stream=new ClassPathResource("education/review-variants-v1.json").getInputStream()){
            return new ObjectMapper().readTree(stream);
        }catch(IOException unavailable){
            return new ObjectMapper().createObjectNode();
        }
    }
    static JsonNode select(JsonNode original,Map<String,Object> review){
        return select(original,review,CATALOG);
    }
    static JsonNode select(JsonNode original,Map<String,Object> review,JsonNode catalogue){
        if(!original.isObject()||!original.path("steps").isArray()||original.path("steps").isEmpty())
            throw new IllegalArgumentException("REVIEW_LESSON_STEPS_REQUIRED");
        ObjectNode snapshot=original.deepCopy();
        JsonNode entry=catalogue.path("lessons").path(original.path("id").asText());
        String reason="MISSING_AUTHORED_VARIANT";
        if(entry.isObject()){
            JsonNode first=original.path("steps").get(0);
            boolean matches=entry.path("sourceFirstText").asText().equals(first.path("text").asText())
                &&entry.path("sourceFirstQuestion").asText().equals(first.path("question").asText());
            JsonNode pool=entry.path("variants");
            if(matches&&pool.isArray()&&!pool.isEmpty()){
                long revision=0;
                Object value=review.get("schedule_revision");
                if(value instanceof Number number)revision=number.longValue();
                int index=(int)Math.floorMod(revision,(long)pool.size());
                JsonNode chosen=pool.get(index);
                if(validSteps(chosen.path("steps"))){
                    snapshot.set("steps",chosen.path("steps").deepCopy());
                    snapshot.put("title",original.path("title").asText()+" · 变式复习");
                    ObjectNode metadata=snapshot.putObject("reviewVariant");
                    metadata.put("kind","AUTHORED_TRANSFER");metadata.put("id",chosen.path("id").asText());
                    metadata.put("version",catalogue.path("version").asText());metadata.put("poolSize",pool.size());
                    metadata.put("notice","同一知识点的有限原创变式题库，不保证每次都是从未见过的题目。");
                    snapshot.put("source",catalogue.path("source").asText());
                    return snapshot;
                }
                reason="INVALID_AUTHORED_VARIANT";
            }else reason=matches?"MISSING_AUTHORED_VARIANT":"SOURCE_CHANGED";
        }
        // Old/custom/word lessons still work, but do not claim original questions
        // are new examples. Copying also protects the shared catalogue and runs.
        snapshot.put("title",original.path("title").asText()+" · 原题巩固");
        ObjectNode first=(ObjectNode)snapshot.path("steps").get(0);
        first.put("text","这份资料暂无核对过的变式，本次先巩固原题。"+first.path("text").asText());
        for(JsonNode step:snapshot.path("steps"))
            ((ObjectNode)step).put("title","原题巩固 · "+step.path("title").asText());
        ObjectNode metadata=snapshot.putObject("reviewVariant");
        metadata.put("kind","ORIGINAL_PRACTICE");metadata.put("reason",reason);
        metadata.put("notice","暂无适配变式；原题练习不作为新例迁移能力的证明。");
        return snapshot;
    }
    private static boolean validSteps(JsonNode steps){
        if(!steps.isArray()||steps.isEmpty()||steps.size()>8)return false;
        for(JsonNode step:steps){
            if(!step.isObject()||step.path("text").asText().isBlank()||step.path("question").asText().isBlank()
                    ||!"EXACT".equals(step.path("kind").asText())||!step.path("accepted").isArray()
                    ||step.path("accepted").isEmpty())return false;
        }
        return true;
    }
}
