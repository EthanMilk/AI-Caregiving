package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.util.*;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.extension.ExtendWith;
import xiaozhi.support.FreshEducationTestDatabase;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.modules.security.user.SecurityUser;
import org.mockito.MockedStatic;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

/** Runs only when explicitly pointed at this task's isolated local test schema. */
@ExtendWith(FreshEducationTestDatabase.class)
class EducationFlowTest {
    static final String FAMILY="f".repeat(32),OTHER="e".repeat(32),CHILD="c".repeat(32),OTHER_CHILD="b".repeat(32),MAC="30:ed:a0:2b:76:d0";
    JdbcTemplate db;EducationService data;EducationRuntime runtime;EducationAi ai;MockedStatic<SecurityUser> security;
    @BeforeEach void setup()throws Exception{
        db=FreshEducationTestDatabase.currentTemplate();
        FreshEducationTestDatabase.beforeDestructiveSetup(db);
        db.update("DELETE FROM ai_monitor_family");db.update("DELETE FROM ai_device");db.update("DELETE FROM ai_agent");
        db.update("INSERT INTO ai_monitor_family VALUES(?,'isolated adult simulation',1),(?,'other test family',2)",FAMILY,OTHER);
        db.update("INSERT INTO ai_monitor_member VALUES(?,1,'OWNER'),(?,2,'OWNER'),(?,3,'VIEWER')",FAMILY,OTHER,FAMILY);
        db.update("INSERT INTO ai_monitor_child VALUES(?,?, 'adult simulation','2014-01-01',?,'EDUCATION_ONLY'),(?,?,'other simulation','2012-01-01',NULL,'EDUCATION_ONLY')",CHILD,FAMILY,"a".repeat(32),OTHER_CHILD,OTHER);
        db.update("INSERT INTO ai_agent VALUES(?,1)","a".repeat(32));db.update("INSERT INTO ai_device VALUES(?,?,?)","d".repeat(32),"a".repeat(32),MAC);
        var mapper=new ObjectMapper();var catalog=new EducationCatalog(mapper){@Override JsonNode onlineEnglish(String q){return null;}};
        ai=mock(EducationAi.class);when(ai.grade(anyInt(),any(),anyString())).thenReturn(new EducationAi.Grade(85,"依据本题作答给出建议，可以再补充一个具体例子。","test-model"));
        data=new EducationService(db,mapper,catalog,ai);runtime=new EducationRuntime(data,catalog,ai,mapper,new EducationSpeech(catalog),new EducationLookupContext());
        org.springframework.test.util.ReflectionTestUtils.setField(data,"familyReading",new FamilyReadingLibrary(db,mapper));
        security=mockStatic(SecurityUser.class);security.when(SecurityUser::getUserId).thenReturn(1L);
        settings(true);
    }
    void settings(boolean active){data.saveProfile(CHILD,new HashMap<>(Map.of("grade",3,"semester","上","textbook","isolated test","enabled",active,"cloudConsent",true,"retentionDays",7)));}
    @AfterEach void close(){if(security!=null)security.close();if(data!=null)data.stop();}
    Map<String,Object> input(String text,Map<String,Object> mode){return new HashMap<>(Map.of("mac",MAC,"text",text,"eventId",EducationService.id(),"mode",mode,"source","AUDIO","childId",OTHER_CHILD));}
    Map<String,Object> turn(String text,Map<String,Object> mode){return (Map<String,Object>)runtime.turn(input(text,mode));}
    Map<String,Object> start(){return (Map<String,Object>)data.startWeb(CHILD,Map.of("lessonId","primary-pinyin"));}
    @Test void spokenReviewStartsTheBoundChildsDueLessonWithoutMarkingItMastered(){
        data.review(CHILD,"LESSON","graded-3-math","认识分数");
        db.update("UPDATE ai_edu_review SET due_at=TIMESTAMPADD(DAY,-1,CURRENT_TIMESTAMP(3)) WHERE child_id=?",CHILD);
        var before=db.queryForMap("SELECT * FROM ai_edu_review WHERE child_id=?",CHILD);
        var started=turn("开始复习。",Map.of());
        var mode=(Map<String,Object>)started.get("mode");
        assertEquals("lesson",mode.get("kind"));
        var run=data.run(CHILD,mode.get("runId").toString());
        assertEquals("graded-3-math",run.get("lesson_id"));
        assertEquals(MAC,run.get("device_mac"));
        assertEquals(CHILD,run.get("child_id"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer WHERE run_id=?",Integer.class,run.get("id")));
        assertEquals(before,db.queryForMap("SELECT * FROM ai_edu_review WHERE child_id=?",CHILD));
        var resumed=turn("请开始今天的复习",Map.of());
        assertEquals(run.get("id"),((Map<?,?>)resumed.get("mode")).get("runId"));
    }
    @Test void spokenReviewShowsNoDueItemsAndKeepsOtherAgesFamiliesAndFutureDatesOut(){
        data.review(CHILD,"LESSON","graded-3-math","认识分数");
        security.when(SecurityUser::getUserId).thenReturn(2L);
        data.saveProfile(OTHER_CHILD,Map.of("grade",3,"semester","上","textbook","isolated test","enabled",true,"cloudConsent",true,"retentionDays",7));
        security.when(SecurityUser::getUserId).thenReturn(1L);
        db.update("INSERT INTO ai_edu_review(id,child_id,item_type,item_key,title,due_at,age_stage) VALUES(?,?,'LESSON','graded-3-math','别人的课',TIMESTAMPADD(DAY,-1,CURRENT_TIMESTAMP(3)),'10-13'),(?,?,'LESSON','primary-math','旧年龄课',TIMESTAMPADD(DAY,-1,CURRENT_TIMESTAMP(3)),'6-9')",
            "1".repeat(32),OTHER_CHILD,"2".repeat(32),CHILD);
        var before=db.queryForList("SELECT * FROM ai_edu_review ORDER BY id");
        var result=turn("今天复习什么？",Map.of());
        assertEquals("今日复习",((Map<?,?>)result.get("card")).get("title"));
        assertTrue(result.get("reply").toString().startsWith("今天还没有到期的复习。"));
        assertTrue(result.get("reply").toString().contains("下一次复习安排在"));
        assertEquals(Map.of(),result.get("mode"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_run",Integer.class));
        assertEquals(before,db.queryForList("SELECT * FROM ai_edu_review ORDER BY id"));
    }
    @Test void reviewEntryRequiresAnExactPositiveRequestAndEnabledLearning(){
        for(String value:List.of("开始复习","请帮我开始今天的复习","今天复习什么","查看今天的复习安排")){
            assertTrue(LearningIntents.action("reviewStart",value),value);
            assertTrue(LearningIntents.candidate(value),value);
        }
        for(String value:List.of("不要开始复习","先不要开始今天的复习","开始复习是什么意思","他说开始复习","今天复习什么是什么意思"))
            assertFalse(LearningIntents.action("reviewStart",value),value);
        var negative=turn("不要开始复习",Map.of());
        assertEquals("",negative.get("reply"));
        settings(false);
        assertTrue(turn("开始复习",Map.of()).get("reply").toString().contains("学习功能还没有开启"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_run",Integer.class));
    }
    @Test void englishDictionaryModuleEntryKeepsASplitLookupLocal(){
        assertFalse(EnglishSpeech.meaningQuestion("苹果怎么说").explicitEnglish());
        for(String entry:List.of("英语单词","英语词典","英文词典","打开英语词典","请帮我查英语单词","查英文单词")){
            assertTrue(LearningIntents.candidate(entry),entry);
            var waiting=turn(entry,Map.of());
            assertEquals("想查哪个英文单词",((Map<?,?>)waiting.get("card")).get("title"));
            var mode=(Map<String,Object>)waiting.get("mode");
            assertEquals(true,mode.get("awaitingEnglish"));
            var found=turn("苹果怎么说",mode);
            assertEquals("apple",((Map<?,?>)found.get("mode")).get("query"));
        }
        for(String negative:List.of("不要查英语单词","别打开英语词典","我不想查英语单词","英语单词很好玩")){
            assertFalse(LearningIntents.action("englishDictionaryEntry",negative),negative);
            assertFalse(LearningIntents.candidate(negative),negative);
        }
    }
    @Test void aDifferentImplicitAnswerDoesNotFalselyReadBackTheOldOneAsNewSpeech(){
        var mode=(Map<String,Object>)turn("学习数学",Map.of()).get("mode");
        var first=(Map<String,Object>)turn("四分之一",mode).get("mode");
        var open=(Map<String,Object>)turn("下一题",first).get("mode");
        String original="把一个苹果平均分成四份，取其中一份，就是四分之一。";
        String changed="把一个西瓜平均分成四份，取其中一份也是四分之一。";
        var answered=(Map<String,Object>)turn(original,open).get("mode");
        var retained=turn(changed,answered);
        assertEquals("已保存的回答",((Map<?,?>)retained.get("card")).get("title"));
        assertEquals(original,((Map<?,?>)retained.get("card")).get("text"));
        assertFalse(retained.get("reply").toString().contains("我听到的是"));
        var saved=(Map<?,?>)data.run(CHILD,answered.get("runId").toString()).get("answer");
        assertEquals(original,saved.get("content"));
        assertEquals("AUDIO",saved.get("source"));
        var retry=(Map<String,Object>)turn("重新回答",(Map<String,Object>)retained.get("mode")).get("mode");
        var revised=turn(changed,retry);
        assertEquals(changed,((Map<?,?>)revised.get("card")).get("text"));
        var current=(Map<?,?>)data.run(CHILD,answered.get("runId").toString()).get("answer");
        assertEquals("AUDIO_REVISED",current.get("source"));
    }
    @Test void threeYearOldEducationOnlyProfileCanPlanAndAnswerPreschoolActivities(){
        String birth=java.time.LocalDate.now(xiaozhi.modules.monitor.ChildAgeStages.ZONE).minusYears(3).minusDays(1).toString();
        var created=(Map<?,?>)data.createChild(FAMILY,Map.of("birthDate",birth,"nickname","isolated adult preschool simulation"));
        String child=created.get("id").toString();
        data.saveProfile(child,Map.of("grade",0,"semester","上","textbook","学前听说与数感","enabled",true,"cloudConsent",true,"retentionDays",7));
        var workspace=(Map<?,?>)data.workspace(child,"current");
        assertEquals(0,((Map<?,?>)workspace.get("profile")).get("grade"));
        assertEquals(0,workspace.get("suggestedGrade"));
        assertEquals(3,((List<?>)workspace.get("lessons")).size());
        assertEquals("3-5",workspace.get("current_age_stage"));
        var plan=(Map<?,?>)data.savePlan(child,Map.of("title","isolated preschool plan","lessonIds",List.of("preschool-math-counting"),"minutes",3,"days",1));
        data.publish(child,plan.get("id").toString());
        var run=(Map<?,?>)data.startWeb(child,Map.of("lessonId","preschool-math-counting"));
        data.answerWeb(child,run.get("id").toString(),Map.of("eventId","preschool-two-apples","content","两个苹果","stepIndex",0));
        var answer=(Map<?,?>)data.run(child,run.get("id").toString()).get("answer");
        assertEquals(100,EducationService.number(answer.get("rule_score")));
        assertThrows(RuntimeException.class,()->data.startWeb(child,Map.of("lessonId","graded-3-math")));
        assertEquals("EDUCATION_ONLY",data.child(child,false).get("state"));
    }
    @Test void openCourseAnswerIsGradedAgainstTheActualPrecedingKnowledge()throws Exception{
        var started=(Map<?,?>)data.startWeb(CHILD,Map.of("lessonId","graded-3-math"));
        String run=started.get("id").toString();
        data.answerWeb(CHILD,run,Map.of("eventId","class-context-first","content","四分之一","stepIndex",0));
        data.gradeNext();data.advanceWeb(CHILD,run);
        data.answerWeb(CHILD,run,Map.of("eventId","class-context-open","content","把一个西瓜平均分成四份，取一份也是四分之一。","stepIndex",1));
        data.gradeNext();
        var captured=org.mockito.ArgumentCaptor.forClass(JsonNode.class);
        verify(ai,times(2)).grade(eq(3),captured.capture(),anyString());
        JsonNode open=captured.getAllValues().getLast();
        assertEquals("OPEN",open.path("kind").asText());
        assertTrue(open.path("contextText").asText().contains("四分之一"));
        assertTrue(EducationCatalog.learningText(open).contains("分母"));
    }
    @Test void mathRecognitionLanguageSurvivesAnswersAndCorrectionsWithoutChangingEnglishLessons(){
        var math=(Map<String,Object>)turn("学习数学",Map.of()).get("mode");
        assertEquals("zh",math.get("asrLanguage"));
        assertEquals("graded-3-math",data.run(CHILD,math.get("runId").toString()).get("lesson_id"));
        var first=(Map<String,Object>)turn("三分之一",math).get("mode");
        assertEquals("zh",first.get("asrLanguage"));
        var revised=(Map<String,Object>)turn("重新回答",first).get("mode");
        assertEquals("zh",revised.get("asrLanguage"));
        var result=turn("四分之一",revised);
        assertEquals("四分之一",((Map<?,?>)result.get("card")).get("text"));
        var answered=(Map<String,Object>)result.get("mode");
        assertEquals("zh",answered.get("asrLanguage"));
        var english=(Map<?,?>)turn("学习英语",Map.of()).get("mode");
        assertEquals("auto",english.get("asrLanguage"));
        assertEquals("graded-3-english",data.run(CHILD,english.get("runId").toString()).get("lesson_id"));
    }
    @Test void mixedClauseStrokeRequestDoesNotShowAnInventedWord(){
        var mode=(Map<String,Object>)turn("查询明天",Map.of()).get("mode");
        var result=turn("因为事实确实如此，看这个字的笔顺。",mode);
        assertEquals("确认汉字",((Map<?,?>)result.get("card")).get("title"));
        assertNull(((Map<?,?>)result.get("mode")).get("query"));
        assertEquals(true,((Map<?,?>)result.get("mode")).get("awaitingCharacter"));
    }
    @Test void numericQuestionRejectsUnrelatedSpeechButAcceptsWrongNumbersAndExplicitCorrections(){
        var mode=(Map<String,Object>)turn("学习数学",Map.of()).get("mode");
        var ignored=turn("旁边正在播放另一段故事",mode);
        assertEquals("等待你的答案",((Map<?,?>)ignored.get("card")).get("title"));
        assertNull(data.run(CHILD,mode.get("runId").toString()).get("answer"));
        var wrong=turn("三分之一",mode);
        assertEquals("三分之一",((Map<?,?>)wrong.get("card")).get("text"));
        var corrected=turn("我的答案是四分之一",(Map<String,Object>)wrong.get("mode"));
        assertEquals("我的答案是四分之一",((Map<?,?>)corrected.get("card")).get("text"));
        var saved=(Map<?,?>)data.run(CHILD,mode.get("runId").toString()).get("answer");
        assertEquals("AUDIO_REVISED",saved.get("source"));
        assertEquals(100,EducationService.number(saved.get("rule_score")));
        var next=(Map<String,Object>)turn("下一题",(Map<String,Object>)corrected.get("mode")).get("mode");
        assertEquals("说说你的想法",((Map<?,?>)turn("会会。",next).get("card")).get("title"));
        assertNull(data.run(CHILD,mode.get("runId").toString()).get("answer"));
    }
    @Test void offlinePacksAreSmallAndViewsAreIdempotentWithoutChangingBookmarks()throws Exception{
        var offline=new EducationOffline(data,new EducationCatalog(new ObjectMapper()),db,new ObjectMapper());
        var pack=(Map<String,Object>)offline.pack(CHILD);
        assertEquals(9,((List<?>)pack.get("lessons")).size());
        assertTrue(new ObjectMapper().writeValueAsBytes(pack).length<131072);
        assertFalse(pack.containsKey("nickname"));
        var request=Map.<String,Object>of("scope",pack.get("scope"),"grant",pack.get("grant"),"revision",pack.get("revision"),"ageStage",pack.get("ageStage"),"events",List.of(Map.of("id","software-offline-event-1","kind","LESSON","item","graded-3-math","index",0)));
        offline.sync(CHILD,request);offline.sync(CHILD,request);
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_offline_view WHERE child_id=?",Integer.class,CHILD));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_bookmark WHERE child_id=?",Integer.class,CHILD));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer WHERE child_id=?",Integer.class,CHILD));
    }
    @Test void offlineImportRejectsWrongFamilyOldGradeAndForeignBook()throws Exception{
        var offline=new EducationOffline(data,new EducationCatalog(new ObjectMapper()),db,new ObjectMapper());
        assertThrows(RuntimeException.class,()->offline.pack(OTHER_CHILD));
        var pack=(Map<String,Object>)offline.pack(CHILD);
        var request=Map.<String,Object>of("scope",pack.get("scope"),"grant",pack.get("grant"),"revision",pack.get("revision"),"ageStage",pack.get("ageStage"),"events",List.of(Map.of("id","software-offline-event-1","kind","BOOK","item","private-book","index",0)));
        assertThrows(RuntimeException.class,()->offline.sync(CHILD,request));
        db.update("UPDATE ai_edu_profile SET grade=4 WHERE child_id=?",CHILD);
        assertThrows(RuntimeException.class,()->offline.sync(CHILD,request));
    }
    Map<String,Object> offlineRequest(Map<String,Object>pack,List<Map<String,Object>>events){return Map.of("scope",pack.get("scope"),"grant",pack.get("grant"),"revision",pack.get("revision"),"ageStage",pack.get("ageStage"),"events",events);}
    @Test void issuedOfflinePackCanSyncAfterGradeChangeButNotAfterErasure()throws Exception{
        var offline=new EducationOffline(data,new EducationCatalog(new ObjectMapper()),db,new ObjectMapper());
        var pack=(Map<String,Object>)offline.pack(CHILD);
        var request=offlineRequest(pack,List.of(Map.of("id","offline-old-grade-01","kind","LESSON","item","graded-3-math","index",1)));
        db.update("UPDATE ai_edu_profile SET grade=4 WHERE child_id=?",CHILD);
        assertDoesNotThrow(()->offline.sync(CHILD,request));
        assertEquals(pack.get("ageStage"),db.queryForObject("SELECT age_stage FROM ai_edu_offline_view WHERE child_id=?",String.class,CHILD));
        db.update("UPDATE ai_edu_profile SET cloud_consent=0 WHERE child_id=?",CHILD);assertThrows(RuntimeException.class,()->offline.sync(CHILD,request));
        db.update("UPDATE ai_edu_profile SET cloud_consent=1 WHERE child_id=?",CHILD);
        data.erase(CHILD);assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_offline_view WHERE child_id=?",Integer.class,CHILD));
        settings(true);var fresh=(Map<?,?>)offline.pack(CHILD);assertNotEquals(pack.get("grant"),fresh.get("grant"));
        assertThrows(RuntimeException.class,()->offline.sync(CHILD,request));
    }
    @Test void offlineEventConflictsRollBackTheEntireBatchAndExpiredGrantsCannotSync()throws Exception{
        var offline=new EducationOffline(data,new EducationCatalog(new ObjectMapper()),db,new ObjectMapper());
        var pack=(Map<String,Object>)offline.pack(CHILD);
        var transaction=new org.springframework.transaction.support.TransactionTemplate(new org.springframework.jdbc.datasource.DataSourceTransactionManager(db.getDataSource()));
        var request=offlineRequest(pack,List.of(Map.of("id","offline-collision-01","kind","LESSON","item","graded-3-math","index",0),Map.of("id","offline-collision-01","kind","LESSON","item","graded-3-math","index",1)));
        assertThrows(RuntimeException.class,()->transaction.execute(s->offline.sync(CHILD,request)));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_offline_view",Integer.class));
        db.update("UPDATE ai_edu_offline_pack SET expires_at=DATE_SUB(CURRENT_TIMESTAMP,INTERVAL 1 SECOND) WHERE id=?",pack.get("grant"));
        assertThrows(RuntimeException.class,()->offline.sync(CHILD,offlineRequest(pack,List.of())));
    }
    @Test void offlineGrantRegistryIsBoundedAcrossRepeatedGradesAndStages()throws Exception{
        var offline=new EducationOffline(data,new EducationCatalog(new ObjectMapper()),db,new ObjectMapper());Map<?,?> latest=null;
        for(int i=0;i<24;i++){
            db.update("UPDATE ai_edu_profile SET grade=? WHERE child_id=?",i%12+1,CHILD);
            db.update("UPDATE ai_monitor_child SET birth_date=? WHERE id=?",i<12?"2014-01-01":"2010-01-01",CHILD);
            latest=(Map<?,?>)offline.pack(CHILD);
        }
        assertEquals(16,db.queryForObject("SELECT COUNT(*) FROM ai_edu_offline_pack WHERE child_id=?",Integer.class,CHILD));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_offline_pack WHERE id=?",Integer.class,latest.get("grant")));
    }
    @Test void parallelOfflineSyncRetriesRemainIdempotentAndDoNotChangeScoresOrBookmarks()throws Exception{
        var offline=new EducationOffline(data,new EducationCatalog(new ObjectMapper()),db,new ObjectMapper());
        var pack=(Map<String,Object>)offline.pack(CHILD);
        var transaction=new org.springframework.transaction.support.TransactionTemplate(new org.springframework.jdbc.datasource.DataSourceTransactionManager(db.getDataSource()));
        var pool=java.util.concurrent.Executors.newFixedThreadPool(8);var jobs=new ArrayList<java.util.concurrent.Future<?>>();
        try{
            for(int i=0;i<32;i++){final int event=i%8;jobs.add(pool.submit(()->{try(var owner=mockStatic(SecurityUser.class)){owner.when(SecurityUser::getUserId).thenReturn(1L);return transaction.execute(s->offline.sync(CHILD,offlineRequest(pack,List.of(Map.of("id","offline-concurrent-"+event,"kind","LESSON","item","graded-3-math","index",event%2)))));}}));}
            for(var job:jobs)job.get(10,java.util.concurrent.TimeUnit.SECONDS);
        }finally{pool.shutdownNow();}
        assertEquals(8,db.queryForObject("SELECT COUNT(*) FROM ai_edu_offline_view WHERE child_id=?",Integer.class,CHILD));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer WHERE child_id=?",Integer.class,CHILD));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_bookmark WHERE child_id=?",Integer.class,CHILD));
    }
    @Test void planCountsCompletionAndRetryingPublicationKeepsOriginalProgress() {
        var previous=start();
        var plan=(Map<?,?>)data.savePlan(CHILD,Map.of("title","week goal","lessonIds",List.of("primary-pinyin"),"minutes",8,"days",14,"weeklyLessons",1));
        String id=plan.get("id").toString();
        data.publish(CHILD,id);
        db.update("UPDATE ai_edu_run SET status='COMPLETED' WHERE id=?",previous.get("id"));
        assertEquals(0L,data.activePlan(CHILD,id,data.currentAgeStage(CHILD)).get("completed_count"));
        var course=start();
        db.update("UPDATE ai_edu_run SET status='COMPLETED',updated_at=DATE_ADD(CURRENT_TIMESTAMP,INTERVAL 1 SECOND) WHERE id=?",course.get("id"));
        var before=data.activePlan(CHILD,id,data.currentAgeStage(CHILD));
        assertEquals(1L,before.get("completed_count"));
        assertEquals(1L,before.get("weekly_completed_count"));
        data.publish(CHILD,id);
        assertEquals(before.get("published_at"),data.activePlan(CHILD,id,data.currentAgeStage(CHILD)).get("published_at"));
    }
    @Test void repeatingVoiceStartAfterReconnectResumesTheSameLesson() {
        var first=turn("开始今天的课程",Map.of());
        var firstMode=(Map<?,?>)first.get("mode");
        var afterReconnect=(Map<?,?>)turn("开始今天的课程",Map.of()).get("mode");
        assertEquals(firstMode.get("runId"),afterReconnect.get("runId"));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_run",Integer.class));
    }
    @Test void completedPlanReplacesAnUnrelatedDictionaryScreenWithCourseStatus() {
        var plan=(Map<?,?>)data.savePlan(CHILD,Map.of("title","completed plan","lessonIds",List.of("primary-pinyin"),"minutes",8,"days",14,"weeklyLessons",1));
        data.publish(CHILD,plan.get("id").toString());
        var course=start();
        db.update("UPDATE ai_edu_run SET status='COMPLETED',updated_at=DATE_ADD(CURRENT_TIMESTAMP,INTERVAL 1 SECOND) WHERE id=?",course.get("id"));
        var result=turn("开始今天的课程",Map.of("kind","dictionary","query","apple"));
        assertTrue(result.get("reply").toString().contains("课程已经完成"));
        assertEquals(Map.of(),result.get("mode"));
        assertEquals("课程提示",((Map<?,?>)result.get("card")).get("title"));
        assertTrue(result.get("card").toString().contains("课程已经完成"));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_run",Integer.class));
    }
    @Test void negativeCourseAndRecordingCommandsCannotMutateLearning() {
        turn("不要开始今天的课程",Map.of());
        turn("请不要暂停学习记录",Map.of());
        turn("不要给我出一个谜语",Map.of());
        turn("给我出一个谜语是什么意思",Map.of());
        turn("他说给我出一个谜语",Map.of());
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_run",Integer.class));
        assertTrue(EducationService.flag(data.profile(CHILD).get("enabled")));
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.ValueSource(strings={"猜个谜语","给我出一个谜语","请出个谜语","请帮我出一个谜语吧"})
    void riddleHintsDoNotSubmitAnswersAndAChildCanTryAgain(String request){
        var first=turn(request,Map.of());
        assertTrue(first.get("reply").toString().contains("晴天收起来"));
        var mode=(Map<String,Object>)first.get("mode");
        assertEquals("zh",mode.get("asrLanguage"));
        assertEquals(2,mode.get("answerMinChars"));
        assertTrue(turn("提示一下",mode).get("reply").toString().contains("撑在头顶"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
        var wrong=turn("雨鞋",mode);
        assertTrue(wrong.get("reply").toString().contains("再想想"));
        var retry=turn("重新回答",(Map<String,Object>)wrong.get("mode"));
        assertEquals("请把这一题的回答重新说一遍。",retry.get("reply"));
        assertEquals("重新回答",((Map<?,?>)retry.get("card")).get("title"));
        assertTrue(((Map<?,?>)retry.get("card")).get("text").toString().contains("晴天收起来"));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
        var correct=turn("雨伞",(Map<String,Object>)retry.get("mode"));
        assertTrue(correct.get("reply").toString().contains("猜对了"));
        var next=turn("下一题",(Map<String,Object>)correct.get("mode"));
        assertTrue(next.get("reply").toString().contains("两条带子"));
    }
    @org.junit.jupiter.params.ParameterizedTest
    @org.junit.jupiter.params.provider.CsvSource({"语文,zh","英语,auto"})
    void subjectLanguageIsFrozenBeforeShortSpokenAnswers(String subject,String language){
        var result=turn("学习"+subject,Map.of());
        var mode=(Map<?,?>)result.get("mode");
        assertEquals("lesson",mode.get("kind"));
        assertEquals(language,mode.get("asrLanguage"));
    }
    @Test void rolePlayBranchesWithExplicitChoicesAndDoesNotCreateLearningAnswers(){
        var first=turn("开始互动故事",Map.of());
        var mode=(Map<String,Object>)first.get("mode");
        assertEquals("story",mode.get("kind"));
        assertEquals(first.get("reply"),turn("重听选项",mode).get("reply"));
        assertNotEquals(Boolean.TRUE,turn("我不选一",mode).get("handled"));
        assertTrue(turn("选一",mode).get("reply").toString().contains("折角"));
        assertTrue(turn("选二",mode).get("reply").toString().contains("失物篮"));
        var branch=turn("选一",mode);
        assertTrue(turn("我的复述是书页有折角",(Map<String,Object>)branch.get("mode")).get("reply").toString().contains("你提到了"));
        assertEquals(Map.of(),turn("退出故事",mode).get("mode"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void naturalStoryRequestsSwitchOutOfBookConfirmationAndLearningContexts(){
        for(String kind:List.of("book-confirm","library","read","dictionary","lesson")){
            for(String text:List.of("给我讲一个长一点的互动故事。","请给我讲个互动故事吧。","讲一个短一点的互动故事好吗？")){
                var result=turn(text,Map.of("kind",kind));
                var mode=(Map<?,?>)result.get("mode");
                assertEquals("story",mode.get("kind"),kind+": "+text);
                assertEquals(CHILD,mode.get("childId"));
                assertEquals("小松鼠的借书卡",((Map<?,?>)result.get("card")).get("title"));
                assertTrue(result.get("reply").toString().contains("选一"));
            }
        }
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void negatedOrQuotedStoryRequestsDoNotStartAnActivity(){
        for(String text:List.of("不要给我讲一个长一点的互动故事","我不想讲个互动故事","给我讲一个长一点的互动故事是什么意思")){
            assertFalse(LearningIntents.action("storyStart",text));
            var result=turn(text,Map.of("kind","book-confirm"));
            assertNotEquals("story",((Map<?,?>)result.getOrDefault("mode",Map.of())).get("kind"));
        }
    }
    @Test void spokenRetellingHomophoneIsScopedToAnExistingStoryBranch(){
        var first=turn("开始互动故事",Map.of());
        var mode=(Map<String,Object>)first.get("mode");
        var branch=(Map<String,Object>)turn("选一",mode).get("mode");
        assertTrue(turn("我的复数是书页有折角",branch).get("reply").toString().contains("你提到了"));
        assertTrue(turn("我来附述书页有折角",branch).get("reply").toString().contains("你提到了"));
        assertNotEquals(Boolean.TRUE,turn("我的复数是书页有折角",Map.of()).get("handled"));
        var typed=input("我的复数是书页有折角",branch);typed.put("source","TEXT");
        assertNotEquals(Boolean.TRUE,((Map<?,?>)runtime.turn(typed)).get("handled"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void gradeBandDeterminesWhichStoryIsOffered() {
        for(var sample:Map.of(8,"校园广播",11,"社区展览").entrySet()){
            data.saveProfile(CHILD,Map.of("grade",sample.getKey(),"semester","上","textbook","test","enabled",true,"cloudConsent",true,"retentionDays",7));
            var opening=turn("开始互动故事",Map.of());
            assertTrue(((Map<?,?>)opening.get("card")).get("title").toString().contains(sample.getValue()));
        }
    }
    @Test void englishLookupSpeaksMeaningThenPronunciationWithoutRepeatedUiInstructions(){
        var result=turn("英语单词苹果怎么说",Map.of());
        assertEquals("意思是苹果。",result.get("reply"));
        assertEquals("apple",((Map<?,?>)result.get("dictionary")).get("query"));
        assertEquals("word",((Map<?,?>)result.get("pronunciation")).get("kind"));
        var mode=(Map<String,Object>)result.get("mode");
        assertEquals("spell",((Map<?,?>)turn("听拼写",mode).get("pronunciation")).get("kind"));
        assertEquals("phonics",((Map<?,?>)turn("听拼读",mode).get("pronunciation")).get("kind"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void contextualCharacterNavigationAndNaturalEnglishRequestsDoNotGradeAnAnswer(){
        var bank=turn("教我写银行",Map.of());var mode=(Map<String,Object>)bank.get("mode");
        var next=turn("请看下一个字",mode);var glyph=(Map<?,?>)next.get("card");
        assertEquals("行",glyph.get("character"));assertEquals("háng",glyph.get("pinyin"));
        assertEquals("hang2",((Map<?,?>)next.get("pronunciation")).get("word"));
        var phonics=turn("请用英语读香蕉",Map.of());
        assertEquals("banana",((Map<?,?>)phonics.get("dictionary")).get("query"));
        var unsure=turn("我想查单词看",Map.of());
        assertEquals(true,((Map<?,?>)unsure.get("mode")).get("awaitingEnglish"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void longEnglishLookupRetainsItsMeaningHelpContext(){
        var first=turn("我想查单词internationalization",Map.of());
        assertEquals("internationalization",((Map<?,?>)first.get("dictionary")).get("query"));
        var second=turn("狗狗怎么拼读",(Map<String,Object>)first.get("mode"));
        assertEquals("dog",((Map<?,?>)second.get("card")).get("word"));
    }
    @Test void timeAbbreviationRetainsItsDeviceAudioContext(){
        var first=turn("查单词a.m.",Map.of());
        assertEquals("a.m.",((Map<?,?>)first.get("dictionary")).get("query"));
        var replay=turn("听单词发音",(Map<String,Object>)first.get("mode"));
        assertEquals("a.m.",((Map<?,?>)replay.get("pronunciation")).get("word"));
        assertEquals("word",((Map<?,?>)replay.get("pronunciation")).get("kind"));
    }
    @Test void longAndPunctuatedWordsKeepSpellingAndMeaningCorrectionsInEnglishContext(){
        for(String word:List.of("internationalization","mother-in-law","can't")){
            var first=turn("查单词"+word,Map.of());
            assertEquals(word,((Map<?,?>)first.get("dictionary")).get("query"));
            var spelling=turn("听拼写",(Map<String,Object>)first.get("mode"));
            assertEquals("spell",((Map<?,?>)spelling.get("pronunciation")).get("kind"));
            assertEquals(word,((Map<?,?>)spelling.get("mode")).get("query"));
            var correction=turn("猫",(Map<String,Object>)spelling.get("mode"));
            assertEquals("cat",((Map<?,?>)correction.get("card")).get("word"));
        }
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void longSpellingCanResolveAnUncertainWordOnlyAfterTheChildConfirms(){
        var pending=turn("查单词",Map.of());var mode=(Map<String,Object>)pending.get("mode");
        var heard=input("I N T E R N A T I O N A L I Z A T I O N",mode);heard.put("englishUncertain",true);
        var question=(Map<String,Object>)runtime.turn(heard);
        assertFalse(question.containsKey("dictionary"));
        assertEquals("internationalization",((Map<?,?>)question.get("mode")).get("englishCandidate"));
        var confirmed=turn("是的",(Map<String,Object>)question.get("mode"));
        assertEquals("internationalization",((Map<?,?>)confirmed.get("dictionary")).get("query"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void resumeControlsKeepTheOriginalAudioKindAndLessonContinueStillAdvances(){
        var entry=turn("查单词ship",Map.of());var phonics=turn("听拼读",(Map<String,Object>)entry.get("mode"));
        var resumed=turn("继续拼读",(Map<String,Object>)phonics.get("mode"));
        assertEquals(true,resumed.get("resumeDemonstration"));
        assertEquals("phonics",((Map<?,?>)resumed.get("pronunciation")).get("kind"));
        var begun=turn("开始今天的课程",Map.of());var mode=(Map<String,Object>)begun.get("mode");
        var answered=turn("我的答案是明天",mode);
        var next=turn("继续",(Map<String,Object>)answered.get("mode"));
        assertEquals("lesson",((Map<?,?>)next.get("mode")).get("kind"));
        assertFalse(next.containsKey("resumeDemonstration"));
    }
    @Test void dictionaryCardsExpireAndExplicitExpressionReturnDoesNotBecomeALessonAnswer(){
        var lookup=turn("查一下明",Map.of());assertTrue((Integer)((Map<?,?>)lookup.get("card")).get("autoCloseMs")>=29000,"allow all eight strokes and both process pages before closing");
        var lesson=turn("开始今天的课程",Map.of());var mode=(Map<String,Object>)lesson.get("mode");
        assertFalse(((Map<?,?>)lesson.get("card")).containsKey("autoCloseMs"));
        assertTrue(((Map<?,?>)turn("回到表情",mode).get("mode")).isEmpty());
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
        assertEquals(true,turn("讲个故事",mode).get("pauseEducation"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void englishScreenKeepsSpellingAndPhonicsTogetherAndAudioCommandsRemainDistinct(){
        var lookup=turn("查单词ship",Map.of());var card=(Map<?,?>)lookup.get("card");
        String page=((List<?>)card.get("pages")).getFirst().toString();
        assertTrue(page.contains("S-H-I-P"));assertTrue(page.contains("sh / i / p"));
        var mode=(Map<String,Object>)lookup.get("mode");
        for(var item:Map.of("听拼写","spell","听拼读","phonics","听单词发音","word").entrySet()){
            var result=turn(item.getKey(),mode);
            assertEquals(item.getValue(),((Map<?,?>)result.get("pronunciation")).get("kind"));
            assertEquals("ship",((Map<?,?>)result.get("pronunciation")).get("word"));
        }
        for(var item:Map.of("ship怎么拼写","spell","单词ship怎么拼读","phonics","英文字母A怎么读","word").entrySet()){
            var result=turn(item.getKey(),Map.of());
            assertEquals(item.getValue(),((Map<?,?>)result.get("pronunciation")).get("kind"));
        }
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void chineseTranscriptionOfAnEnglishLookupRequestsSpellingInsteadOfShowingStrokes(){
        var unsure=turn("查单词凯特",Map.of());
        var mode=(Map<String,Object>)unsure.get("mode");assertEquals(true,mode.get("awaitingEnglish"));
        assertFalse(((Map<?,?>)unsure.get("card")).containsKey("medians"));
        var resolved=turn("C A T",mode);
        assertEquals("cat",((Map<?,?>)resolved.get("dictionary")).get("query"));
        assertTrue(((Map<?,?>)resolved.get("card")).get("pages").toString().contains("C-A-T"));
        assertEquals("明",((Map<?,?>)turn("查一下明",mode).get("dictionary")).get("query"));
        var lesson=turn("开始今天的课程",Map.of());var original=(Map<String,Object>)lesson.get("mode");
        var pending=(Map<String,Object>)turn("查单词凯特",original).get("mode");
        var resumed=(Map<?,?>)turn("C A T",pending).get("mode");
        assertEquals("lesson",resumed.get("kind"));assertEquals(original.get("runId"),resumed.get("runId"));
        assertFalse(resumed.containsKey("awaitingEnglish"));
    }
    @Test void chineseMeaningSwitchesTheActualWordCardInsteadOfReplayingThePreviousGlyph(){
        var original=(Map<String,Object>)turn("红字怎么写？",Map.of()).get("mode");
        var dog=turn("狗的狗的英英语怎么写？",original);
        var card=(Map<?,?>)dog.get("card");var mode=(Map<String,Object>)dog.get("mode");
        assertEquals("dog",mode.get("query"));assertEquals("dog",card.get("word"));
        assertEquals("spell",card.get("englishMode"));assertFalse(card.containsKey("medians"));
        assertTrue(card.get("pages").toString().contains("D-O-G"));
        assertEquals("/education/illustrations/dog.png",((Map<?,?>)dog.get("dictionary")).get("illustrationUrl"));
        var phonics=turn("怎么拼读？",mode);
        assertEquals("dog",((Map<?,?>)phonics.get("pronunciation")).get("word"));
        assertEquals("phonics",((Map<?,?>)phonics.get("card")).get("englishMode"));
        for(String text:List.of("狗狗怎么拼读？","狗狗怎么拼毒？")){
            var repeated=turn(text,mode);
            assertEquals("dog",((Map<?,?>)repeated.get("card")).get("word"),text);
            assertEquals("phonics",((Map<?,?>)repeated.get("pronunciation")).get("kind"),text);
        }
        var reconnect=turn("听拼写",Map.of());assertEquals("dog",((Map<?,?>)reconnect.get("card")).get("word"));
        assertEquals("cat",((Map<?,?>)turn("猫的英语怎么写？",mode).get("card")).get("word"));
        assertEquals("book",((Map<?,?>)turn("书的英文怎么读？",Map.of()).get("card")).get("word"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void lessonModeExposesOnlyTheOpenQuestionMinimum(){
        var run=new LinkedHashMap<String,Object>(Map.of("lesson_id","graded-3-math","id","test-run","cursor_index",1,"step",Map.of("kind","OPEN")));
        Map<String,Object> open=org.springframework.test.util.ReflectionTestUtils.invokeMethod(runtime,"lessonMode",run);
        assertEquals(4,open.get("answerMinChars"));assertEquals("zh",open.get("asrLanguage"));
        run.put("step",Map.of("kind","EXACT"));
        Map<String,Object> exact=org.springframework.test.util.ReflectionTestUtils.invokeMethod(runtime,"lessonMode",run);
        assertEquals(0,exact.get("answerMinChars"));
    }
    @Test void namedEnglishMeaningQueryStartsFromIdleAndSwitchesChineseContext(){
        var chinese=(Map<String,Object>)turn("红字怎么写？",Map.of()).get("mode");
        for(var prior:List.of(chinese,Map.<String,Object>of())){
            var reply=turn("英语单词，苹果，怎么说？",prior);
            var card=(Map<?,?>)reply.get("card");
            assertEquals("apple",card.get("word"));
            assertEquals("word",card.get("englishMode"));
            assertFalse(card.containsKey("medians"));
            assertEquals("apple",((Map<?,?>)reply.get("pronunciation")).get("word"));
            assertEquals("word",((Map<?,?>)reply.get("pronunciation")).get("kind"));
        }
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void unresolvedNewEnglishQuestionForgetsOnlyTheOldLookupAndCannotPlayItsStrokes(){
        var original=(Map<String,Object>)turn("红字怎么写？",Map.of()).get("mode");
        var pending=(Map<String,Object>)turn("天文望远镜的英语怎么写？",original).get("mode");
        assertEquals(true,pending.get("awaitingEnglish"));assertFalse(pending.containsKey("query"));
        for(var state:List.of(pending,Map.<String,Object>of())){
            var followup=turn("听拼读",state);
            assertFalse(followup.containsKey("dictionary"));assertFalse(followup.containsKey("pronunciation"));
            assertFalse(((Map<?,?>)followup.getOrDefault("card",Map.of())).containsKey("medians"));
        }
        var resolved=turn("dog",pending);assertEquals("dog",((Map<?,?>)resolved.get("card")).get("word"));
        assertEquals(false,turn("狗狗怎么拼读？",Map.of("kind","dictionary","query","明")).get("handled"));
        assertEquals("红",((Map<?,?>)turn("红字怎么写？",(Map<String,Object>)resolved.get("mode")).get("dictionary")).get("query"));
    }
    @Test void englishMeaningHelpAndFailedSwitchPreserveTheLessonWithoutSubmittingAnAnswer(){
        var lesson=(Map<String,Object>)turn("开始今天的课程",Map.of()).get("mode");String run=lesson.get("runId").toString();
        var dog=turn("狗的英语怎么写？",lesson);var mode=(Map<String,Object>)dog.get("mode");
        assertEquals("lesson",mode.get("kind"));assertEquals(run,mode.get("runId"));assertEquals("dog",mode.get("query"));
        var pending=(Map<String,Object>)turn("查单词凯特",mode).get("mode");
        assertEquals(run,pending.get("runId"));assertFalse(pending.containsKey("query"));
        var audio=turn("听拼读",pending);assertFalse(audio.containsKey("pronunciation"));
        var restored=(Map<String,Object>)turn("C A T",pending).get("mode");
        assertEquals(run,restored.get("runId"));assertEquals("cat",restored.get("query"));assertFalse(restored.containsKey("awaitingEnglish"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer WHERE run_id=?",Integer.class,run));
    }
    @Test void newUnconfirmedAcousticWordCannotReplayThePreviouslyConfirmedWord(){
        var mode=(Map<String,Object>)turn("cat",Map.of()).get("mode");
        var body=input("豆。",mode);body.put("englishCandidate",Map.of("word","dog","confidence",.95));
        var pending=(Map<String,Object>)((Map<?,?>)runtime.turn(body)).get("mode");
        assertFalse(pending.containsKey("query"));assertEquals("dog",pending.get("englishCandidate"));
        assertFalse(turn("听拼读",pending).containsKey("pronunciation"));
        assertFalse(turn("听拼读",Map.of()).containsKey("pronunciation"));
        assertEquals("dog",((Map<?,?>)turn("是的",pending).get("card")).get("word"));
    }
    @Test void lowScoreBilingualDogStillRequiresConfirmationAndCannotChangeHardwareOrARealAnswer(){
        var candidate=Map.of("word","dog","confidence",.3763,"requiresConfirmation",true,"verification",Map.of("engine","qwen3_asr","word","dog"));
        var body=input("道割。",Map.of());body.put("englishCandidate",candidate);
        var proposal=(Map<?,?>)runtime.turn(body);assertFalse(proposal.containsKey("dictionary"));
        assertFalse(proposal.get("reply").toString().contains("暂无"));
        var pending=(Map<String,Object>)proposal.get("mode");assertEquals("dog",pending.get("englishCandidate"));
        assertTrue(proposal.get("inputText").toString().contains("道割。"));
        assertEquals("dog",((Map<?,?>)turn("是的",pending).get("card")).get("word"));
        body.put("text","现在的音量是多少");assertEquals(false,((Map<?,?>)runtime.turn(body)).get("handled"));
        var lesson=(Map<String,Object>)turn("开始今天的课程",Map.of()).get("mode");
        body.put("text","道割。");body.put("mode",lesson);runtime.turn(body);
        assertEquals("道割。",db.queryForObject("SELECT content FROM ai_edu_answer WHERE run_id=?",String.class,lesson.get("runId")));
    }
    @Test void ongoingEnglishDictionaryAcceptsWordsBeyondIllustratedExamplesWithoutHijackingNormalChatOrAnswers(){
        var mode=(Map<String,Object>)turn("cat",Map.of()).get("mode");
        for(String word:List.of("banana","rabbit","elephant")){
            var next=turn(word,mode);var card=(Map<?,?>)next.get("card");
            assertEquals(word,card.get("word"));assertEquals("en",card.get("language"));
            assertFalse(card.containsKey("medians"));mode=(Map<String,Object>)next.get("mode");
            var audio=turn("听单词发音",mode);assertEquals(word,((Map<?,?>)audio.get("pronunciation")).get("word"));
            assertEquals(true,((Map<?,?>)audio.get("pronunciation")).get("knownWord"));
        }
        for(String chat:List.of("hello","yes","no","thanks"))assertEquals(false,turn(chat,mode).get("handled"));
        assertEquals("banana",((Map<?,?>)turn("banana",Map.of()).get("card")).get("word"));
        var chineseMode=(Map<String,Object>)turn("查一下明",Map.of()).get("mode");
        assertEquals("banana",((Map<?,?>)turn("banana",chineseMode).get("card")).get("word"));
        var lesson=(Map<String,Object>)turn("开始今天的课程",Map.of()).get("mode");turn("banana",lesson);
        assertEquals("banana",db.queryForObject("SELECT content FROM ai_edu_answer WHERE run_id=?",String.class,lesson.get("runId")));
    }
    @Test void unknownLetterStringsCannotBePresentedAsLexicallyVerifiedPronunciation(){
        var unknown=turn("zzzxqv怎么读",Map.of());
        assertEquals(false,((Map<?,?>)unknown.get("pronunciation")).get("knownWord"));
    }
    @Test void findingAnEnglishWordAutomaticallyIncludesTheWordAudioWithoutSpeakingNavigationCommands(){
        var mode=Map.<String,Object>of();
        for(String word:List.of("cat","dog","banana","rabbit")){
            var found=turn("查单词"+word,mode);var audio=(Map<?,?>)found.get("pronunciation");
            assertEquals(word,audio.get("word"));assertEquals("word",audio.get("kind"));assertEquals(true,audio.get("knownWord"));
            assertEquals("overview",((Map<?,?>)found.get("card")).get("englishMode"));
            assertFalse(found.get("reply").toString().contains("听单词发音"));
            assertFalse(found.get("reply").toString().contains("加入复习"));
        }
    }
    @Test void bilingualWordOutsideTheIllustratedListNeedsLexiconValidationAndConfirmation(){
        var candidate=Map.of("word","banana","provenance","BILINGUAL_OPEN","requiresConfirmation",true,"verification",Map.of("engine","qwen3_asr","word","banana"));
        var body=input("查单词本案。",Map.of());body.put("englishCandidate",candidate);
        var proposal=(Map<?,?>)runtime.turn(body);assertFalse(proposal.containsKey("dictionary"));
        var waiting=(Map<String,Object>)proposal.get("mode");assertEquals("banana",waiting.get("englishCandidate"));
        var confirmed=turn("是的",waiting);assertEquals("banana",((Map<?,?>)confirmed.get("card")).get("word"));
        assertEquals("word",((Map<?,?>)confirmed.get("pronunciation")).get("kind"));
        body.put("source","TEXT");assertFalse(((Map<?,?>)runtime.turn(body)).containsKey("dictionary"));
        body.put("source","AUDIO");body.put("englishCandidate",Map.of("word","zzzxqv","provenance","BILINGUAL_OPEN","requiresConfirmation",true,"verification",Map.of("engine","qwen3_asr","word","zzzxqv")));
        assertFalse(((Map<?,?>)((Map<?,?>)runtime.turn(body)).get("mode")).containsKey("englishCandidate"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void aLookupCueWithoutTheWordAsksForAWordInsteadOfReadingPunctuation(){
        for(String cue:List.of("查单词。","请帮我查一下英文单词，","查个单词")){
            var result=turn(cue,Map.of());
            assertEquals(true,((Map<?,?>)result.get("mode")).get("awaitingEnglish"));
            assertFalse(result.containsKey("dictionary"));
            assertFalse(result.get("reply").toString().contains("我听到的是"));
        }
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void englishYesConfirmsTheCandidateButCannotBecomeANewWordWhenNoCandidateExists(){
        var payload=input("道割。",Map.of());payload.put("englishCandidate",Map.of("word","dog","confidence",.9));
        var pending=(Map<String,Object>)((Map<?,?>)runtime.turn(payload)).get("mode");
        assertEquals("dog",((Map<?,?>)turn("Yes.",pending).get("card")).get("word"));
        assertFalse(((Map<?,?>)turn("no",pending).get("mode")).containsKey("englishCandidate"));
        var unknown=(Map<String,Object>)turn("查单词不清楚",Map.of()).get("mode");
        assertFalse(turn("yes",unknown).containsKey("dictionary"));
    }
    @Test void actualMeaningAndDiagramFollowupsKeepTheCurrentWordAcrossReconnect(){
        for(var question:Map.of("不是是狗的单词怎么拼写？","dog","书的单词怎么说？","book","猫的英语单词怎么写？","cat").entrySet()){
            var result=turn(question.getKey(),Map.of());assertEquals(question.getValue(),((Map<?,?>)result.get("card")).get("word"));
            for(String followup:List.of("有图示吗？","有没有图？")){
                var illustrated=turn(followup,Map.of());var card=(Map<?,?>)illustrated.get("card");
                assertEquals(question.getValue(),card.get("word"));assertEquals("en",card.get("language"));assertFalse(card.containsKey("medians"));
            }
            assertEquals("phonics",((Map<?,?>)turn("显示拼读图",Map.of()).get("card")).get("englishMode"));
        }
        turn("查一下明",Map.of());var chinese=turn("看笔顺图",Map.of());
        assertEquals("steps",((Map<?,?>)chinese.get("card")).get("strokeView"));
        assertEquals(8,((List<?>)((Map<?,?>)chinese.get("card")).get("medians")).size());
        var lesson=(Map<String,Object>)turn("开始今天的课程",Map.of()).get("mode");
        var diagram=turn("有图示吗？",lesson);assertEquals(lesson.get("runId"),((Map<?,?>)diagram.get("mode")).get("runId"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void acousticEnglishCandidateRequiresConfirmationAndCanBeRejected(){
        var body=input("查单词看。",Map.of());body.put("englishCandidate",Map.of("word","cat","confidence",.86));
        var proposal=(Map<String,Object>)runtime.turn(body);var mode=(Map<String,Object>)proposal.get("mode");
        assertEquals("cat",mode.get("englishCandidate"));assertFalse(proposal.containsKey("dictionary"));
        assertTrue(proposal.get("inputText").toString().contains("待确认"));
        var yes=turn("好的",mode);assertEquals("cat",((Map<?,?>)yes.get("dictionary")).get("query"));
        var no=turn("不是",mode);assertFalse(((Map<?,?>)no.get("mode")).containsKey("englishCandidate"));
        var spelling=turn("S H I P",(Map<String,Object>)no.get("mode"));
        assertEquals("ship",((Map<?,?>)spelling.get("dictionary")).get("query"));
        body.put("source","TEXT");var typed=(Map<String,Object>)runtime.turn(body);assertFalse(((Map<?,?>)typed.get("mode")).containsKey("englishCandidate"));
        body.put("source","AUDIO");body.put("englishCandidate",Map.of("word","cat","confidence",.1));
        assertFalse(((Map<?,?>)((Map<?,?>)runtime.turn(body)).get("mode")).containsKey("englishCandidate"));
    }
    @Test void graphicalCardsCarryCuratedIllustrationAndSeparatePronunciationMode(){
        var result=turn("查单词ship",Map.of());var card=(Map<?,?>)result.get("card");
        assertEquals("ship",card.get("word"));assertEquals("船",card.get("meaningZh"));
        assertEquals("/education/illustrations/ship.png",((Map<?,?>)result.get("dictionary")).get("illustrationUrl"));
        var phonics=turn("听拼读",(Map<String,Object>)result.get("mode"));
        assertEquals("phonics",((Map<?,?>)phonics.get("card")).get("englishMode"));
        var heard=turn("听听读",(Map<String,Object>)result.get("mode"));
        assertEquals("phonics",((Map<?,?>)heard.get("pronunciation")).get("kind"));
        assertEquals("a",((Map<?,?>)turn("查英文字母A",Map.of()).get("dictionary")).get("query"));
    }
    @Test void correctlyRecognizedSingleTeachingWordEntersDictionaryInsteadOfOrdinaryChat(){
        for(String word:List.of("banana","rabbit","elephant","window")){
            var generic=turn(word,Map.of());
            assertEquals(word,((Map<?,?>)generic.get("card")).get("word"));
            assertEquals("word",((Map<?,?>)generic.get("pronunciation")).get("kind"));
        }
        var single=turn("cat。",Map.of());assertEquals("cat",((Map<?,?>)single.get("dictionary")).get("query"));
        var mode=(Map<String,Object>)single.get("mode");
        var meaning=turn("看猫。",mode);assertEquals("cat",((Map<?,?>)meaning.get("dictionary")).get("query"));
        assertTrue(meaning.get("inputText").toString().contains("词义理解"));
        assertEquals(false,turn("我今天很开心",mode).get("handled"));
        assertEquals(false,turn("hello",Map.of()).get("handled"));
        var lesson=(Map<String,Object>)turn("开始今天的课程",Map.of()).get("mode");
        turn("cat",lesson);assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void uncertainEnglishCannotGuessACardOrSubmitALessonAnswer(){
        var noisy=input("Fug.",Map.of());noisy.put("englishUncertain",true);
        var clarification=(Map<?,?>)runtime.turn(noisy);
        assertEquals(true,clarification.get("handled"));
        assertEquals(true,((Map<?,?>)clarification.get("mode")).get("awaitingEnglish"));
        assertFalse(clarification.containsKey("pronunciation"));
        assertFalse(((Map<?,?>)clarification.get("card")).containsKey("medians"));
        var lesson=(Map<String,Object>)turn("开始今天的课程",Map.of()).get("mode");
        noisy=input("Fug.",lesson);noisy.put("englishUncertain",true);
        var retry=(Map<?,?>)runtime.turn(noisy);
        assertEquals(lesson.get("runId"),((Map<?,?>)retry.get("mode")).get("runId"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
        var conflict=input("ski",Map.of());conflict.put("englishUncertain",true);
        conflict.put("englishCandidate",Map.of("word","system","provenance","BILINGUAL_OPEN","requiresConfirmation",true,
            "verification",Map.of("engine","qwen3_asr","word","system")));
        var choice=(Map<?,?>)runtime.turn(conflict);
        assertFalse(choice.containsKey("pronunciation"));assertFalse(choice.get("reply").toString().contains("system"));
    }
    @Test void agreedBilingualWordOpensOnlyTheDictionaryAndRetainsRawSpeechAndLessonAnswers(){
        var candidate=Map.<String,Object>of("word","cat","confidence",.99,"verification",Map.of("engine","qwen3_asr","word","cat"));
        for(String text:List.of("看。","查单词看。")){
            var payload=input(text,Map.of());payload.put("englishCandidate",candidate);
            var resolved=(Map<?,?>)runtime.turn(payload);
            assertEquals("cat",((Map<?,?>)resolved.get("dictionary")).get("query"));
            assertTrue(resolved.get("inputText").toString().contains(text));
        }
        var typed=input("查单词看。",Map.of());typed.put("source","TEXT");typed.put("englishCandidate",candidate);
        assertFalse(((Map<?,?>)runtime.turn(typed)).containsKey("dictionary"));
        var mismatched=input("看。",Map.of());mismatched.put("englishCandidate",Map.of("word","cat","confidence",.99,"verification",Map.of("engine","qwen3_asr","word","dog")));
        assertFalse(((Map<?,?>)runtime.turn(mismatched)).containsKey("dictionary"));
        var lesson=(Map<String,Object>)turn("开始今天的课程",Map.of()).get("mode");
        var answer=input("看。",lesson);answer.put("englishCandidate",candidate);runtime.turn(answer);
        assertEquals("看。",db.queryForObject("SELECT content FROM ai_edu_answer",String.class));
    }
    @Test void confirmationAndPronunciationCannotBeReplacedByANewAcousticCandidate(){
        var input=input("看。",Map.of());input.put("englishCandidate",Map.of("word","cat","confidence",.92));
        var pending=(Map<String,Object>)((Map<?,?>)runtime.turn(input)).get("mode");
        for(String text:List.of("是的，就是这个","嗯，对的","对，就是cat")){
            var confirm=input(text,pending);confirm.put("englishCandidate",Map.of("word","dog","confidence",1));
            assertEquals("cat",((Map<?,?>)((Map<?,?>)runtime.turn(confirm)).get("dictionary")).get("query"));
        }
        var playing=input("听拼读",Map.of("kind","dictionary","query","cat"));
        playing.put("englishCandidate",Map.of("word","dog","confidence",1));
        var result=(Map<?,?>)runtime.turn(playing);
        assertEquals("cat",((Map<?,?>)result.get("pronunciation")).get("word"));
        assertEquals("phonics",((Map<?,?>)result.get("pronunciation")).get("kind"));
        for(String text:List.of("听听读","请再拼读一遍吧","这个单词怎么拼写","它怎么读")){
            var resumed=turn(text,Map.of());assertEquals("cat",((Map<?,?>)resumed.get("pronunciation")).get("word"));
        }
        turn("查一下明",Map.of());
        var chinese=turn("它怎么读",Map.of());assertEquals("明",((Map<?,?>)chinese.get("dictionary")).get("query"));
        assertEquals("pinyin",((Map<?,?>)chinese.get("pronunciation")).get("kind"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void shortWordWithItsExactChineseMeaningUsesTheDictionaryWithoutInterceptingConversationOrAnswers(){
        for(String text:List.of("cat猫。","CAT，猫","cat猫这个单词","单词ship船")){
            var found=turn(text,Map.of());
            assertEquals(true,found.get("handled"));assertEquals("en",((Map<?,?>)found.get("card")).get("language"));
        }
        assertEquals(false,turn("cat很可爱",Map.of()).get("handled"));
        assertEquals(false,turn("cat狗",Map.of()).get("handled"));
        var lesson=(Map<String,Object>)turn("开始今天的课程",Map.of()).get("mode");
        turn("cat猫",lesson);assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void naturalMixedQuestionOpensDictionaryAndPreservesAnActiveLesson(){
        var found=turn("cat猫单词怎么拼写？",Map.of());
        assertEquals("cat",((Map<?,?>)found.get("dictionary")).get("query"));
        assertEquals("spell",((Map<?,?>)found.get("pronunciation")).get("kind"));
        var original=(Map<String,Object>)turn("开始今天的课程",Map.of()).get("mode");
        var result=turn("帮我把ship这个英文单词拼读一下",original);
        assertEquals("phonics",((Map<?,?>)result.get("card")).get("englishMode"));
        assertEquals(original.get("runId"),((Map<?,?>)result.get("mode")).get("runId"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void shortChineseTranscriptionRequiresAcousticEvidenceAndConfirmation(){
        assertEquals(false,turn("看。",Map.of()).get("handled"));
        var body=input("看。",Map.of());body.put("englishCandidate",Map.of("word","cat","confidence",.92,"scope","short"));
        var proposed=(Map<?,?>)runtime.turn(body);var mode=(Map<String,Object>)proposed.get("mode");
        assertEquals("cat",mode.get("englishCandidate"));assertFalse(proposed.containsKey("dictionary"));
        assertEquals("cat",((Map<?,?>)turn("是的",mode).get("dictionary")).get("query"));
        body.put("text","是的");body.put("mode",mode);
        assertEquals("cat",((Map<?,?>)((Map<?,?>)runtime.turn(body)).get("dictionary")).get("query"));
        body.put("source","TEXT");body.put("text","看。");body.put("mode",Map.of());
        assertEquals(false,((Map<?,?>)runtime.turn(body)).get("handled"));
    }
    @Test void spokenLettersFollowedByAWordAreConfirmedBeforeLookup(){
        var waiting=(Map<String,Object>)turn("查单词看",Map.of()).get("mode");
        for(String speech:List.of("CATcap。","C A T cap。","CATcat。")){
            var proposal=turn(speech,waiting);assertFalse(proposal.containsKey("dictionary"));
            assertEquals("cat",((Map<?,?>)proposal.get("mode")).get("englishCandidate"));
            var confirmed=turn("是的",(Map<String,Object>)proposal.get("mode"));
            assertEquals("cat",((Map<?,?>)confirmed.get("dictionary")).get("query"));
        }
        assertEquals("window",((Map<?,?>)turn("W I N D O W",waiting).get("dictionary")).get("query"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void acousticCharacterLookupWithAWordClueShowsOnlyTheIntendedGlyph(){
        for(String phrase:List.of("查一下明天的明。","查汉字，明天的明。")){
            var result=turn(phrase,Map.of());
            assertEquals("明",((Map<?,?>)result.get("mode")).get("query"));
            assertEquals(8,((List<?>)((Map<?,?>)result.get("card")).get("medians")).size());
            assertFalse(result.get("reply").toString().contains("下一个字"));
        }
    }
    @Test void recentCharacterSurvivesReconnectAndProfileChangesInvalidateIt(){
        assertEquals("明",((Map<?,?>)turn("查一下明",Map.of()).get("mode")).get("query"));
        var reconnect=turn("名字怎么写？",Map.of());
        assertEquals("明",((Map<?,?>)reconnect.get("mode")).get("query"));assertTrue(reconnect.get("inputText").toString().contains("按最近查字"));
        assertEquals("steps",((Map<?,?>)turn("看笔顺过程图",Map.of()).get("card")).get("strokeView"));
        assertEquals("名",((Map<?,?>)turn("名字的名怎么写",Map.of()).get("mode")).get("query"));
        assertFalse((Boolean)turn("我的名字怎么写",Map.of()).get("handled"));
        settings(true);assertEquals(true,((Map<?,?>)turn("名字怎么写",Map.of()).get("mode")).get("awaitingCharacter"));
    }
    @Test void shortStrokeControlKeepsTheCharacterAcrossAReconnectWithoutCreatingALookupForKan(){
        var looked=turn("查字明",Map.of());
        var mode=(Map<String,Object>)looked.get("mode");
        for(String phrase:List.of("看笔顺","看看笔顺","请看一下这个字的笔顺吧")){
            var result=turn(phrase,mode);
            assertEquals("明",((Map<?,?>)result.get("mode")).get("query"));
            assertEquals("steps",((Map<?,?>)result.get("card")).get("strokeView"));
        }
        assertEquals("明",((Map<?,?>)turn("看笔顺",Map.of()).get("mode")).get("query"));
        settings(true);
        var missing=turn("看笔顺",Map.of());
        assertTrue(missing.get("reply").toString().contains("请先告诉我"));
        assertFalse(((Map<?,?>)missing.get("mode")).containsKey("query"));
    }
    @Test void ambiguousSpellingClarificationAcceptsNaturalMingCorrectionAndShowsStrokes(){
        var unclear=turn("名字怎么拼写？",Map.of());
        assertEquals(true,((Map<?,?>)unclear.get("mode")).get("awaitingCharacter"));
        assertEquals("确认汉字",((Map<?,?>)unclear.get("card")).get("title"));assertFalse(((Map<?,?>)unclear.get("card")).containsKey("medians"));
        var corrected=turn("我说日月明。",(Map<String,Object>)unclear.get("mode"));
        assertEquals("明",((Map<?,?>)corrected.get("mode")).get("query"));
        assertEquals(8,((List<?>)((Map<?,?>)corrected.get("card")).get("medians")).size());
        var reconnect=turn("名字怎么拼写？",Map.of());
        assertEquals("明",((Map<?,?>)reconnect.get("mode")).get("query"));
        assertTrue(reconnect.get("inputText").toString().contains("按最近查字"));
        assertFalse((Boolean)turn("我的名字怎么拼写？",Map.of()).get("handled"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void aiDisagreementWithVerifiedAnswerIsReviewRequiredRatherThanAConfirmedZero()throws Exception{
        when(ai.grade(anyInt(),any(),anyString())).thenReturn(new EducationAi.Grade(0,"不可靠的自动建议。","test-model"));
        var run=start();data.answerWeb(CHILD,run.get("id").toString(),Map.of("eventId","conflict","content","明天","stepIndex",0));data.gradeNext();
        var row=data.one("SELECT * FROM ai_edu_answer WHERE run_id=?",run.get("id"));assertEquals(100,EducationService.number(row.get("rule_score")));assertEquals(0,EducationService.number(row.get("ai_score")));assertEquals("REVIEW_REQUIRED",row.get("ai_status"));
    }
    @Test void lessonDictionaryAndPronunciationHelpersDoNotSubmitAnswersOrExitTheLesson(){
        var first=turn("开始今天的课程",Map.of());var mode=(Map<String,Object>)first.get("mode");String run=mode.get("runId").toString();
        var replay=turn("重播笔顺",mode);mode=(Map<String,Object>)replay.get("mode");assertEquals("lesson",mode.get("kind"));assertEquals(run,mode.get("runId"));
        var word=turn("查单词ship",mode);mode=(Map<String,Object>)word.get("mode");assertEquals("lesson",mode.get("kind"));assertEquals(run,mode.get("runId"));
        var audio=turn("听拼读",mode);assertEquals("phonics",((Map<?,?>)audio.get("pronunciation")).get("kind"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer WHERE run_id=?",Integer.class,run));
        var waiting=turn("明天",(Map<String,Object>)audio.get("mode"));
        assertEquals("正在查词",((Map<?,?>)waiting.get("card")).get("title"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer WHERE run_id=?",Integer.class,run));
        var resumed=(Map<String,Object>)turn("继续学习",(Map<String,Object>)waiting.get("mode")).get("mode");
        assertEquals(run,resumed.get("runId"));assertFalse(resumed.containsKey("dictionaryOverlay"));
        turn("明天",resumed);assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer WHERE run_id=?",Integer.class,run));
    }
    @Test void dictionaryDetourNeverSubmitsUnrelatedSpeechToAnOpenCourseQuestion(){
        var mode=(Map<String,Object>)turn("学习数学",Map.of()).get("mode");
        mode=(Map<String,Object>)turn("我的答案是四分之一",mode).get("mode");
        mode=(Map<String,Object>)turn("下一题",mode).get("mode");String run=mode.get("runId").toString();
        var lookup=(Map<String,Object>)turn("查询明天",mode).get("mode");
        assertEquals(true,lookup.get("dictionaryOverlay"));
        for(String phrase:List.of("金色本色的土片。","这句话不是我的答案","我正在看看这个字")){
            var result=turn(phrase,lookup);
            assertEquals("正在查词",((Map<?,?>)result.get("card")).get("title"));
            assertEquals(lookup,result.get("mode"));
            assertNull(data.run(CHILD,run).get("answer"));
            assertEquals(1,EducationService.number(data.ownedRun(CHILD,run).get("cursor_index")));
        }
        var pinyin=turn("听拼音",lookup);
        assertEquals("pinyin",((Map<?,?>)pinyin.get("pronunciation")).get("kind"));
        var answer=turn("我的答案是，把一个苹果平均分成两份，每份就是半个苹果。",(Map<String,Object>)pinyin.get("mode"));
        assertEquals("回答已保存",((Map<?,?>)answer.get("card")).get("title"));
        assertFalse(((Map<?,?>)answer.get("mode")).containsKey("dictionaryOverlay"));
        assertNotNull(data.run(CHILD,run).get("answer"));
    }
    @Test void replayingAnEmbeddedLessonWordStillAllowsItsOrdinaryAnswer(){
        var mode=(Map<String,Object>)turn("开始今天的课程",Map.of()).get("mode");
        String run=mode.get("runId").toString();
        var audio=turn("听拼音",mode);
        assertFalse(((Map<?,?>)audio.get("mode")).containsKey("dictionaryOverlay"));
        turn("明天",(Map<String,Object>)audio.get("mode"));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer WHERE run_id=?",Integer.class,run));
    }
    @Test void voiceQuestionMarkOnNextStepCannotBeStoredAsAnAnswer(){
        var first=turn("开始今天的课程",Map.of());var mode=(Map<String,Object>)first.get("mode");String run=mode.get("runId").toString();
        turn("明亮",mode);
        var next=turn("下一题？",mode);
        assertEquals(1,EducationService.number(((Map<?,?>)next.get("mode")).get("stepIndex")));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer WHERE run_id=?",Integer.class,run));
    }
    @Test void pauseLearningPhrasesKeepProgressWithoutBecomingAnAnswer(){
        var first=turn("开始今天的课程",Map.of());var mode=(Map<String,Object>)first.get("mode");String run=mode.get("runId").toString();
        for(String phrase:List.of("暂停学习吧","请先停止学习。","先休息","先休息一下","请先休息一下吧","退出阅读？")){
            assertTrue(((Map<?,?>)turn(phrase,mode).get("mode")).isEmpty(),phrase);
        }
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer WHERE run_id=?",Integer.class,run));
        assertEquals(0,EducationService.number(data.ownedRun(CHILD,run).get("cursor_index")));
        assertEquals(run,((Map<?,?>)turn("继续学习",Map.of()).get("mode")).get("runId"));
    }
    @Test void completeLessonPlanScoringReviewAndCorrectionFlow(){
        var plan=(Map<String,Object>)data.savePlan(CHILD,Map.of("title","test plan","lessonIds",List.of("primary-pinyin"),"minutes",8,"days",7));data.publish(CHILD,plan.get("id").toString());
        var first=turn("开始今天的课程",Map.of());var mode=(Map<String,Object>)first.get("mode");String run=mode.get("runId").toString();
        var row=data.ownedRun(CHILD,run);assertEquals(CHILD,row.get("child_id"));assertEquals("ACTIVE",row.get("status"));assertEquals(-1,EducationService.number(row.get("displayed_step")));
        runtime.displayed(Map.of("mac",MAC,"runId",run,"stepIndex",0));assertEquals(0,EducationService.number(data.ownedRun(CHILD,run).get("displayed_step")));
        turn("明天",mode);data.gradeNext();var answer=data.one("SELECT * FROM ai_edu_answer WHERE run_id=? AND step_index=0",run);
        assertEquals("DONE",answer.get("ai_status"));assertEquals(100,EducationService.number(answer.get("rule_score")));assertEquals(85,EducationService.number(answer.get("ai_score")));
        var second=turn("下一题",mode);mode=(Map<String,Object>)second.get("mode");turn("第一声",mode);data.gradeNext();
        var third=turn("下一题",mode);mode=(Map<String,Object>)third.get("mode");turn("明天我想读书。",mode);data.gradeNext();turn("下一题",mode);
        assertEquals("COMPLETED",data.ownedRun(CHILD,run).get("status"));assertEquals(3,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer WHERE run_id=?",Integer.class,run));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_review WHERE child_id=?",Integer.class,CHILD));
        data.correct(CHILD,answer.get("id").toString(),Map.of("content","明白","humanScore",90));var corrected=data.one("SELECT * FROM ai_edu_answer WHERE id=?",answer.get("id"));
        assertEquals("CORRECTED",corrected.get("source"));assertEquals("PENDING",corrected.get("ai_status"));assertNull(corrected.get("ai_score"));assertEquals(90,EducationService.number(corrected.get("human_score")));
    }
    @Test void familyAndReadonlyPermissionsApplyToEveryLearningMutation(){
        security.when(SecurityUser::getUserId).thenReturn(2L);assertThrows(RuntimeException.class,()->data.workspace(CHILD));assertThrows(RuntimeException.class,()->data.erase(CHILD));
        security.when(SecurityUser::getUserId).thenReturn(3L);assertDoesNotThrow(()->data.workspace(CHILD));assertThrows(RuntimeException.class,()->settings(false));assertThrows(RuntimeException.class,()->start());
    }
    @Test void duplicateAnswerAndLatePreviousQuestionCannotBecomeAnotherAnswer(){
        var run=start();String key=run.get("id").toString();var payload=new HashMap<String,Object>(Map.of("eventId","same-event","content","明天","stepIndex",0));
        data.answerWeb(CHILD,key,payload);payload.put("content","late duplicate");data.answerWeb(CHILD,key,payload);
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer WHERE run_id=?",Integer.class,key));data.advanceWeb(CHILD,key);
        assertThrows(RuntimeException.class,()->data.answerWeb(CHILD,key,payload));
    }
    @Test void pauseOrWithdrawalDuringAiRequestCannotPublishTheOldResult()throws Exception{
        var run=start();data.answerWeb(CHILD,run.get("id").toString(),Map.of("eventId","one","content","明天","stepIndex",0));
        when(ai.grade(anyInt(),any(),anyString())).thenAnswer(call->{settings(false);return new EducationAi.Grade(99,"must not be committed","old");});
        data.gradeNext();var result=data.one("SELECT * FROM ai_edu_answer WHERE run_id=?",run.get("id"));assertEquals("PENDING",result.get("ai_status"));assertNull(result.get("ai_score"));
    }
    @Test void gradeChangePausesPlanAndRunButKeepsHistoricalGradingContext()throws Exception{
        var plan=(Map<String,Object>)data.savePlan(CHILD,Map.of("title","test plan","lessonIds",List.of("primary-pinyin"),"minutes",8,"days",7));data.publish(CHILD,plan.get("id").toString());
        var run=data.startOrResumeDeviceLesson(CHILD,MAC,"primary-pinyin");String key=run.get("id").toString();data.answerWeb(CHILD,key,Map.of("eventId","one","content","明天","stepIndex",0));
        data.saveProfile(CHILD,Map.of("grade",10,"semester","上","textbook","test","enabled",true,"cloudConsent",true,"retentionDays",7));
        assertEquals("PAUSED",data.ownedRun(CHILD,key).get("status"));assertNull(data.profile(CHILD).get("active_plan_id"));
        assertNull(data.resumeDeviceLesson(CHILD,MAC,null));data.gradeNext();
        verify(ai).grade(eq(3),any(),eq("明天"));
    }
    @Test void privateBookCannotBeReadByAnotherFamilyAndBookmarkPersists(){
        String book=((Map<?,?>)data.importReadingMaterial(CHILD,"private","test",List.of("first","second"))).get("id").toString();
        data.publishReadingMaterial(CHILD,book,true);
        var preview=(Map<String,Object>)data.readWeb(CHILD,book,1);
        assertEquals("second",preview.get("text"));
        assertEquals(0,((Map<?,?>)data.readWeb(CHILD,book,null)).get("index"));
        assertEquals(true,((Map<?,?>)data.saveReadingWeb(CHILD,book,preview)).get("saved"));
        assertEquals(1,((Map<?,?>)data.readWeb(CHILD,book,null)).get("index"));
        security.when(SecurityUser::getUserId).thenReturn(2L);assertThrows(RuntimeException.class,()->data.readWeb(OTHER_CHILD,book,0));
    }
    @Test void readingCommandsKeepNegationAndConfirmAConfusableBookBeforeSelecting(){
        String book=((Map<?,?>)data.importReadingMaterial(CHILD,"雨天的小书","test",List.of("首段","第二段"))).get("id").toString();
        data.publishReadingMaterial(CHILD,book,true);
        var shelf=turn("请问书架上有哪些书？",Map.of());
        var library=(Map<String,Object>)shelf.get("mode");
        assertEquals("library",library.get("kind"));
        assertEquals("",turn("不要打开书架吧",library).get("reply"));
        var confirmation=(Map<String,Object>)turn("读雨天的小说",library).get("mode");
        assertEquals("book-confirm",confirmation.get("kind"));
        assertEquals(book,confirmation.get("bookId"));
        var rejected=(Map<String,Object>)turn("不要读这本书",confirmation).get("mode");
        assertTrue(rejected.isEmpty());
        assertFalse(turn("好的",rejected).containsKey("readingPosition"));
        assertEquals(Map.of(),turn("别读《雨天的小书》",confirmation).get("mode"));
        assertNull(data.recentBook(CHILD));
        var chosen=turn("是的",confirmation);
        assertEquals("首段",chosen.get("reply"));
        assertEquals("",turn("不要回到上一段", (Map<String,Object>)chosen.get("mode")).get("reply"));
        var proposed=(Map<String,Object>)chosen.get("readingPosition");
        var deviceRequest=new HashMap<>(proposed);deviceRequest.put("mac",MAC);
        assertEquals(true,runtime.readingPosition(deviceRequest).get("saved"));
        assertEquals("首段",turn("继续看书", (Map<String,Object>)chosen.get("mode")).get("reply"));
        data.publishReadingMaterial(CHILD,book,false);
        assertEquals(false,runtime.readingAccess(deviceRequest).get("allowed"));
        assertFalse(turn("是的",confirmation).containsKey("readingPosition"));
    }
    @Test void readingShelfCanPageAndOnlySelectAnOrdinalFromTheDisplayedGroup(){
        for(int index=0;index<4;index++){
            String book=((Map<?,?>)data.importReadingMaterial(CHILD,"测试书"+index,"test",List.of("第一段","最后一段"))).get("id").toString();
            data.publishReadingMaterial(CHILD,book,true);
        }
        var first=turn("读第二本",Map.of());
        assertFalse(first.containsKey("readingPosition"));
        var firstMode=(Map<String,Object>)first.get("mode");
        var second=turn("下一组书",firstMode);
        var secondMode=(Map<String,Object>)second.get("mode");
        assertEquals(1,secondMode.get("group"));
        assertFalse(turn("读第一本",secondMode).containsKey("readingPosition"));
        assertEquals(((List<?>)secondMode.get("bookIds")).getFirst(),
            ((Map<?,?>)turn("读第四本",secondMode).get("readingPosition")).get("bookId"));
        assertTrue(turn("打开书架，读第一本",Map.of()).containsKey("readingPosition"));
        assertEquals(((List<?>)secondMode.get("bookIds")).getFirst(),
            ((Map<?,?>)turn("打开书架，读第四本",Map.of()).get("readingPosition")).get("bookId"));
    }
    @Test void spokenReplayRetainsTheCurrentParagraphAndDoesNotCommitAReadingPosition(){
        String book=((Map<?,?>)data.importReadingMaterial(CHILD,"重听验证","test",List.of("首段内容","第二段内容"))).get("id").toString();
        data.publishReadingMaterial(CHILD,book,true);
        var first=turn("读重听验证",Map.of());
        var second=turn("下一段",(Map<String,Object>)first.get("mode"));
        var mode=(Map<String,Object>)second.get("mode");
        assertEquals(1,((Map<?,?>)second.get("readingPosition")).get("index"));
        for(String text:List.of("重听这一段","重听这段","再听这一段","重新听这一段","把这一段再听一遍")){
            assertEquals("replay",LearningIntents.reading(text).action());
            var replay=turn(text,mode);
            assertEquals("第二段内容",replay.get("reply"));
            assertEquals(book,((Map<?,?>)replay.get("readingPosition")).get("bookId"));
            assertEquals(1,((Map<?,?>)replay.get("readingPosition")).get("index"));
            assertEquals(0,data.read(CHILD,book,null).get("index"));
        }
        for(String negative:List.of("不要重听这一段","别重听这段","我不想重新听这一段")){
            var preserved=turn(negative,mode);
            assertEquals("",preserved.get("reply"));
            assertFalse(preserved.containsKey("readingPosition"));
        }
    }
    @Test void rejectingABookStartsWithTheUsefulPromptWithoutAnAcknowledgement(){
        String book=((Map<?,?>)data.importReadingMaterial(CHILD,"雨天的小书","test",List.of("首段","第二段"))).get("id").toString();
        data.publishReadingMaterial(CHILD,book,true);
        var waiting=(Map<String,Object>)turn("读雨天的小说",Map.of()).get("mode");
        assertEquals("book-confirm",waiting.get("kind"));
        var rejected=turn("算了",waiting);
        assertEquals("请说书名，或说打开书架。",rejected.get("reply"));
        assertEquals(Map.of(),rejected.get("mode"));
        assertFalse(rejected.containsKey("readingPosition"));
    }
    @Test void lastParagraphCompletionAndHistoricalReadingDoNotOverwriteCurrentBookmark(){
        String book="paper-boat";
        var page=data.read(CHILD,book,null);
        int last=EducationService.number(page.get("count"))-1;
        var end=data.read(CHILD,book,last);
        assertTrue(Boolean.TRUE.equals(data.saveReadingPosition(CHILD,book,end).get("saved")));
        var saved=data.read(CHILD,book,null);
        assertEquals(false,saved.get("completed"));
        saved.put("completed",true);
        assertTrue(Boolean.TRUE.equals(data.saveReadingPosition(CHILD,book,saved).get("saved")));
        var mode=(Map<String,Object>)turn("继续阅读",Map.of()).get("mode");
        for(String text:List.of("下一段","这本书读完了吗")){
            var notice=turn(text,mode);
            assertTrue(notice.get("reply").toString().contains("已经读完"));
            assertEquals("已读完",((Map<?,?>)notice.get("card")).get("title"));
            assertEquals(book,((Map<?,?>)notice.get("readingAccess")).get("bookId"));
            assertFalse(notice.containsKey("readingPosition"));
        }
        assertEquals("已读完",((Map<?,?>)turn("继续阅读",Map.of()).get("card")).get("title"));
        assertTrue(turn("把这一段再读一遍",mode).containsKey("readingPosition"));
        String oldStage=data.currentAgeStage(CHILD);
        db.update("UPDATE ai_monitor_child SET birth_date='2009-01-01' WHERE id=?",CHILD);
        data.saveProfile(CHILD,Map.of("grade",10,"semester","上","textbook","test","enabled",true,"cloudConsent",true,"retentionDays",7));
        assertEquals(1,((List<?>)data.books(CHILD,"",oldStage)).size());
        var history=(Map<?,?>)data.readWeb(CHILD,book,null,oldStage);
        assertEquals(last,history.get("index"));
        assertEquals(true,history.get("historical"));
        assertEquals(true,history.get("completed"));
        assertFalse(history.containsKey("revision"));
        db.update("UPDATE ai_edu_bookmark SET reading_grade=NULL WHERE child_id=? AND book_id=?",CHILD,book);
        assertEquals(last,((Map<?,?>)data.readWeb(CHILD,book,null,oldStage)).get("index"));
        assertThrows(RuntimeException.class,()->data.readWeb(CHILD,book,null));
        assertThrows(RuntimeException.class,()->data.saveReadingWeb(CHILD,book,Map.of("ageStage",oldStage,"revision","0","index",0)));
    }
    @Test void staleDevicePositionCannotOverwriteTheLatestWebBookmark(){
        var device=data.read(CHILD,"paper-boat",0);
        var web=(Map<String,Object>)data.readWeb(CHILD,"paper-boat",1);
        assertEquals(true,((Map<?,?>)data.saveReadingWeb(CHILD,"paper-boat",web)).get("saved"));
        assertEquals(false,data.saveReadingPosition(CHILD,"paper-boat",device).get("saved"));
        assertEquals(1,data.read(CHILD,"paper-boat",null).get("index"));
        assertEquals("paper-boat",data.recentBook(CHILD));
    }
    @Test void independentBooksAndRetryDoNotLoseAConfirmedPosition(){
        var device=data.read(CHILD,"paper-boat",1);
        String other=data.booksForDevice(CHILD).stream().map(row->row.get("id").toString())
            .filter(id->!id.equals("paper-boat")).findFirst().orElseThrow();
        var web=(Map<String,Object>)data.readWeb(CHILD,other,0);
        assertEquals(true,((Map<?,?>)data.saveReadingWeb(CHILD,other,web)).get("saved"));
        var delivery=new HashMap<>(device);delivery.put("operationId","a".repeat(32));
        var committed=data.saveReadingPosition(CHILD,"paper-boat",delivery);
        assertEquals(true,committed.get("saved"));
        assertEquals(committed,data.saveReadingPosition(CHILD,"paper-boat",delivery));
        assertEquals(1,data.read(CHILD,"paper-boat",null).get("index"));
    }

    @Test void aScreenTurnDoesNotChangeTheReadingBookmark(){
        String book=((Map<?,?>)data.importReadingMaterial(CHILD,"长段验证","test",List.of("读".repeat(170)))).get("id").toString();
        data.publishReadingMaterial(CHILD,book,true);
        var started=turn("读长段验证",Map.of());
        var flipped=turn("下一屏",(Map<String,Object>)started.get("mode"));
        assertEquals(true,flipped.get("silent"));
        assertFalse(flipped.containsKey("readingPosition"));
        assertEquals(1,((Map<?,?>)flipped.get("card")).get("startScreen"));
    }
    @Test void aWithdrawnBookCannotBlockResumingTheLatestAuthorizedBookmark(){
        String book=((Map<?,?>)data.importReadingMaterial(CHILD,"撤下的书","test",List.of("原文"))).get("id").toString();
        data.publishReadingMaterial(CHILD,book,true);
        var old=turn("读撤下的书",Map.of());
        data.saveReadingPosition(CHILD,"paper-boat",data.read(CHILD,"paper-boat",1));
        data.publishReadingMaterial(CHILD,book,false);
        var resumed=turn("请继续阅读啊",(Map<String,Object>)old.get("mode"));
        assertEquals("paper-boat",((Map<?,?>)resumed.get("readingPosition")).get("bookId"));
        assertEquals(1,((Map<?,?>)resumed.get("readingPosition")).get("index"));
    }
    @Test void competingSavesCompareAgainstTheLatestRevisionEvenAfterBothStartAReadSnapshot() throws Exception{
        var page=data.read(CHILD,"paper-boat",0);
        var tx=new org.springframework.transaction.support.TransactionTemplate(
            new org.springframework.jdbc.datasource.DataSourceTransactionManager(db.getDataSource()));
        var snapshots=new java.util.concurrent.CountDownLatch(2);
        try(var workers=java.util.concurrent.Executors.newFixedThreadPool(2)){
            java.util.concurrent.Callable<Boolean> save=()->tx.execute(status->{
                data.profile(CHILD); // Model the earlier authorization SELECT.
                snapshots.countDown();
                try { if(!snapshots.await(5,java.util.concurrent.TimeUnit.SECONDS))throw new IllegalStateException(); }
                catch(InterruptedException e){Thread.currentThread().interrupt();throw new IllegalStateException(e);}
                return Boolean.TRUE.equals(data.saveReadingPosition(CHILD,"paper-boat",page).get("saved"));
            });
            var first=workers.submit(save);
            var second=workers.submit(save);
            assertNotEquals(first.get(10,java.util.concurrent.TimeUnit.SECONDS),
                second.get(10,java.util.concurrent.TimeUnit.SECONDS));
        }
    }
    @Test void anExplanationCannotReturnAfterTheBookIsWithdrawn() throws Exception{
        String book=((Map<?,?>)data.importReadingMaterial(CHILD,"雨天的小书","test",List.of("雨停了。"))).get("id").toString();
        data.publishReadingMaterial(CHILD,book,true);
        when(ai.explainReading(eq(3),eq("雨停了。"),anyString())).thenAnswer(call->{
            data.publishReadingMaterial(CHILD,book,false);
            return "这段旧讲解不可返回给设备";
        });
        assertThrows(xiaozhi.common.exception.RenException.class,()->data.explainReading(CHILD,book,0,"请解释这一段"));
    }
    @Test void retentionIncludesReviewAndBookmarksAndExpiredPlansStopBeingActive(){
        var plan=(Map<String,Object>)data.savePlan(CHILD,Map.of("title","expiry test","lessonIds",List.of("primary-pinyin"),"minutes",8,"days",1));data.publish(CHILD,plan.get("id").toString());
        var run=start();data.answerWeb(CHILD,run.get("id").toString(),Map.of("eventId","old","content","明天","stepIndex",0));
        data.saveReadingWeb(CHILD,"paper-boat",(Map<String,Object>)data.readWeb(CHILD,"paper-boat",0));
        String review=data.one("SELECT id FROM ai_edu_review WHERE child_id=?",CHILD).get("id").toString();
        for(int i=0;i<5;i++)data.reviewed(CHILD,review,Map.of("mastered",true));
        assertTrue(EducationService.number(data.one("SELECT interval_days FROM ai_edu_review WHERE id=?",review).get("interval_days"))<7,"review must be due before its record expires");
        db.update("UPDATE ai_edu_plan SET published_at=DATE_SUB(CURRENT_TIMESTAMP,INTERVAL 2 DAY) WHERE id=?",plan.get("id"));
        for(String table:List.of("ai_edu_run","ai_edu_review","ai_edu_bookmark"))db.update("UPDATE "+table+" SET updated_at=DATE_SUB(CURRENT_TIMESTAMP,INTERVAL 8 DAY) WHERE child_id=?",CHILD);
        db.update("UPDATE ai_edu_answer SET created_at=DATE_SUB(CURRENT_TIMESTAMP,INTERVAL 8 DAY) WHERE child_id=?",CHILD);
        data.cleanup();
        for(String table:List.of("ai_edu_run","ai_edu_answer","ai_edu_review","ai_edu_bookmark"))assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM "+table+" WHERE child_id=?",Integer.class,CHILD));
        assertEquals("EXPIRED",data.one("SELECT status FROM ai_edu_plan WHERE id=?",plan.get("id")).get("status"));assertNull(data.profile(CHILD).get("active_plan_id"));
        assertEquals(2,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_family",Integer.class));
    }
    @Test void clearingLearningRemovesScoresAndPlansButKeepsOtherFamilyAndMonitorIdentity(){
        start();data.review(CHILD,"WORD","明","明");data.erase(CHILD);
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_profile WHERE child_id=?",Integer.class,CHILD));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_review WHERE child_id=?",Integer.class,CHILD));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_child WHERE id=?",Integer.class,OTHER_CHILD));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_child WHERE id=?",Integer.class,CHILD));
    }
}
