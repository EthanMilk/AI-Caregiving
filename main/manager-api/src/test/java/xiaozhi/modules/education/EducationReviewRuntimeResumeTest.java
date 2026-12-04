package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

/** Routes through the actual Runtime and Service with the existing in-memory data boundary. */
class EducationReviewRuntimeResumeTest {
    static class Data extends EducationReviewResumeTest.Data {
        Data(EducationReviewResumeTest.Writes writes,ObjectMapper mapper) throws Exception {
            super(writes,mapper);
            var step=new EducationCatalog(mapper).lesson("unit-3-math-2").path("steps").get(1);
            storedRun.put("title","offline review");storedRun.put("grade",3);storedRun.put("subject","数学");
            storedRun.put("stepCount",3);storedRun.put("step",mapper.convertValue(step,Map.class));
        }
        @Override Map<String,Object> one(String sql,Object... args){
            if(sql.startsWith("SELECT c.id,c.family_id FROM ai_monitor_child"))
                return Map.of("id",EducationReviewResumeTest.CHILD,"family_id","f".repeat(32));
            return super.one(sql,args);
        }
    }
    Map<String,Object> turn(Data data,ObjectMapper mapper) throws Exception {
        var catalog=new EducationCatalog(mapper);
        var runtime=new EducationRuntime(data,catalog,null,mapper,new EducationSpeech(catalog),new EducationLookupContext());
        return (Map<String,Object>)runtime.turn(Map.of("mac",EducationReviewResumeTest.MAC,"text","请帮我继续复习吧。",
            "source","AUDIO","eventId","e".repeat(32),"mode",Map.of()));
    }
    @Test void aColdConnectionContinuesTheExistingReviewAtTheSameQuestion() throws Exception {
        var mapper=new ObjectMapper();var writes=new EducationReviewResumeTest.Writes();var data=new Data(writes,mapper);
        try {
            var reply=turn(data,mapper);assertEquals(true,reply.get("handled"));
            var mode=(Map<?,?>)reply.get("mode");var card=(Map<?,?>)reply.get("card");
            assertEquals(EducationReviewResumeTest.RUN,mode.get("runId"));assertEquals(1,mode.get("stepIndex"));
            assertEquals(EducationReviewResumeTest.RUN,card.get("runId"));assertEquals(1,card.get("stepIndex"));
            String question=((Map<?,?>)data.storedRun.get("step")).get("question").toString();
            assertTrue(((List<?>)card.get("pages")).contains("问题："+question));
            assertEquals(1,data.storedRun.get("cursor_index"));assertEquals(2,writes.values.size());
            assertTrue(writes.values.stream().allMatch(w->w.sql().startsWith("UPDATE ai_edu_run SET status=")));
        } finally {data.stop();}
    }
    @Test void noExistingReviewReturnsGuidanceWithoutStartingAnotherTask() throws Exception {
        var mapper=new ObjectMapper();var writes=new EducationReviewResumeTest.Writes();var data=new Data(writes,mapper);
        try {
            data.hasReview=false;var reply=turn(data,mapper);
            assertEquals(true,reply.get("handled"));assertEquals(Map.of(),reply.get("mode"));
            assertTrue(reply.get("reply").toString().contains("没有可继续的当前复习"));
            assertEquals("继续复习",((Map<?,?>)reply.get("card")).get("title"));assertTrue(writes.values.isEmpty());
        } finally {data.stop();}
    }
}
