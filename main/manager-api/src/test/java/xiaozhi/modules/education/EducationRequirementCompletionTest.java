package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.sql.Timestamp;
import java.time.LocalDate;
import java.util.*;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** Pure source/catalogue tests: no Spring context, database, model or device. */
class EducationRequirementCompletionTest {
    static final ObjectMapper JSON=new ObjectMapper();
    static EducationCatalog catalog;
    static final String CHILD="isolated-child",MAC="00:11:22:33:44:55";
    @BeforeAll static void load()throws Exception{
        catalog=new EducationCatalog(JSON){@Override JsonNode onlineEnglish(String query){throw new AssertionError("No network");}};
    }
    JsonNode review(String id,long revision){return EducationReviewVariants.select(catalog.lesson(id),Map.of("schedule_revision",revision));}
    @Test void everyBuiltInLessonHasAnAuthoredIndependentAgePreservingReview(){
        Set<String> ids=new HashSet<>();
        for(int grade=0;grade<=12;grade++)for(var row:catalog.lessons(grade)){
            String id=row.get("id").toString();if(!ids.add(id))continue;
            JsonNode original=catalog.lesson(id),before=original.deepCopy(),variant=review(id,0);
            assertEquals("AUTHORED_TRANSFER",variant.path("reviewVariant").path("kind").asText(),id);
            for(String field:List.of("id","minGrade","maxGrade","subject"))assertEquals(original.path(field),variant.path(field),id+field);
            assertEquals(before,original,"Shared original catalogue changed: "+id);
            assertNotEquals(original.path("steps"),variant.path("steps"),id);
            for(JsonNode step:variant.path("steps")){
                assertFalse(step.path("text").asText().isBlank(),id);assertFalse(step.path("question").asText().isBlank(),id);
                assertFalse(step.path("hint").asText().isBlank(),id);
                assertFalse(step.path("accepted").isEmpty(),id);
                assertFalse(original.path("steps").findValues("text").contains(step.path("text")),"Original evidence reused: "+id);
                for(JsonNode answer:step.path("accepted"))assertEquals(100,EducationService.ruleScore(step,answer.asText()),id+answer);
            }
        }
        assertEquals(125,ids.size());
    }
    @Test void transferExamplesUseIndependentConditionsAndCorrectMathematics(){
        JsonNode primary=review("unit-3-math-2",0).path("steps").get(0);
        assertTrue(primary.path("text").asText().contains("长8厘米、宽2厘米"));
        assertEquals(100,EducationService.ruleScore(primary,Integer.toString(2*(8+2))));
        JsonNode junior=review("unit-8-math-2",0).path("steps").get(0);
        assertTrue(junior.path("text").asText().contains("5和12"));
        assertEquals(100,EducationService.ruleScore(junior,Integer.toString((int)Math.sqrt(5*5+12*12))));
        JsonNode senior=review("unit-12-math-3",0).path("steps").get(0);
        assertTrue(senior.path("text").asText().contains("红A、红B、红C、蓝A"));
        assertEquals(100,EducationService.ruleScore(senior,"1/3"));
        assertNotEquals(Integer.valueOf(100),EducationService.ruleScore(senior,"1/2"));
    }
    @Test void sameScheduleKeepsItsVariantAndLaterScheduleRotatesKnownPools(){
        for(String id:List.of("graded-3-math","graded-8-math","graded-11-math")){
            assertEquals(review(id,0),review(id,0));assertNotEquals(review(id,0).path("steps"),review(id,1).path("steps"));
            assertEquals(review(id,0),review(id,2));assertTrue(review(id,0).path("reviewVariant").path("notice").asText().contains("有限"));
        }
    }
    @Test void changingOneSnapshotCannotChangeThePoolOrOtherRuns(){
        ObjectNode snapshot=(ObjectNode)review("graded-3-math",0);JsonNode untouched=review("graded-3-math",0);
        ((ObjectNode)snapshot.path("steps").get(0)).put("text","Only this private run changed");
        assertEquals(untouched,review("graded-3-math",0));
    }
    @Test void missingWordAndCustomVariantsRemainExplicitOriginalPractice(){
        ObjectNode original=(ObjectNode)catalog.lesson("graded-3-math").deepCopy();original.put("id","course-private-version");
        JsonNode before=original.deepCopy(),fallback=EducationReviewVariants.select(original,Map.of());
        assertEquals(before,original);assertEquals("ORIGINAL_PRACTICE",fallback.path("reviewVariant").path("kind").asText());
        assertEquals("MISSING_AUTHORED_VARIANT",fallback.path("reviewVariant").path("reason").asText());
        assertTrue(fallback.path("steps").get(0).path("text").asText().contains("巩固原题"));
        assertTrue(fallback.path("steps").get(0).path("title").asText().startsWith("原题巩固"));
        assertEquals(original.path("steps").get(0).path("accepted"),fallback.path("steps").get(0).path("accepted"));
        original.put("id","word-private-target");assertEquals("ORIGINAL_PRACTICE",EducationReviewVariants.select(original,Map.of()).path("reviewVariant").path("kind").asText());
    }
    @Test void aChangedSourceCannotSilentlyReuseAnOldAnswerKey(){
        ObjectNode changed=(ObjectNode)catalog.lesson("graded-3-math").deepCopy();
        ((ObjectNode)changed.path("steps").get(0)).put("text","The course conditions changed");
        JsonNode value=EducationReviewVariants.select(changed,Map.of());
        assertEquals("SOURCE_CHANGED",value.path("reviewVariant").path("reason").asText());
        assertEquals(changed.path("steps").get(0).path("accepted"),value.path("steps").get(0).path("accepted"));
    }
    @Test void unavailableOrInvalidVariantResourcesNeverInventAnswers()throws Exception{
        JsonNode original=catalog.lesson("graded-3-math");
        assertEquals("ORIGINAL_PRACTICE",EducationReviewVariants.select(original,Map.of(),JSON.createObjectNode()).path("reviewVariant").path("kind").asText());
        ObjectNode resource=JSON.createObjectNode(),entry=resource.putObject("lessons").putObject("graded-3-math");
        entry.put("sourceFirstText",original.path("steps").get(0).path("text").asText());entry.put("sourceFirstQuestion",original.path("steps").get(0).path("question").asText());
        entry.putArray("variants").addObject().putArray("steps").addObject().put("kind","EXACT");
        assertEquals("INVALID_AUTHORED_VARIANT",EducationReviewVariants.select(original,Map.of(),resource).path("reviewVariant").path("reason").asText());
    }
    @Test void historicalRunSnapshotsAreReadExactlyWithoutReSelectingExamples(){
        JsonNode original=catalog.lesson("graded-3-math");
        EducationLearningFlow flow=new EducationLearningFlow(mock(JdbcTemplate.class),JSON,catalog);
        assertEquals(original,flow.snapshot(Map.of("lesson_id","graded-3-math","lesson_snapshot",original.toString())));
        JsonNode selected=review("graded-3-math",1);
        assertEquals(selected,flow.snapshot(Map.of("lesson_id","graded-3-math","lesson_snapshot",selected.toString())));
    }
    @Test void dailyReviewTaskStoresTheSelectedSnapshotBeforeAnyRunStarts(){
        JdbcTemplate db=mock(JdbcTemplate.class);List<String> snapshots=new ArrayList<>();
        when(db.update(anyString(),any(Object[].class))).thenAnswer(call->{
            if(call.getArgument(0,String.class).contains("INSERT IGNORE INTO ai_edu_daily_task")){
                Object[] args=(Object[])call.getRawArguments()[1];
                assertEquals("REVIEW",args[7]);assertEquals("review-existing",args[9]);assertEquals(1L,args[10]);
                snapshots.add(args[11].toString());return 1;
            }
            return 0;
        });
        when(db.queryForList(contains("SELECT v.* FROM ai_edu_review"),any(Object[].class)))
            .thenReturn(List.of(new HashMap<>(Map.of("id","review-existing","item_type","LESSON","item_key","graded-3-math","schedule_revision",1L))));
        EducationLearningFlow flow=new EducationLearningFlow(db,JSON,catalog){
            @Override Map<String,Object> lockedProfile(String child){return Map.of("grade",3,"enabled",true,"cloud_consent",true);}
            @Override String stage(String child){return "PRIMARY";}
            @Override List<Map<String,Object>> rows(String child,String stage,java.sql.Date day){return List.of();}
            @Override Map<String,Object> one(String sql,Object... args){return Map.of("completed",1);}
        };
        flow.today(CHILD);assertEquals(List.of(review("graded-3-math",1).toString()),snapshots);
    }
    @Test void riddleSelectionAndAnswerKeysMatchAllFourAgeBands(){
        String[] ids={"preschool-riddles","primary-riddles","junior-riddles","high-riddles"};int[] grades={0,3,8,11};
        for(int i=0;i<grades.length;i++){
            assertEquals(ids[i],EducationRuntime.riddleLesson(grades[i]));catalog.suitable(ids[i],grades[i]);
            for(JsonNode step:catalog.lesson(ids[i]).path("steps")){
                assertFalse(step.path("hint").asText().isBlank());
                for(JsonNode answer:step.path("accepted"))assertEquals(100,EducationService.ruleScore(step,answer.asText()));
            }
        }
        for(int grade=0;grade<=12;grade++)catalog.suitable(EducationRuntime.riddleLesson(grade),grade);
        assertThrows(RuntimeException.class,()->EducationRuntime.riddleLesson(-1));assertThrows(RuntimeException.class,()->EducationRuntime.riddleLesson(13));
        assertThrows(RuntimeException.class,()->catalog.suitable("primary-riddles",0));assertThrows(RuntimeException.class,()->catalog.suitable("preschool-riddles",8));
    }
    private EducationService mockService(int grade){
        EducationService data=mock(EducationService.class);
        when(data.one(anyString(),any())).thenAnswer(call->call.getArgument(0,String.class).contains("ai_edu_profile")
            ?Map.of("grade",grade,"enabled",1,"cloud_consent",1,"revision",1,"updated_at","isolated")
            :Map.of("id",CHILD,"family_id","isolated-family"));
        return data;
    }
    private EducationRuntime runtime(EducationService data){return new EducationRuntime(data,catalog,mock(EducationAi.class),JSON,new EducationSpeech(catalog),new EducationLookupContext());}
    private Map<String,Object> run(String id){return Map.of("id","existing-run","status","ACTIVE","lesson_id",id,"title","Isolated test","subject","数学","cursor_index",0,"stepCount",1,"step",Map.of("title","题目","text","只用于软件测试","question","回答当前问题","kind","EXACT"));}
    @Test void publicRiddleVoiceRouteStartsTheSuitableCourseRatherThanPrimaryForEveryGrade(){
        for(int grade:new int[]{0,3,8,11}){
            EducationService data=mockService(grade);String id=EducationRuntime.riddleLesson(grade);
            when(data.startOrResumeDeviceLesson(CHILD,MAC,id)).thenReturn(Map.of("id","existing-run"));when(data.run(CHILD,"existing-run")).thenReturn(run(id));
            Map<?,?> result=(Map<?,?>)runtime(data).turn(Map.of("mac",MAC,"text","猜谜语","source","AUDIO"));
            assertEquals(true,result.get("handled"));assertTrue(result.get("reply").toString().contains("当前问题"));
            verify(data).startOrResumeDeviceLesson(CHILD,MAC,id);verify(data,never()).startDaily(anyString(),any(),anyString(),anyBoolean());
        }
    }
    @Test void continueReviewOnlyResumesExistingRunAndPreservesItsCurrentStep(){
        EducationService data=mockService(8);when(data.resumeDeviceReview(CHILD,MAC)).thenReturn(Map.of("id","existing-run"));when(data.run(CHILD,"existing-run")).thenReturn(run("graded-8-math"));
        Map<?,?> result=(Map<?,?>)runtime(data).turn(Map.of("mac",MAC,"text","继续复习","source","AUDIO"));
        assertEquals("existing-run",((Map<?,?>)result.get("mode")).get("runId"));
        verify(data).resumeDeviceReview(CHILD,MAC);verify(data,never()).startDaily(anyString(),any(),anyString(),anyBoolean());
        verify(data,never()).startOrResumeDeviceLesson(anyString(),anyString(),anyString());
    }
    @Test void noExistingReviewDoesNotCreateATaskOrClaimThereIsAReview(){
        EducationService data=mockService(8);
        when(data.resumeDeviceReview(CHILD,MAC)).thenReturn(null);
        Map<?,?> result=(Map<?,?>)runtime(data).turn(Map.of("mac",MAC,"text","继续复习","source","AUDIO"));
        assertTrue(result.get("reply").toString().contains("没有可继续的当前复习"));assertTrue(((Map<?,?>)result.get("mode")).isEmpty());
        verify(data).resumeDeviceReview(CHILD,MAC);verify(data,never()).startDaily(anyString(),any(),anyString(),anyBoolean());
        verify(data,never()).startOrResumeDeviceLesson(anyString(),anyString(),anyString());
    }
}
