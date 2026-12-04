package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.util.*;
import org.junit.jupiter.api.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

/** Real runtime routing with substituted data methods; no DB, model or service. */
class EducationReconnectRoutingRepairTest {
    static final String CHILD="a".repeat(32),RUN="b".repeat(32),PLAN="c".repeat(32),MAC="02:00:00:00:00:31";
    EducationService data;EducationRuntime runtime;JsonNode lesson;
    Map<String,Object> profile,run;
    @BeforeEach void setup()throws Exception{
        var json=new ObjectMapper();var catalog=new EducationCatalog(json){@Override JsonNode onlineEnglish(String q){throw new AssertionError("No network in offline routing checks");}};
        data=mock(EducationService.class);
        runtime=new EducationRuntime(data,catalog,mock(EducationAi.class),json,new EducationSpeech(catalog),new EducationLookupContext());
        lesson=catalog.lesson("unit-3-math-2");
        profile=new HashMap<>(Map.of("grade",3,"enabled",1,"cloud_consent",1,"revision",1,"active_plan_id",PLAN,"updated_at","offline"));
        when(data.one("SELECT c.id,c.family_id FROM ai_monitor_child c JOIN ai_device d ON d.agent_id=BINARY c.agent_id WHERE d.mac_address=? AND c.state<>'DELETED' LIMIT 1",MAC)).thenReturn(Map.of("id",CHILD,"family_id","d".repeat(32)));
        when(data.one("SELECT * FROM ai_edu_profile WHERE child_id=?",CHILD)).thenReturn(profile);
        when(data.currentAgeStage(CHILD)).thenReturn("10-13");
        run=new HashMap<>(Map.of("id",RUN,"status","ACTIVE","grade",3,"plan_id",PLAN,"cursor_index",0,
            "lesson_id","unit-3-math-2","subject","数学","title","offline course","stepCount",3));
        cursor(0);
        when(data.run(CHILD,RUN)).thenAnswer(_invocation->run);
        when(data.lessonForRun(CHILD,RUN)).thenReturn(lesson);
        when(data.teach(eq(CHILD),eq(RUN),anyString(),anyString())).thenAnswer(_invocation->Map.of("text",lesson.path("steps").get((Integer)run.get("cursor_index")).path("simple").asText()));
        when(data.answer(eq(CHILD),eq(RUN),anyMap(),eq("AUDIO"))).thenAnswer(invocation->{
            var request=(Map<?,?>)invocation.getArgument(2);return Map.of("content",request.get("content"));});
    }
    void cursor(int index){
        run.put("cursor_index",index);
        if(index<3)run.put("step",new ObjectMapper().convertValue(lesson.path("steps").get(index),Map.class));
        else run.remove("step");
    }
    Map<String,Object> turn(String text,boolean reconnect){
        var mode=new HashMap<String,Object>(Map.of("kind","lesson","runId",RUN,"stepIndex",0));
        if(reconnect)mode.put("reconnectedLesson",true);
        return (Map<String,Object>)runtime.turn(Map.of("mac",MAC,"text",text,"source","AUDIO","eventId","e".repeat(32),"mode",mode));
    }
    void noAnswerWrites(){
        verify(data,never()).answer(anyString(),anyString(),anyMap(),anyString());
        verify(data,never()).reviseVoice(anyString(),anyString(),anyString());
    }
    @Test void missingNumericValueRequiresRepetitionWithoutSaving(){
        var reply=turn("我的答案是我",false);
        assertTrue(reply.get("reply").toString().contains("数值答案"));noAnswerWrites();
        var pages=(List<?>)((Map<?,?>)reply.get("card")).get("pages");
        assertEquals("问题："+lesson.path("steps").get(0).path("question").asText(),pages.getLast());
        assertEquals(0,run.get("cursor_index"));
    }
    @Test void numericPhrasesWithUnitsKeepTheirOriginalContent(){
        turn("我的答案是16厘米",false);
        verify(data).answer(eq(CHILD),eq(RUN),argThat(body->"我的答案是16厘米".equals(body.get("content"))),eq("AUDIO"));
    }
    @Test void firstReconnectedAnswerRefreshesTheQuestionInsteadOfWritingToANewerStep(){
        cursor(1);var reply=turn("我的答案是十六",true);
        assertTrue(reply.get("reply").toString().startsWith("连接已恢复，先确认当前题目。"));
        assertEquals(1,((Map<?,?>)reply.get("mode")).get("stepIndex"));
        assertFalse(((Map<?,?>)reply.get("mode")).containsKey("reconnectedLesson"));
        noAnswerWrites();verify(data,never()).advance(anyString(),anyString());
    }
    @Test void reconnectedSimplificationUsesTheActualQuestionAndDoesNotAdvance(){
        cursor(1);var reply=turn("请帮我讲简单一点吧",true);
        assertEquals(lesson.path("steps").get(1).path("simple").asText(),reply.get("reply"));
        assertEquals(1,((Map<?,?>)reply.get("mode")).get("stepIndex"));
        var pages=(List<?>)((Map<?,?>)reply.get("card")).get("pages");
        assertEquals("问题："+lesson.path("steps").get(1).path("question").asText(),pages.getLast());
        noAnswerWrites();verify(data,never()).advance(anyString(),anyString());
    }
    @Test void changedGradeOrPlanCannotReplayOldContent(){
        profile.put("grade",8);var reply=turn("简单一点",true);
        assertEquals(Map.of(),reply.get("mode"));assertEquals(Map.of(),reply.get("card"));
        profile.put("grade",3);profile.put("active_plan_id","f".repeat(32));reply=turn("简单一点",true);
        assertEquals(Map.of(),reply.get("mode"));assertEquals(Map.of(),reply.get("card"));
        noAnswerWrites();verify(data,never()).teach(anyString(),anyString(),anyString(),anyString());
    }
    @Test void completedRunCannotBeReopenedByAReconnectionHint(){
        run.put("status","COMPLETED");cursor(3);var reply=turn("我的答案是16",true);
        assertEquals(Map.of(),reply.get("mode"));assertTrue(reply.get("reply").toString().contains("已经完成"));
        noAnswerWrites();verify(data,never()).advance(anyString(),anyString());
    }
}
