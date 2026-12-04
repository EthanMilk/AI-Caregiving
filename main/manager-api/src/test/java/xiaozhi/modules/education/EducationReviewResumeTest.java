package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import static org.junit.jupiter.api.Assertions.*;

/** Pure in-memory method checks: no DataSource, model, Spring context or service connection. */
class EducationReviewResumeTest {
    static final String CHILD="a".repeat(32), RUN="b".repeat(32), MAC="02:00:00:00:00:31";
    record Write(String sql,Object[] args) {}
    static class Writes extends JdbcTemplate {
        final List<Write> values=new ArrayList<>();
        @Override public int update(String sql,Object... args){values.add(new Write(sql,args));return 1;}
    }
    static class Data extends EducationService {
        final Writes writes;
        final Map<String,Object> settings=new HashMap<>(Map.of("enabled",1,"cloud_consent",1,"grade",3));
        final Map<String,Object> storedRun=new HashMap<>(Map.of("id",RUN,"lesson_id","unit-3-math-2","status","PAUSED","cursor_index",1,"purpose","REVIEW"));
        final Map<String,Object> answer=new HashMap<>(Map.of("id","c".repeat(32),"child_id",CHILD,"run_id",RUN,
            "revision",1,"content","16","source","CORRECTED","human_score",100,"ai_score",100));
        boolean hasReview=true, hasPlan=true;
        String selection;
        Object[] selectionArgs;
        Data(Writes writes,ObjectMapper mapper) throws Exception {super(writes,mapper,new EducationCatalog(mapper),null);this.writes=writes;}
        @Override Map<String,Object> one(String sql,Object... args){
            if(sql.startsWith("SELECT id FROM ai_monitor_child"))return Map.of("id",CHILD);
            if(sql.startsWith("SELECT * FROM ai_edu_profile"))return settings;
            if(sql.contains("SELECT id,lesson_id FROM ai_edu_run")){
                selection=sql;selectionArgs=args;
                return hasReview?Map.of("id",RUN,"lesson_id",storedRun.get("lesson_id")):null;
            }
            if(sql.startsWith("SELECT * FROM ai_edu_run"))return storedRun;
            if(sql.startsWith("SELECT * FROM ai_edu_answer"))return answer;
            throw new AssertionError("Unexpected database operation: "+sql);
        }
        @Override String currentAgeStage(String child){return "10-13";}
        @Override Map<String,Object> activePlan(String child,Object plan,String stage){return hasPlan?Map.of("id",plan):null;}
        @Override public Map<String,Object> run(String child,String run){return storedRun;}
    }
    @Test void continuationIsAnExplicitActionRatherThanStartingANewReview(){
        for(String value:List.of("继续复习","继续今天的复习","接着复习吧","请帮我继续复习吧。")){
            assertTrue(LearningIntents.action("reviewResume",value),value);
            assertTrue(LearningIntents.candidate(value),value);
            assertFalse(LearningIntents.action("reviewStart",value),value);
        }
        assertTrue(LearningIntents.action("reviewStart","开始复习"));
    }
    @Test void negationsQuotedCommandsAndQuestionsCannotResume(){
        for(String value:List.of("不要继续复习","先不复习","为什么继续复习","继续复习吗","接着复习什么",
                "他说继续复习","“继续复习”","继续复习然后开始学习","继续复习还是学习"))
            assertFalse(LearningIntents.action("reviewResume",value),value);
    }
    @Test void resumesOnlyAnExistingReviewWithinTheCurrentOwnershipAndPlan() throws Exception {
        var writes=new Writes();var data=new Data(writes,new ObjectMapper());
        try {
            data.settings.put("active_plan_id","d".repeat(32));
            assertSame(data.storedRun,data.resumeDeviceReview(CHILD,MAC));
            assertTrue(data.selection.contains("purpose='REVIEW'"));
            assertTrue(data.selection.contains("status IN ('ACTIVE','PAUSED')"));
            assertTrue(data.selection.contains("plan_id <=> ?"));
            assertArrayEquals(new Object[]{CHILD,MAC,"10-13",3,"d".repeat(32)},data.selectionArgs);
            assertEquals(1,data.storedRun.get("cursor_index"),"Continuation cannot advance or replace answers");
            assertEquals(2,writes.values.size());
            assertTrue(writes.values.stream().allMatch(w->w.sql().startsWith("UPDATE ai_edu_run SET status=")));
            assertTrue(writes.values.stream().noneMatch(w->w.sql().contains("INSERT")));
        } finally {data.stop();}
    }
    @Test void missingOrNoLongerPublishedReviewDoesNotAllocateANewTask() throws Exception {
        var writes=new Writes();var data=new Data(writes,new ObjectMapper());
        try {
            data.hasReview=false;
            assertNull(data.resumeDeviceReview(CHILD,MAC));assertTrue(writes.values.isEmpty());
            data.hasReview=true;data.hasPlan=false;data.selection=null;
            data.settings.put("active_plan_id","d".repeat(32));
            assertNull(data.resumeDeviceReview(CHILD,MAC));assertNull(data.selection);assertTrue(writes.values.isEmpty());
        } finally {data.stop();}
    }
    @Test void aNewVoiceRevisionKeepsTheOldHumanAssessmentOnlyInHistory() throws Exception {
        var writes=new Writes();var mapper=new ObjectMapper();var data=new Data(writes,mapper);
        try {
            data.storedRun.put("status","ACTIVE");data.storedRun.put("cursor_index",0);
            data.reviseVoice(CHILD,RUN,"15");
            assertEquals(2,writes.values.size());
            var history=writes.values.get(0);assertTrue(history.sql().startsWith("INSERT IGNORE INTO ai_edu_answer_history"));
            var snapshot=mapper.readTree(history.args()[4].toString());
            assertEquals("16",snapshot.path("content").asText());assertEquals(100,snapshot.path("humanScore").asInt());
            var revision=writes.values.get(1);assertTrue(revision.sql().contains("human_score=NULL"));
            assertTrue(revision.sql().contains("ai_status='PENDING'"));assertTrue(revision.sql().contains("revision=revision+1"));
            assertEquals("15",revision.args()[0]);
        } finally {data.stop();}
    }
}
