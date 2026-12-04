package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.util.*;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.extension.ExtendWith;
import xiaozhi.support.FreshEducationTestDatabase;
import org.mockito.MockedStatic;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;
import xiaozhi.modules.security.user.SecurityUser;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

@ExtendWith(FreshEducationTestDatabase.class)
class WordLearningFlowTest {
    static final String FAMILY="f".repeat(32),OTHER="e".repeat(32),CHILD="c".repeat(32),OTHER_CHILD="b".repeat(32),MAC="30:ed:a0:2b:76:d0";
    JdbcTemplate db;EducationService data;EducationRuntime runtime;EducationAi ai;WordLearning words;EducationCatalog catalog;ObjectMapper json;MockedStatic<SecurityUser> security;
    @BeforeEach void prepare()throws Exception{
        db=FreshEducationTestDatabase.currentTemplate();
        FreshEducationTestDatabase.beforeDestructiveSetup(db);
        db.update("DELETE FROM ai_monitor_family");db.update("DELETE FROM ai_device");db.update("DELETE FROM ai_agent");
        db.update("INSERT INTO ai_monitor_family VALUES(?,'word-learning adult simulation',1),(?,'other simulation',2)",FAMILY,OTHER);db.update("INSERT INTO ai_monitor_member VALUES(?,1,'OWNER'),(?,2,'OWNER'),(?,3,'VIEWER')",FAMILY,OTHER,FAMILY);db.update("INSERT INTO ai_monitor_child VALUES(?,?,'adult simulation','2014-01-01',?,'EDUCATION_ONLY'),(?,?,'other simulation','2012-01-01',NULL,'EDUCATION_ONLY')",CHILD,FAMILY,"a".repeat(32),OTHER_CHILD,OTHER);db.update("INSERT INTO ai_agent VALUES(?,1)","a".repeat(32));db.update("INSERT INTO ai_device VALUES(?,?,?)","d".repeat(32),"a".repeat(32),MAC);
        json=new ObjectMapper();catalog=new EducationCatalog(json);ReflectionTestUtils.setField(catalog,"dictionaryLibrary",new DictionaryLibrary(json,java.nio.file.Path.of("target/unused-unit-data"),false));var repo=new WordLessonRepository(db,json);ReflectionTestUtils.setField(catalog,"wordLessons",repo);
        ai=mock(EducationAi.class);when(ai.grade(anyInt(),any(),anyString())).thenReturn(new EducationAi.Grade(90,"回答符合本题要求。可以再复习一次。","unit-model"));data=new EducationService(db,json,catalog,ai);words=new WordLearning(db,json,catalog,repo);ReflectionTestUtils.setField(data,"wordLearning",words);ReflectionTestUtils.setField(data,"wordLessons",repo);runtime=new EducationRuntime(data,catalog,ai,json,new EducationSpeech(catalog),new EducationLookupContext());ReflectionTestUtils.setField(runtime,"wordLearning",words);

        ReflectionTestUtils.setField(data,"familyReading",new FamilyReadingLibrary(db,json));
        security=mockStatic(SecurityUser.class);security.when(SecurityUser::getUserId).thenReturn(1L);data.saveProfile(CHILD,new HashMap<>(Map.of("grade",3,"semester","上","textbook","isolated test","enabled",true,"cloudConsent",true,"retentionDays",7)));
    }
    @AfterEach void close(){if(security!=null)security.close();if(data!=null)data.stop();}
    Map<String,Object> target(String word,String goal){return new LinkedHashMap<>(Map.of("query",word,"goal",goal));}
    Map<String,Object> lesson(String word,String goal){return (Map<String,Object>)words.createWeb(CHILD,target(word,goal));}
    @Test void preschoolWordPracticeAndPublishedFamilyReadingRetainStageZero() {
        db.update("UPDATE ai_monitor_child SET birth_date=? WHERE id=?",
            java.time.LocalDate.now(xiaozhi.modules.monitor.ChildAgeStages.ZONE).minusYears(3),CHILD);
        data.saveProfile(CHILD,Map.of("grade",0,"semester","上","textbook","学前听说","enabled",true,"cloudConsent",true,"retentionDays",7));
        String word=lesson("cat","meaning").get("lessonId").toString();
        catalog.suitable(word,0);
        assertNotNull(data.savePlan(CHILD,Map.of("title","学前词语活动","lessonIds",List.of(word),"minutes",3,"days",1)));
        var book=(Map<?,?>)data.createReadingMaterial(CHILD,Map.of("title","学前原创短句","author","成人模拟测试",
            "minGrade",0,"maxGrade",0,"text","小猫醒来了。","rightsConfirmed",true));
        String bookId=book.get("id").toString();data.publishReadingMaterial(CHILD,bookId,true);
        var reading=(Map<?,?>)data.readWeb(CHILD,bookId,null,"current");
        assertNotNull(reading);
        assertEquals("小猫醒来了。",reading.get("text"));
    }
    Map<String,Object> run(String id){return (Map<String,Object>)data.startWeb(CHILD,Map.of("lessonId",id));}
    Map<String,Object> turn(String text,Map<String,Object> mode){return (Map<String,Object>)runtime.turn(new HashMap<>(Map.of("mac",MAC,"text",text,"eventId",UUID.randomUUID().toString(),"mode",mode,"source","TEXT")));}
    @Test void targetsPreserveGoalAndSelectedReadingAndRejectInvalidReadings(){
        var first=target("行","pinyin");first.put("readingLabel","háng");words.saveReview(CHILD,first);var row=db.queryForMap("SELECT * FROM ai_edu_review WHERE child_id=?",CHILD);assertTrue(row.get("target_json").toString().contains("háng"));assertTrue(row.get("item_key").toString().startsWith("word:"));
        var second=target("行","pinyin");second.put("readingLabel","xíng");words.saveReview(CHILD,second);assertEquals(2,db.queryForObject("SELECT COUNT(*) FROM ai_edu_review WHERE child_id=?",Integer.class,CHILD));first.put("readingLabel","not-a-reading");assertThrows(RuntimeException.class,()->words.saveReview(CHILD,first));
    }
    @Test void spokenDueWordReviewRetainsTheSelectedReadingGoalAndSchedule(){
        var target=target("行","pinyin");target.put("readingLabel","háng");words.saveReview(CHILD,target);
        db.update("UPDATE ai_edu_review SET due_at=TIMESTAMPADD(DAY,-1,CURRENT_TIMESTAMP(3)) WHERE child_id=?",CHILD);
        var before=db.queryForMap("SELECT * FROM ai_edu_review WHERE child_id=?",CHILD);
        var result=turn("开始复习",Map.of());
        var mode=(Map<String,Object>)result.get("mode");
        assertEquals("lesson",mode.get("kind"));
        assertEquals("行",mode.get("query"));
        var run=data.run(CHILD,mode.get("runId").toString());
        var lesson=catalog.lesson(run.get("lesson_id").toString());
        assertEquals("háng",lesson.path("wordTarget").path("readingLabel").asText());
        assertEquals("pinyin",lesson.path("wordTarget").path("goal").asText());
        assertEquals(before,db.queryForMap("SELECT * FROM ai_edu_review WHERE child_id=?",CHILD));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));
    }
    @Test void brokenDueWordReviewProducesAUsefulCardWithoutCreatingAFalsePractice(){
        words.saveReview(CHILD,target("cat","spell"));
        db.update("UPDATE ai_edu_review SET due_at=TIMESTAMPADD(DAY,-1,CURRENT_TIMESTAMP(3)),target_json='{' WHERE child_id=?",CHILD);
        var result=turn("开始复习",Map.of());
        assertEquals("复习提示",((Map<?,?>)result.get("card")).get("title"));
        assertTrue(result.get("reply").toString().contains("资料暂时不完整"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_run",Integer.class));
    }
    @Test void legacyReviewIsUpgradedWithoutDiscardingItsIdentity(){data.review(CHILD,"WORD","cat","cat");String id=db.queryForObject("SELECT id FROM ai_edu_review WHERE child_id=?",String.class,CHILD);words.saveReview(CHILD,target("cat","meaning"));assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_review WHERE child_id=?",Integer.class,CHILD));assertEquals(id,db.queryForObject("SELECT id FROM ai_edu_review WHERE child_id=?",String.class,CHILD));}
    @Test void wordExerciseUsesExistingAnswersGradingRecordsReviewAndPlan()throws Exception{
        var created=lesson("banana","spell");String id=created.get("lessonId").toString();assertEquals(id,lesson("banana","spell").get("lessonId"));var exercise=catalog.lesson(id);assertEquals("banana",exercise.at("/steps/0/accepted/0").asText());var started=run(id);assertFalse(((Map<?,?>)started.get("step")).containsKey("accepted"));
        data.answerWeb(CHILD,started.get("id").toString(),Map.of("content","B—A—N—A—N—A","eventId","word-attempt"));var a=db.queryForMap("SELECT * FROM ai_edu_answer WHERE child_id=?",CHILD);assertEquals(100,a.get("rule_score"));assertThrows(RuntimeException.class,()->data.reviewed(CHILD,db.queryForObject("SELECT id FROM ai_edu_review WHERE child_id=?",String.class,CHILD),Map.of("mastered",true)));
        data.gradeNext();a=db.queryForMap("SELECT * FROM ai_edu_answer WHERE child_id=?",CHILD);assertEquals("DONE",a.get("ai_status"));assertEquals(90,a.get("ai_score"));var records=(Map<?,?>)data.records(CHILD,1,"current");assertEquals(1,records.get("total"));var record=(Map<?,?>)((List<?>)records.get("items")).getFirst();assertTrue(record.get("lesson_title").toString().contains("banana"));assertNotNull(record.get("word_target"));String review=db.queryForObject("SELECT id FROM ai_edu_review WHERE child_id=?",String.class,CHILD);data.reviewed(CHILD,review,Map.of("mastered",true));
        var plan=(Map<?,?>)data.savePlan(CHILD,Map.of("title","词条计划","lessonIds",List.of(id),"minutes",5,"days",3));data.publish(CHILD,plan.get("id").toString());var voice=turn("开始今天的课程",Map.of());assertEquals("lesson",((Map<?,?>)voice.get("mode")).get("kind"));assertTrue(voice.get("reply").toString().contains("字母拼写"));
    }
    @Test void browsingEventsAreDeduplicatedAndNeverCreateAnswersOrMastery(){
        var action=target("明","meaning");action.putAll(Map.of("kind","LOOKUP","eventId","same-observed-action","ageStage","current"));words.activity(CHILD,action);words.activity(CHILD,action);assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_event WHERE kind='DICTIONARY_LOOKUP'",Integer.class));assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer",Integer.class));assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_review",Integer.class));var page=(Map<?,?>)words.activities(CHILD,"current",1);assertEquals(1,page.get("total"));action.put("ageStage","6-9");assertThrows(RuntimeException.class,()->words.activity(CHILD,action));
    }
    @Test void otherChildrenViewersAndHistoricalStagesCannotStartOrPlanTheExercise(){
        String id=lesson("ship","spell").get("lessonId").toString();assertThrows(RuntimeException.class,()->data.start(OTHER_CHILD,id,MAC));security.when(SecurityUser::getUserId).thenReturn(3L);assertThrows(RuntimeException.class,()->words.createWeb(CHILD,target("cat","spell")));assertThrows(RuntimeException.class,()->words.saveReview(CHILD,target("cat","meaning")));security.when(SecurityUser::getUserId).thenReturn(1L);
        db.update("UPDATE ai_monitor_child SET birth_date='2008-01-01' WHERE id=?",CHILD);assertThrows(RuntimeException.class,()->run(id));assertThrows(RuntimeException.class,()->data.savePlan(CHILD,Map.of("title","wrong stage","lessonIds",List.of(id),"minutes",5,"days",3)));
    }
    @Test void unsupportedPhonicsIsNotInventedAndPhonicsGroupsAreNotCollapsedToPlainSpelling(){assertThrows(RuntimeException.class,()->lesson("astronomy","phonics"));var created=lesson("ship","phonics");var step=catalog.lesson(created.get("lessonId").toString()).path("steps").get(0);assertEquals(100,EducationService.ruleScore(step,"sh / i / p"));assertEquals(0,EducationService.ruleScore(step,"s h i p"));}
    @Test void readingLookupReturnsToTheSameBookAndParagraph(){var read=turn("读纸船的一天",Map.of());var mode=(Map<String,Object>)read.get("mode");assertEquals("read",mode.get("kind"));var lookup=turn("查一下明",mode);var dictionary=(Map<String,Object>)lookup.get("mode");assertEquals("dictionary",dictionary.get("kind"));assertTrue(dictionary.containsKey("returnReading"));var back=turn("继续阅读",dictionary);var restored=(Map<?,?>)back.get("mode");assertEquals("read",restored.get("kind"));assertEquals(mode.get("bookId"),restored.get("bookId"));assertEquals(mode.get("index"),restored.get("index"));}
    @Test void clearingLearningAlsoRemovesWordLessonSnapshots(){lesson("banana","spell");assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_word_lesson WHERE child_id=?",Integer.class,CHILD));data.erase(CHILD);assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_word_lesson WHERE child_id=?",Integer.class,CHILD));}
    @Test void pinyinStrokeAndMeaningExercisesUseVerifiedMaterials(){String stroke=lesson("明","stroke").get("lessonId").toString();assertEquals("8",catalog.lesson(stroke).at("/steps/0/accepted/0").asText());var target=target("行","pinyin");target.put("readingLabel","háng");String pinyin=((Map<?,?>)words.createWeb(CHILD,target)).get("lessonId").toString();assertEquals("háng",catalog.lesson(pinyin).at("/wordTarget/readingLabel").asText());assertEquals(100,EducationService.ruleScore(catalog.lesson(pinyin).at("/steps/0"),"hang2"));assertNotNull(lesson("明","meaning").get("lessonId"));}
    @Test void historicalSelectionsAreRejectedEvenWhenCalledDirectly(){var target=target("cat","spell");target.put("ageStage","6-9");assertThrows(RuntimeException.class,()->words.createWeb(CHILD,target));assertThrows(RuntimeException.class,()->words.saveReview(CHILD,target));assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_word_lesson",Integer.class));}

    @Test void nextLessonMatchesDeviceAndIgnoresOldOrOtherStageRuns() {
        var draft = (Map<?, ?>) data.savePlan(CHILD, Map.of("title","课程顺序","lessonIds",
            List.of("primary-pinyin","primary-phonics"),"minutes",8,"days",3));
        data.publish(CHILD,draft.get("id").toString());
        String stage = data.currentAgeStage(CHILD);
        db.update("INSERT INTO ai_edu_run(id,child_id,lesson_id,grade,age_stage,status,created_at,updated_at) VALUES(?,?,?,?,?,'COMPLETED',DATE_SUB(NOW(),INTERVAL 1 DAY),DATE_SUB(NOW(),INTERVAL 1 DAY))",
            EducationService.id(),CHILD,"primary-pinyin",3,stage);
        db.update("INSERT INTO ai_edu_run(id,child_id,lesson_id,grade,age_stage,status) VALUES(?,?,?,?,?,'COMPLETED')",
            EducationService.id(),CHILD,"primary-pinyin",3,"6-9");
        var workspace = (Map<?, ?>) data.workspace(CHILD,"current");
        assertEquals("primary-pinyin",((Map<?, ?>) workspace.get("currentPlan")).get("next_lesson_id"));
        var voice = turn("开始今天的课程",Map.of());
        String runId = ((Map<?, ?>) voice.get("mode")).get("runId").toString();
        assertEquals("primary-pinyin",data.ownedRun(CHILD,runId).get("lesson_id"));
        db.update("UPDATE ai_edu_run SET status='COMPLETED',updated_at=CURRENT_TIMESTAMP(3) WHERE id=?",runId);
        workspace = (Map<?, ?>) data.workspace(CHILD,"current");
        var current = (Map<?, ?>) workspace.get("currentPlan");
        assertEquals("primary-phonics",current.get("next_lesson_id"));
        assertEquals(1L,current.get("completed_count"));
        assertNull(((Map<?, ?>) data.workspace(CHILD,"6-9")).get("currentPlan"));
    }

    @Test void knowledgePreviewPublishResumeAndCitationUseTheSameOriginalText() throws Exception {
        String original = "小苗把杯子放在窗边，观察水珠慢慢消失。";
        var draft = (Map<?, ?>) data.createReadingMaterial(CHILD,Map.of(
            "title","窗边的水珠","author","原创示例","minGrade",3,"maxGrade",4,
            "text","小苗倒了一点水。\n"+original,"rightsConfirmed",true));
        String id = draft.get("id").toString();
        var preview = (Map<?, ?>) data.previewReadingMaterial(CHILD,id,1);
        assertEquals(original,preview.get("text"));
        assertThrows(RuntimeException.class,()->data.readWeb(CHILD,id,null,"current"));
        security.when(SecurityUser::getUserId).thenReturn(2L);
        assertThrows(RuntimeException.class,()->data.previewReadingMaterial(CHILD,id,0));
        security.when(SecurityUser::getUserId).thenReturn(1L);
        data.publishReadingMaterial(CHILD,id,true);
        assertTrue(((List<?>) data.books(CHILD,"窗边")).stream().anyMatch(row->id.equals(((Map<?, ?>) row).get("id"))));
        var selected=(Map<String,Object>)data.readWeb(CHILD,id,1,"current");
        assertTrue(Boolean.TRUE.equals(((Map<?,?>)data.saveReadingWeb(CHILD,id,selected)).get("saved")));
        assertEquals(original,((Map<?, ?>) data.readWeb(CHILD,id,null,"current")).get("text"));
        when(ai.explainReading(3,original,"解释这一段")).thenReturn("她在仔细观察杯子里的水是怎样变化的。");
        var explanation = (Map<?, ?>) data.explainReadingWeb(CHILD,id,"current",Map.of("index",1,"question","解释这一段"));
        assertEquals(preview,explanation.get("citation"));
        var voice = turn("读窗边的水珠",Map.of());
        assertEquals(original,voice.get("reply"));
        var explained = turn("解释这一段",(Map<String,Object>) voice.get("mode"));
        assertTrue(explained.get("reply").toString().contains("《窗边的水珠》第2段"));
        data.publishReadingMaterial(CHILD,id,false);
        assertThrows(RuntimeException.class,()->data.readWeb(CHILD,id,null,"current"));
        assertThrows(RuntimeException.class,()->data.explainReadingWeb(CHILD,id,"current",Map.of("index",1,"question","解释这一段")));
    }

    @Test void retiredKnowledgeDocumentsHaveNoControllerEntry() {
        for (var method : EducationController.class.getDeclaredMethods()) {
            assertFalse(method.getName().equals("publishRagDocument") || method.getName().equals("previewRagDocument"));
        }
    }

    @Test void sharedOriginalHasIndependentAssignmentsAndResumesAcrossWebAndVoice() throws Exception {
        String sibling="s".repeat(32);
        db.update("INSERT INTO ai_monitor_child VALUES(?,?,'second adult simulation','2012-01-01',NULL,'EDUCATION_ONLY')",sibling,FAMILY);
        data.saveProfile(sibling,Map.of("grade",7,"semester","上","textbook","isolated test","enabled",true,"cloudConsent",true,"retentionDays",7));
        var importer=new EducationBooks(data,json);
        var file=new org.springframework.mock.web.MockMultipartFile("file","窗台小书.txt","text/plain",
            "第一段写窗台。\n第二段写雨滴。\n第三段写天空。".getBytes(java.nio.charset.StandardCharsets.UTF_8));
        var draft=(Map<?,?>)importer.importBook(CHILD,file,true,"窗台小书","测试作者");
        String book=draft.get("id").toString();
        assertEquals(book,((Map<?,?>)data.createReadingMaterial(sibling,Map.of("title","窗台小书","author","测试作者",
            "text","第一段写窗台。\n第二段写雨滴。\n第三段写天空。","rightsConfirmed",true))).get("id"));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_book",Integer.class));
        assertThrows(RuntimeException.class,()->data.readWeb(CHILD,book,0));
        data.publishReadingMaterial(CHILD,book,true,Map.of("minGrade",2,"maxGrade",4));
        assertThrows(RuntimeException.class,()->data.publishReadingMaterial(sibling,book,true,Map.of("minGrade",2,"maxGrade",4)));
        assertThrows(RuntimeException.class,()->data.readWeb(sibling,book,0));
        var choices=turn("有什么书",Map.of());
        assertTrue(choices.get("reply").toString().contains("1. 窗台小书"));
        assertEquals("第一段写窗台。",turn("读第一本",(Map<String,Object>)choices.get("mode")).get("reply"));
        var selected=(Map<String,Object>)data.readWeb(CHILD,book,1);
        assertTrue(Boolean.TRUE.equals(((Map<?,?>)data.saveReadingWeb(CHILD,book,selected)).get("saved")));
        var resumed=turn("继续读",Map.of());
        assertEquals("第二段写雨滴。",resumed.get("reply"));
        when(ai.explainReading(3,"第二段写雨滴。","解释这一段")).thenReturn("这段在观察雨滴。");
        assertTrue(turn("解释这一段",(Map<String,Object>)resumed.get("mode")).get("reply").toString().contains("《窗台小书》第2段"));
        var next=turn("下一段",(Map<String,Object>)resumed.get("mode"));
        var delivered=new HashMap<>((Map<String,Object>)next.get("readingPosition"));
        delivered.put("mac",MAC);
        assertTrue(Boolean.TRUE.equals(runtime.readingPosition(delivered).get("saved")));
        assertEquals(2,((Map<?,?>)data.readWeb(CHILD,book,null)).get("index"));
        data.publishReadingMaterial(sibling,book,true,Map.of("minGrade",7,"maxGrade",8));
        assertEquals(0,((Map<?,?>)data.readWeb(sibling,book,null)).get("index"));
        data.publishReadingMaterial(CHILD,book,false);
        assertThrows(RuntimeException.class,()->data.readWeb(CHILD,book,null));
        assertThrows(RuntimeException.class,()->data.explainReadingWeb(CHILD,book,"current",Map.of("index",1,"question","解释这一段")));
        assertEquals(0,((Map<?,?>)data.readWeb(sibling,book,null)).get("index"));
        data.publishReadingMaterial(CHILD,book,true);
        assertEquals(2,((Map<?,?>)data.readWeb(CHILD,book,null)).get("index"));
        db.update("""
            INSERT INTO ai_edu_reading_material(id,child_id,title,author,min_grade,max_grade,paragraphs_json,content_hash)
            VALUES(?,?,?, ?,3,3,'["历史正文"]',?)
            """,book,CHILD,"窗台小书","测试作者","0".repeat(64));
        data.deleteBook(CHILD,book);
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_reading_material WHERE id=?",Integer.class,book));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_edu_bookmark WHERE book_id=?",Integer.class,book));
    }
}
