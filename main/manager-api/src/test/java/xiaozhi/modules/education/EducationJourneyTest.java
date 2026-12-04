package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.extension.ExtendWith;
import xiaozhi.support.FreshEducationTestDatabase;
import org.springframework.test.util.ReflectionTestUtils;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

@ExtendWith(FreshEducationTestDatabase.class)
class EducationJourneyTest {
    EducationFlowTest f;EducationLearningFlow flow;EducationCatalog catalog;EducationCourseLibrary courses;
    final ObjectMapper json=new ObjectMapper();
    final String child=EducationFlowTest.CHILD,mac=EducationFlowTest.MAC;
    @BeforeEach void setup()throws Exception {
        f=new EducationFlowTest();f.setup();catalog=(EducationCatalog)ReflectionTestUtils.getField(f.data,"catalog");
        flow=new EducationLearningFlow(f.db,json,catalog);courses=new EducationCourseLibrary(f.db,json);
        ReflectionTestUtils.setField(catalog,"courseLibrary",courses);
        ReflectionTestUtils.setField(f.data,"learningFlow",flow);ReflectionTestUtils.setField(f.data,"courseLibrary",courses);
        ReflectionTestUtils.setField(f.data,"learningReports",new EducationReports(f.db,json,catalog));
        when(f.ai.grade(anyInt(),any(),anyString())).thenReturn(new EducationAi.Grade(100,"依据题目作答正确。","isolated-test"));
    }
    @AfterEach void close(){if(f!=null)f.close();}
    Map<String,Object> plan(List<String> lessons,int minutes){var created=(Map<String,Object>)f.data.savePlan(child,Map.of("title","基础学习","lessonIds",lessons,"minutes",minutes,"days",7,"dailyNewLimit",2,"dailyReviewLimit",2));f.data.publish(child,created.get("id").toString());return created;}
    Map<String,Object> start(){return f.data.startDaily(child,null,mac,false);}
    void finish(String run,int score){
        var snapshot=f.data.lessonForRun(child,run);
        for(int i=0;i<snapshot.path("steps").size();i++){
            var step=snapshot.path("steps").get(i);String answer=step.path("accepted").isEmpty()?"依据所学知识解释并举例。":step.path("accepted").get(0).asText();
            f.data.answer(child,run,Map.of("stepIndex",i,"eventId",UUID.randomUUID().toString(),"content",answer),"AUDIO");
            f.db.update("UPDATE ai_edu_answer SET ai_status='DONE',ai_score=? WHERE run_id=? AND step_index=?",score,run,i);
            f.data.advance(child,run);
        }
    }
    String dueReview(){f.data.review(child,"LESSON","graded-3-math","分数复习");f.db.update("UPDATE ai_edu_review SET due_at=DATE_SUB(CURRENT_TIMESTAMP,INTERVAL 1 DAY) WHERE child_id=?",child);return f.db.queryForObject("SELECT id FROM ai_edu_review WHERE child_id=?",String.class,child);}
    @Test void allTwelveGradesHaveThreeFoundationUnitsInEachSubject(){
        for(int grade=1;grade<=12;grade++){
            var lessons=catalog.lessons(grade).stream().filter(l->l.get("id").toString().startsWith("graded-")||l.get("id").toString().startsWith("unit-")).toList();assertEquals(9,lessons.size());
            for(var lesson:lessons){var snapshot=catalog.lesson(lesson.get("id").toString());assertEquals(grade,snapshot.path("minGrade").asInt());assertFalse(lesson.get("knowledgePoint").toString().isBlank());for(var step:snapshot.path("steps"))if("EXACT".equals(step.path("kind").asText()))assertEquals(100,EducationService.ruleScore(step,step.path("accepted").get(0).asText()));}
        }
    }
    @Test void dailyVoiceAndWebRequestsReuseOneRunAndPersistAcrossMidnight(){
        plan(List.of("graded-3-math","unit-3-math-2"),20);
        var first=start();String id=first.get("id").toString();assertEquals(id,start().get("id"));
        assertEquals(1,f.db.queryForObject("SELECT COUNT(*) FROM ai_edu_run",Integer.class));
        flow.clock=Clock.offset(flow.clock,Duration.ofDays(1));var tasks=(List<?>)flow.today(child).get("tasks");assertFalse(tasks.isEmpty());
        assertEquals(0,f.db.queryForObject("SELECT COUNT(*) FROM ai_edu_daily_task WHERE study_day<CURRENT_DATE AND status='READY'",Integer.class));
    }
    @Test void threeSchoolStagesSelectTheirActualGradeAndBlockOldTasks(){
        for(int grade:List.of(3,8,11)){
            f.data.saveProfile(child,Map.of("grade",grade,"semester","上","textbook","原创基础","enabled",true,"cloudConsent",true,"retentionDays",30));
            var run=start();assertNotNull(run);assertEquals(grade,EducationService.number(run.get("grade")));assertTrue(run.get("lesson_id").toString().contains("-"+grade+"-"));
        }
    }
    @Test void simplifiedVoiceTextMatchesTheActualCardAndDoesNotAnswerTheQuestion(){
        plan(List.of("unit-3-math-2"),10);var run=start();
        var response=f.turn("简单一点",Map.of("kind","lesson","runId",run.get("id"),"stepIndex",0));
        assertEquals(response.get("reply"),((Map<?,?>)response.get("card")).get("text"));
        assertEquals(0,f.db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));assertEquals(1,f.db.queryForObject("SELECT COUNT(*) FROM ai_edu_teaching_event",Integer.class));
        var repeated=f.data.teach(child,run.get("id").toString(),"给个提示","same-event");assertEquals(repeated,f.data.teach(child,run.get("id").toString(),"给个提示","same-event"));
    }
    @Test void completedReviewAutomaticallySchedulesTheNextDateExactlyOnce(){
        String review=dueReview();var run=f.data.startDaily(child,null,mac,true);assertEquals("REVIEW",run.get("purpose"));finish(run.get("id").toString(),100);
        var before=f.db.queryForMap("SELECT * FROM ai_edu_review WHERE id=?",review);assertEquals(2,before.get("interval_days"));assertEquals("REVIEWED",before.get("status"));
        flow.reconcile(run.get("id").toString());assertEquals(before,f.db.queryForMap("SELECT * FROM ai_edu_review WHERE id=?",review));
        assertNull(f.data.startDaily(child,null,mac,true));
    }
    @Test void pendingAssessmentCannotBecomeMasteryAndGuardianCorrectionsKeepHistory(){
        String review=dueReview();var run=f.data.startDaily(child,null,mac,true);String id=run.get("id").toString();finish(id,50);
        assertEquals(1,f.db.queryForObject("SELECT interval_days FROM ai_edu_review WHERE id=?",Integer.class,review));
        var answers=f.db.queryForList("SELECT id,content FROM ai_edu_answer WHERE run_id=?",id);
        for(var a:answers)f.data.correct(child,a.get("id").toString(),Map.of("content",a.get("content"),"humanScore",100));
        assertEquals(2,f.db.queryForObject("SELECT interval_days FROM ai_edu_review WHERE id=?",Integer.class,review));
        assertEquals(answers.size(),f.db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer_history",Integer.class));
        flow.reconcile(id);assertEquals(2,f.db.queryForObject("SELECT interval_days FROM ai_edu_review WHERE id=?",Integer.class,review));
    }
    @Test void laterGuardianSchedulingCannotBeOverwrittenByAnOldScoringCallback(){
        String review=dueReview();var run=f.data.startDaily(child,null,mac,true);String id=run.get("id").toString();finish(id,100);
        f.data.reviewed(child,review,Map.of("mastered",false));var schedule=f.db.queryForMap("SELECT * FROM ai_edu_review WHERE id=?",review);
        f.db.update("UPDATE ai_edu_answer SET revision=revision+1 WHERE run_id=?",id);flow.reconcile(id);assertEquals(schedule,f.db.queryForMap("SELECT * FROM ai_edu_review WHERE id=?",review));
    }
    @Test void reviewCompletionDoesNotCountAsNewPlanProgress(){
        dueReview();var plan=plan(List.of("graded-3-math"),20);var review=f.data.startDaily(child,null,mac,true);finish(review.get("id").toString(),100);
        assertEquals(0L,f.data.activePlan(child,plan.get("id"),f.data.currentAgeStage(child)).get("completed_count"));
        var next=start();assertEquals("NEW",next.get("purpose"));finish(next.get("id").toString(),100);
        assertEquals(1L,f.data.activePlan(child,plan.get("id"),f.data.currentAgeStage(child)).get("completed_count"));
    }
    Map<String,Object> course(){
        var step=Map.of("title","理解","text","3加2等于5。","simple","把3个和2个放一起，数一数。","hint","可以用小棒数。","question","3加2等于几？","kind","EXACT","accepted",List.of("5"),"rubric","回答5正确。");
        return new HashMap<>(Map.of("title","自编加法","unit","加法","knowledgePoint","合并数量","subject","数学","source","家庭原创","semester","上","minutes",6,"steps",List.of(step,step)));
    }
    @Test void publishedCourseChangesDoNotRewriteAnExistingRunAndDraftsUseVersions(){
        var body=course();var saved=(Map<String,Object>)f.data.saveCourseWeb(child,body);String id=saved.get("id").toString();
        f.data.publishCourseWeb(child,id,Map.of("revision",1,"reviewed",true));var run=(Map<String,Object>)f.data.startWeb(child,Map.of("lessonId",id));
        body.put("id",id);body.put("revision",1);body.put("title","修订标题");f.data.saveCourseWeb(child,body);
        assertThrows(RuntimeException.class,()->f.data.saveCourseWeb(child,body));f.data.publishCourseWeb(child,id,Map.of("revision",2,"reviewed",true));
        assertEquals("自编加法",f.data.run(child,run.get("id").toString()).get("title"));assertEquals("修订标题",catalog.lesson(id).path("title").asText());
        f.security.when(xiaozhi.modules.security.user.SecurityUser::getUserId).thenReturn(2L);
        assertThrows(RuntimeException.class,()->f.data.coursesWeb(child));assertThrows(RuntimeException.class,()->f.data.answerDetail(child,"x"));
    }
    @Test void reportsSeparateCompletedWorkFromKnowledgeAndRespectFamilyPermission(){
        plan(List.of("graded-3-math"),10);var run=start();finish(run.get("id").toString(),50);
        var report=(Map<?,?>)f.data.learningReport(child,"current",7,"");var summary=(Map<?,?>)report.get("summary");assertEquals(1,summary.get("completedLessons"));assertEquals(0,summary.get("masteredRuns"));assertEquals(1,summary.get("needsPractice"));
        f.security.when(xiaozhi.modules.security.user.SecurityUser::getUserId).thenReturn(2L);assertThrows(RuntimeException.class,()->f.data.learningReport(child,"current",7,""));
    }
    @Test void simultaneousDailyStartsUseOneDatabaseTransactionAndOneRun()throws Exception{
        plan(List.of("graded-3-math"),10);
        var manager=new org.springframework.jdbc.datasource.DataSourceTransactionManager(f.db.getDataSource());
        var pool=java.util.concurrent.Executors.newFixedThreadPool(4);
        try{
            var jobs=new ArrayList<java.util.concurrent.Future<String>>();
            for(int i=0;i<4;i++)jobs.add(pool.submit(()->new org.springframework.transaction.support.TransactionTemplate(manager).execute(tx->start().get("id").toString())));
            var ids=new HashSet<String>();for(var job:jobs)ids.add(job.get(20,java.util.concurrent.TimeUnit.SECONDS));
            assertEquals(1,ids.size());assertEquals(1,f.db.queryForObject("SELECT COUNT(*) FROM ai_edu_run",Integer.class));
        }finally{pool.shutdownNow();}
    }
    @Test void aFinishedReviewWaitsForReliableAssessmentBeforeRescheduling(){
        String review=dueReview();var run=f.data.startDaily(child,null,mac,true);String id=run.get("id").toString();
        var steps=f.data.lessonForRun(child,id).path("steps");
        for(int i=0;i<steps.size();i++){f.data.answer(child,id,Map.of("stepIndex",i,"eventId","pending-"+i,"content","等待核对的回答"),"AUDIO");f.data.advance(child,id);}
        assertEquals(1,f.db.queryForObject("SELECT interval_days FROM ai_edu_review WHERE id=?",Integer.class,review));
        assertEquals("WAITING",f.db.queryForObject("SELECT status FROM ai_edu_daily_task WHERE run_id=?",String.class,id));
        assertNull(f.data.startDaily(child,null,mac,true));
        f.db.update("UPDATE ai_edu_answer SET ai_status='DONE',ai_score=100 WHERE run_id=?",id);flow.reconcile(id);
        assertEquals(2,f.db.queryForObject("SELECT interval_days FROM ai_edu_review WHERE id=?",Integer.class,review));
    }
    @Test void aWithdrawnLearningSettingRejectsAnInFlightTeachingExplanation()throws Exception{
        plan(List.of("graded-3-math"),10);var run=start();
        when(f.ai.explain(anyInt(),any(),anyString())).thenAnswer(call->{f.settings(false);return "过期讲解";});
        assertThrows(RuntimeException.class,()->f.data.teach(child,run.get("id").toString(),"为什么这样算","withdrawn-help"));
        assertEquals(0,f.db.queryForObject("SELECT COUNT(*) FROM ai_edu_teaching_event",Integer.class));
    }
    @Test void aFailedAssessmentProvidesSmallerStepsOnTheNextReview(){
        dueReview();var first=f.data.startDaily(child,null,mac,true);String id=first.get("id").toString();finish(id,50);
        flow.clock=Clock.offset(flow.clock,Duration.ofDays(2));
        var next=f.data.startDaily(child,null,mac,true);assertNotNull(next);assertEquals(1,next.get("supportLevel"));
        assertTrue(((Map<?,?>)next.get("step")).get("text").toString().startsWith("先看"));
    }
}
