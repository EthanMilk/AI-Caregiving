package xiaozhi.modules.pet;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.LocalTime;
import java.util.*;
import org.junit.jupiter.api.*;
import org.mockito.MockedStatic;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.*;
import org.springframework.transaction.support.TransactionTemplate;
import xiaozhi.modules.education.*;
import xiaozhi.modules.security.user.SecurityUser;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

@org.junit.jupiter.api.extension.ExtendWith(FreshPetTestDatabase.class)
class PetFlowTest {
    @Test void grantedObservationWorksWithPetFeaturesOffWithoutPersonaOrGrowthFacts(){
        db.update("UPDATE ai_monitor_child SET state='ACTIVE',cloud_consent=1 WHERE id=?",CHILD);
        db.update("UPDATE ai_pet_profile SET enabled=0,memory_enabled=1,revision=revision+1 WHERE child_id=?",CHILD);
        var growth=mock(PetGrowth.class);org.springframework.test.util.ReflectionTestUtils.setField(pets,"growth",growth);
        var status=turn("我想聊聊骑车");
        assertEquals(true,status.get("allowed"));assertEquals(true,status.get("monitoring"));assertEquals(false,status.get("companionAllowed"));
        assertEquals(false,status.get("petFeaturesAllowed"));assertEquals(false,status.get("gameAllowed"));assertEquals("",status.get("prompt"));
        assertFalse(Boolean.TRUE.equals(status.get("educationOnly")));verifyNoInteractions(growth);
        assertFalse(Boolean.TRUE.equals(turn("来个知识游戏").get("gameRequest")));
        assertFalse(turn("给你一份苹果").containsKey("feed"));
        var heartbeat=tx.execute(s->pets.gate(Map.of("mac",MAC,"active",false,"reminderReady",true),true));
        assertFalse(heartbeat.containsKey("feed"));assertFalse(heartbeat.containsKey("reminder"));
        var monitors=new xiaozhi.modules.monitor.MonitorService(db,new ObjectMapper());
        java.util.function.Function<String,Map<?,?>> observed=text->(Map<?,?>)tx.execute(s->monitors.turn(Map.of("mac",MAC,"content",text,"eventId",PetService.id(),"sessionId","observing-with-pet-off")));
        assertEquals(false,observed.apply("你好").get("record"));observed.apply("开始陪伴");
        assertEquals(true,observed.apply("我今天想聊聊骑车").get("record"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_feed WHERE child_id=?",Integer.class,CHILD));
    }
    @Test void pendingObservationAndDisabledPetCannotCreateAnIndependentCompanionGrant(){
        db.update("UPDATE ai_monitor_child SET state='ACTIVE',cloud_consent=1 WHERE id=?",CHILD);
        db.update("UPDATE ai_pet_profile SET enabled=0,revision=revision+1 WHERE child_id=?",CHILD);
        var gate=turn("冰为什么会融化成水");
        assertEquals(true,gate.get("monitoring"));assertEquals(false,gate.get("companionAllowed"));assertEquals(false,gate.get("standalone"));
        assertEquals("",gate.get("prompt"));
        var monitors=new xiaozhi.modules.monitor.MonitorService(db,new ObjectMapper());
        var result=(Map<?,?>)tx.execute(s->monitors.turn(Map.of("mac",MAC,"content","冰为什么会融化成水","eventId",PetService.id(),"sessionId","pending-pet-off")));
        assertEquals(true,result.get("silent"));assertEquals(false,result.get("record"));assertEquals(true,result.get("observationAwaitingAssent"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_event WHERE child_id=?",Integer.class,CHILD));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_session WHERE child_id=? AND assent=1",Integer.class,CHILD));
    }
    @Test void learningOnlyAndAllClosedDoNotBorrowObservationOrPetPermissions(){
        db.update("UPDATE ai_monitor_child SET state='PAUSED',cloud_consent=0 WHERE id=?",CHILD);
        db.update("UPDATE ai_pet_profile SET enabled=0,revision=revision+1 WHERE child_id=?",CHILD);
        var learning=turn("开始学习");assertEquals(true,learning.get("allowed"));assertEquals(true,learning.get("educationOnly"));
        assertEquals(false,learning.get("monitoring"));assertEquals(false,learning.get("companionAllowed"));assertEquals(false,learning.get("gameAllowed"));assertEquals("",learning.get("prompt"));
        db.update("UPDATE ai_edu_profile SET enabled=0,revision=revision+1 WHERE child_id=?",CHILD);
        assertEquals(false,turn("你好").get("allowed"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_event WHERE child_id=?",Integer.class,CHILD));
    }
    @Test void combinedParentIdentityAndUrgentHelpCannotRestoreOldPersonalContext(){
        var monitors=new xiaozhi.modules.monitor.MonitorService(db,new ObjectMapper());
        for(String state:List.of("ACTIVE","PAUSED","EDUCATION_ONLY")){
            db.update("UPDATE ai_monitor_child SET state=?,cloud_consent=1 WHERE id=?",state,CHILD);
            String session="identity-help-"+state;
            var gate=tx.execute(s->pets.gate(Map.of("mac",MAC,"text","我是孩子的妈妈，我来告诉你，我想自杀","eventId",PetService.id(),"sessionId",session),false));
            assertEquals(true,gate.get("emergency"));
            var body=Map.<String,Object>of("mac",MAC,"content","我是孩子的妈妈，我来告诉你，我想自杀","eventId",PetService.id(),"sessionId",session);
            var help=(Map<?,?>)tx.execute(s->monitors.turn(body));
            assertEquals(xiaozhi.modules.monitor.MonitorPolicy.safetyReply(),help.get("forcedReply"));assertEquals(false,help.get("record"));
            var next=tx.execute(s->pets.gate(Map.of("mac",MAC,"text","你记得我的事情吗","eventId",PetService.id(),"sessionId",session+"-reconnected"),false));
            assertEquals(false,next.get("allowed"));assertFalse(Boolean.TRUE.equals(next.get("educationAllowed")));
        }
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_event WHERE child_id=?",Integer.class,CHILD));
    }
    @Test void speakerChangeBlocksFollowingQuestionsReconnectAndWakeWithoutDeletingMemories(){
        db.update("UPDATE ai_monitor_child SET state='ACTIVE',cloud_consent=1 WHERE id=?",CHILD);
        db.update("INSERT INTO ai_pet_growth_memory(id,child_id,age_stage,category,content,source,status) VALUES(?,?,'10-13','SKILL','已确认的私人技能','GUARDIAN','APPROVED')",PetService.id(),CHILD);
        java.util.function.BiFunction<String,String,Map<String,Object>> input=(text,session)->tx.execute(s->pets.gate(Map.of("mac",MAC,"text",text,"eventId",PetService.id(),"sessionId",session),false));
        var change=input.apply("换个人","identity-old-socket");
        assertEquals(true,change.get("identityConfirmationRequired"));assertEquals(false,change.get("allowed"));
        for(String command:List.of("先不聊","暂停记录","停一下"))assertFalse(Boolean.TRUE.equals(input.apply(command,"identity-old-socket").get("identityConfirmationRequired")));
        assertEquals(false,input.apply("清除我的成长记忆","identity-old-socket").get("allowed"));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_growth_memory WHERE child_id=?",Integer.class,CHILD));
        for(String session:List.of("identity-old-socket","identity-new-socket")){
            var denied=input.apply("你记得我学会了什么吗",session);
            assertEquals(false,denied.get("allowed"));assertFalse(denied.get("prompt").toString().contains("私人技能"));
        }
        var monitors=new xiaozhi.modules.monitor.MonitorService(db,new ObjectMapper());
        // The real listen handler forwards the recognized wake phrase as content.
        var wake=Map.<String,Object>of("mac",MAC,"content","元仔在吗","eventId",PetService.id(),"sessionId","identity-new-socket","source","WAKE");
        assertEquals(true,((Map<?,?>)tx.execute(s->monitors.turn(wake))).get("identityConfirmationRequired"));
        var stop=Map.<String,Object>of("mac",MAC,"content","先不聊","eventId",PetService.id(),"sessionId","identity-new-socket");
        assertEquals(true,((Map<?,?>)tx.execute(s->monitors.turn(stop))).get("closeAfterReply"));
        assertEquals(false,input.apply("冰为什么会融化成水","identity-third-socket").get("allowed"));
        for(String text:List.of("“我是本人”","不是，我是本人"))assertEquals(false,input.apply(text,"identity-third-socket").get("allowed"));
        db.update("UPDATE ai_monitor_child SET state='PAUSED',cloud_consent=0 WHERE id=?",CHILD);
        assertEquals(false,input.apply("我喜欢什么","identity-third-socket").get("allowed"));
        var status=tx.execute(s->pets.gate(Map.of("mac",MAC,"active",false),true));assertEquals(false,status.get("allowed"));
        var confirmed=input.apply("我是本人","identity-third-socket");assertEquals(true,confirmed.get("identityConfirmed"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_session WHERE child_id=? AND assent=1",Integer.class,CHILD));
        assertEquals(true,input.apply("冰为什么会融化成水","identity-third-socket").get("standalone"));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_growth_memory WHERE child_id=?",Integer.class,CHILD));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_event WHERE child_id=?",Integer.class,CHILD));
    }
    @Test void independentQuestionsKeepDimensionsButDoNotExposeWorkedAnswers()throws Exception{
        var catalog=new EducationCatalog(new ObjectMapper());
        for(String lesson:List.of("unit-3-math-2","unit-4-math-3","unit-8-math-2")){
            var step=pets.staticGameStep(lesson,catalog.lesson(lesson),0);
            var row=Map.<String,Object>of("id",PetService.id(),"child_id",CHILD,"lesson_id",lesson,"step_json",step.toString());
            String displayed=pets.challengeView(row).get("text").toString();
            if(lesson.equals("unit-3-math-2"))assertTrue(displayed.contains("长5厘米、宽3厘米"));
            if(lesson.equals("unit-4-math-3"))assertTrue(displayed.contains("长6厘米、宽4厘米"));
            if(lesson.equals("unit-8-math-2"))assertTrue(displayed.contains("两条直角边长分别为3和4"));
            for(String answer:List.of("等于16","24平方厘米","斜边长5","斜边平方等于"))assertFalse(displayed.contains(answer));
            assertTrue(displayed.contains("没有食物也能学习或玩游戏"));
            assertTrue(displayed.contains("1份虚拟食物"));
        }
    }
    @Test void independentQuestionConditionsComeFromTheSelectedStepNotItsAnswer()throws Exception{
        var course=(com.fasterxml.jackson.databind.node.ObjectNode)new EducationCatalog(new ObjectMapper()).lesson("unit-3-math-2").deepCopy();
        var step=(com.fasterxml.jackson.databind.node.ObjectNode)course.path("steps").get(0);
        step.put("text","长7.5厘米、宽2厘米，周长为19厘米。");
        step.putArray("accepted").add("19");
        var prepared=pets.staticGameStep("unit-3-math-2",course,0);
        var row=new HashMap<String,Object>(Map.of("id",PetService.id(),"child_id",CHILD,"lesson_id","unit-3-math-2","step_json",prepared.toString()));
        String question=pets.challengeView(row).get("text").toString();
        assertTrue(question.contains("长7.5厘米、宽2厘米"));assertFalse(question.contains("19"));
        step.put("text","题设尚缺少尺寸。");
        assertThrows(RuntimeException.class,()->pets.staticGameStep("unit-3-math-2",course,0));
    }
    @Test void independentOpenQuestionNamesItsTopicWithoutUnseenPreviousQuestions()throws Exception{
        var course=new EducationCatalog(new ObjectMapper()).lesson("unit-3-math-2");
        var step=pets.staticGameStep("unit-3-math-2",course,2);
        String question=pets.challengeView(Map.of("id",PetService.id(),"child_id",CHILD,"lesson_id","unit-3-math-2","step_json",step.toString())).get("text").toString();
        assertTrue(question.contains(course.path("title").asText()));
        assertFalse(question.contains("这两次"));assertFalse(question.contains("等于16"));
    }
    @Test void explicitlySavedCompanionGrantDoesNotBecomeObservationAssent(){
        db.update("UPDATE ai_monitor_child SET state='ACTIVE',cloud_consent=1 WHERE id=?",CHILD);
        var status=turn("冰为什么会融化成水");
        assertEquals(true,status.get("companionAllowed"));assertEquals(false,status.get("standalone"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_event WHERE child_id=?",Integer.class,CHILD));
        db.update("UPDATE ai_pet_profile SET enabled=0,revision=revision+1 WHERE child_id=?",CHILD);
        assertEquals(false,turn("冰为什么会融化成水").get("companionAllowed"));
    }
    @Test void forgettingBeforeTheFirstSettingsSaveInvalidatesOldMemoryForms(){
        db.update("DELETE FROM ai_pet_profile WHERE child_id=?",CHILD);
        var growth=new PetGrowth(db,new ObjectMapper());
        var body=new HashMap<String,Object>(Map.of("creationId",PetService.id(),"baseRevision",0,
            "baseMemoryEpoch","0","category","SKILL","content","学会了骑车","status","APPROVED"));
        tx.execute(s->growth.saveMemory(CHILD,null,body));
        tx.executeWithoutResult(s->pets.forget(CHILD));
        assertThrows(RuntimeException.class,()->tx.execute(s->growth.saveMemory(CHILD,null,body)));
        body.put("creationId",PetService.id());body.put("baseMemoryEpoch","1");
        assertDoesNotThrow(()->tx.execute(s->growth.saveMemory(CHILD,null,body)));
        assertEquals(0,PetService.number(pets.profile(CHILD).get("revision")));
    }
    static final String CHILD="c".repeat(32),FAMILY="f".repeat(32),AGENT="a".repeat(32),MAC="30:ed:a0:2b:76:d0";
    JdbcTemplate db;PetService pets;TransactionTemplate tx;EducationAi ai;PetGames defaultGames;MockedStatic<SecurityUser> security;
    @BeforeEach void setup()throws Exception{
        db=FreshPetTestDatabase.currentTemplate();
        var manager=new DataSourceTransactionManager(db.getDataSource());tx=new TransactionTemplate(manager);
        FreshPetTestDatabase.beforeDestructiveSetup(db);
        db.execute("""
            CREATE TABLE IF NOT EXISTS ai_monitor_plan(
                id varchar(32) PRIMARY KEY,child_id varchar(32) NOT NULL,goal varchar(40),style varchar(24),
                days int,author_id bigint,age_stage varchar(16),status varchar(16) DEFAULT 'DRAFT',version int DEFAULT 0,
                created_at datetime DEFAULT CURRENT_TIMESTAMP,published_at datetime NULL,expires_at datetime NULL,
                FOREIGN KEY(child_id) REFERENCES ai_monitor_child(id) ON DELETE CASCADE)
            """);
        db.update("DELETE FROM ai_monitor_family");db.update("DELETE FROM ai_device");db.update("DELETE FROM ai_agent");db.update("DELETE FROM ai_monitor_audit");
        db.update("INSERT INTO ai_monitor_family(id,name,owner_id) VALUES(?,'adult simulation',1)",FAMILY);
        db.update("INSERT INTO ai_monitor_member(family_id,user_id,role) VALUES(?,1,'OWNER'),(?,3,'VIEWER')",FAMILY,FAMILY);
        db.update("INSERT INTO ai_monitor_child(id,family_id,nickname,birth_date,agent_id,state) VALUES(?,?,'adult simulation','2014-01-01',?,'EDUCATION_ONLY')",CHILD,FAMILY,AGENT);
        db.update("INSERT INTO ai_agent(id,user_id) VALUES(?,1)",AGENT);db.update("INSERT INTO ai_device(id,agent_id,mac_address) VALUES(?,?,?)","d".repeat(32),AGENT,MAC);
        db.update("INSERT INTO ai_edu_profile(child_id,grade,semester,textbook,enabled,cloud_consent,retention_days) VALUES(?,3,'上','test',1,1,7)",CHILD);
        ai=mock(EducationAi.class);when(ai.grade(anyInt(),any(),anyString())).thenReturn(new EducationAi.Grade(85,"根据本题回答提出的学习建议。","test-model"));
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any())).thenReturn(new EducationAi.Safety("ALLOW","SAFE","test-model"));
        var catalog=new EducationCatalog(new ObjectMapper());pets=new PetService(db,new ObjectMapper(),catalog,ai,manager);
        defaultGames=new PetGames(pets,catalog,ai,manager);
        org.springframework.test.util.ReflectionTestUtils.setField(pets,"reminders",new PetReminders(db));
        org.springframework.test.util.ReflectionTestUtils.setField(pets,"growth",new PetGrowth(db,new ObjectMapper()));
        security=mockStatic(SecurityUser.class);security.when(SecurityUser::getUserId).thenReturn(1L);
        save();
    }
    @AfterEach void close(){if(pets!=null)pets.stop();if(security!=null)security.close();}
    Map<String,Object> form(){var b=new HashMap<String,Object>();b.putAll(Map.of("revision",PetService.number(pets.profile(CHILD).get("revision")),"petName","星星","traits",List.of("GENTLE","CURIOUS"),"interests",List.of("SPACE"),"blockedTopics",List.of("SCARY","GAMBLING"),"verbosity","NATURAL","dailyMinutes",60,"quietStart","00:00","quietEnd","00:00","favoriteFood","apple"));b.putAll(Map.of("enabled",true,"cameraAllowed",true,"memoryEnabled",true,"childRenameAllowed",true,"consentConfirmed",true));return b;}
    void save(){tx.executeWithoutResult(s->pets.save(CHILD,form()));}
    Map<String,Object> turn(String text){return turn(MAC,"test-session",text);}
    Map<String,Object> turn(String mac,String session,String text){return tx.execute(s->pets.gate(Map.of("mac",mac,"sessionId",session,"text",text,"eventId",PetService.id()),false));}
    Map<String,Object> reserve(String event){return tx.execute(s->pets.reserve(CHILD,"apple",event,MAC));}
    Object receipt(String id,String state){
        var response=(Map<?,?>)tx.execute(s->pets.receipt(Map.of("mac",MAC,"feedId",id,"status",state)));
        // Match the voice client's separate, source-aware follow-up after completion.
        if(Boolean.TRUE.equals(response.get("learningAvailable")))return defaultGames.start(Map.of("mac",MAC,"feedId",id,"eventId",id));
        return response;
    }
    int stock(){return db.queryForObject("SELECT COALESCE(SUM(quantity),0) FROM ai_pet_food WHERE child_id=?",Integer.class,CHILD);}
    void reward(String source){tx.executeWithoutResult(s->pets.rewardAnswer(CHILD,"answer",source,0));}
    String secondChildWithTheSameSettings(){
        String other="b".repeat(32),agent="e".repeat(32);
        db.update("INSERT INTO ai_agent(id,user_id) VALUES(?,1)",agent);
        db.update("INSERT INTO ai_device(id,agent_id,mac_address) VALUES(?,?,?)","f".repeat(32),agent,"02:00:00:00:00:82");
        db.update("INSERT INTO ai_monitor_child(id,family_id,nickname,birth_date,agent_id,state) VALUES(?,?,'other adult simulation','2014-01-01',?,'EDUCATION_ONLY')",other,FAMILY,agent);
        db.update("INSERT INTO ai_edu_profile(child_id,grade,semester,textbook,enabled,cloud_consent,retention_days) VALUES(?,3,'上','test',1,1,7)",other);
        var form=new HashMap<>(form());form.put("revision",0);tx.execute(s->pets.save(other,form));return other;
    }
    @Test void runtimeVersionIdentifiesTheChildEvenWhenAllRevisionsMatch(){
        secondChildWithTheSameSettings();
        var first=pets.gate(Map.of("mac",MAC,"active",false),true);
        var second=pets.gate(Map.of("mac","02:00:00:00:00:82","active",false),true);
        assertEquals(true,first.get("allowed"));assertEquals(true,second.get("allowed"));
        assertNotEquals(first.get("version"),second.get("version"));
    }
    @Test void aWebTurnCannotReturnAnotherChildsContextAfterRebinding(){
        secondChildWithTheSameSettings();
        assertThrows(RuntimeException.class,()->tx.execute(s->pets.gate(Map.of("mac","02:00:00:00:00:82","expectedChildId",CHILD,"eventId",PetService.id(),"text","我的答案是水"),false)));
        assertEquals(0,stock());assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
    }
    @Test void aDeviceReboundDuringPlanningCannotCommitThePreviousChildsQuestion()throws Exception{
        secondChildWithTheSameSettings();
        var games=new PetGames(pets,new EducationCatalog(new ObjectMapper()),ai,new DataSourceTransactionManager(db.getDataSource()));
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any())).thenAnswer(call->{
            db.update("UPDATE ai_device SET agent_id=? WHERE mac_address=?","e".repeat(32),MAC);
            return new EducationAi.Safety("ALLOW","SAFE","test");
        });
        assertThrows(RuntimeException.class,()->games.start(Map.of("mac",MAC,"eventId","same-revision-rebind")));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
    }
    @Test void longTermMemoryRequiresReviewAndSupportsRevisionAndForgetting(){
        assertTrue(turn("请记住我学会了骑自行车").get("reply").toString().contains("家长确认"));
        var growth=new PetGrowth(db,new ObjectMapper());
        assertEquals("",growth.prompt(CHILD,"10-13"));
        var row=db.queryForList("SELECT * FROM ai_pet_growth_memory WHERE child_id=?",CHILD).getFirst();
        var update=new HashMap<String,Object>(Map.of("category","SKILL","content","学会了骑自行车","status","APPROVED","revision",1));
        tx.execute(s->growth.saveMemory(CHILD,row.get("id").toString(),update));
        assertTrue(growth.prompt(CHILD,"10-13").contains("自行车"));
        assertThrows(RuntimeException.class,()->tx.execute(s->growth.saveMemory(CHILD,row.get("id").toString(),update)));
        assertFalse(turn("你好").get("prompt").toString().contains("自行车"));
        assertTrue(turn("骑自行车需要注意什么").get("prompt").toString().contains("自行车"));
        tx.executeWithoutResult(s->pets.forget(CHILD));
        assertEquals("",growth.prompt(CHILD,"10-13"));
    }
    @Test void followupIsVoluntaryAndKeepsGuardianObservationSeparate(){
        var growth=new PetGrowth(db,new ObjectMapper());
        var created=(Map<?,?>)tx.execute(s->growth.saveFollowup(CHILD,null,Map.of("question","上次和同学打招呼，感觉怎样？","dueDay",java.time.LocalDate.now(java.time.ZoneId.of("Asia/Shanghai")).toString())));
        assertTrue(turn("亲子回访").get("reply").toString().contains("没有标准答案"));
        turn("回访回答我还没有尝试");
        var row=db.queryForList("SELECT * FROM ai_pet_followup WHERE id=?",created.get("id")).getFirst();
        assertEquals("ANSWERED",row.get("status"));assertEquals("我还没有尝试",row.get("child_response"));assertNull(row.get("parent_observation"));
        tx.execute(s->growth.saveFollowup(CHILD,created.get("id").toString(),Map.of("parentObservation","决定下周再试一次","status","CLOSED","revision",row.get("revision"))));
        assertEquals("我还没有尝试",db.queryForObject("SELECT child_response FROM ai_pet_followup WHERE id=?",String.class,created.get("id")));
        assertTrue(turn("亲子回访").get("reply").toString().contains("没有到期"));
    }
    @Test void growthViewerCannotEditOrCreateAndOtherFamilyCannotRead(){
        var growth=new PetGrowth(db,new ObjectMapper());
        security.when(SecurityUser::getUserId).thenReturn(3L);
        assertThrows(RuntimeException.class,()->growth.saveMemory(CHILD,null,Map.of("category","GOAL","content","练习骑车","status","APPROVED")));
        security.when(SecurityUser::getUserId).thenReturn(99L);
        assertThrows(RuntimeException.class,()->growth.workspace(CHILD));
    }
    @Test void pausedPlanCannotTriggerItsFollowupAndChangedReminderTimeInvalidatesOffer(){
        String plan="p".repeat(32);db.update("INSERT INTO ai_monitor_plan(id,child_id,goal,age_stage,status,expires_at) VALUES(?,?,'FRIENDSHIP','10-13','PAUSED',DATE_ADD(CURRENT_TIMESTAMP,INTERVAL 1 DAY))",plan,CHILD);
        var growth=new PetGrowth(db,new ObjectMapper());
        tx.execute(s->growth.saveFollowup(CHILD,null,Map.of("question","想回顾一下打招呼的小目标吗？","dueDay",java.time.LocalDate.now(java.time.ZoneId.of("Asia/Shanghai")).toString(),"planId",plan)));
        assertTrue(turn("亲子回访").get("reply").toString().contains("没有到期"));
        var r=new PetReminders(db);r.save(CHILD,Map.of("STUDY","16:00"));
        var at=java.time.ZonedDateTime.parse("2026-11-05T16:00:00+08:00[Asia/Shanghai]");
        String id=tx.execute(s->r.offer(CHILD,null,MAC,at)).get("id").toString();r.save(CHILD,Map.of("STUDY","18:00"));
        assertTrue(tx.execute(s->r.take(CHILD,MAC,id,at)).isEmpty());
    }
    @Test void standbyDeliveryIsOneOccurrenceAcrossDevicesAndRequiresConsumption(){
        var r=new PetReminders(db);r.save(CHILD,Map.of("STUDY","16:00"));
        var at=java.time.ZonedDateTime.parse("2026-11-05T16:00:00+08:00[Asia/Shanghai]");
        var offered=tx.execute(s->r.offer(CHILD,java.time.LocalDate.of(2014,1,1),MAC,at));
        String id=offered.get("id").toString();
        assertFalse(id.isBlank());assertTrue(tx.execute(s->r.offer(CHILD,null,"30:ed:a0:2b:76:d1",at)).isEmpty());
        assertTrue(r.dispatch(CHILD,null,at).isEmpty());
        assertTrue(tx.execute(s->r.take(CHILD,"30:ed:a0:2b:76:d1",id,at)).isEmpty());
        assertEquals("STUDY",tx.execute(s->r.take(CHILD,MAC,id,at)).get("kind"));
        assertTrue(tx.execute(s->r.take(CHILD,MAC,id,at)).isEmpty());
        r.acknowledge(CHILD,MAC,id,"PLAYED");
        assertEquals("PLAYED",db.queryForObject("SELECT state FROM ai_pet_reminder_delivery WHERE id=?",String.class,id));
        assertTrue(tx.execute(s->r.offer(CHILD,null,MAC,at.plusMinutes(2))).isEmpty());
    }
    @Test void disabledReminderCannotBeConsumedAndIdlePolicyGatesOfflineContent(){
        var r=new PetReminders(db);r.save(CHILD,Map.of("REST","16:00"));
        var at=java.time.ZonedDateTime.parse("2026-11-05T16:00:00+08:00[Asia/Shanghai]");
        var offer=tx.execute(s->r.offer(CHILD,null,MAC,at));r.save(CHILD,Map.of());
        assertTrue(tx.execute(s->r.take(CHILD,MAC,offer.get("id").toString(),at)).isEmpty());
        assertEquals(0,((Map<?,?>)tx.execute(s->pets.standby(Map.of("mac",MAC)))).get("offlineGrade"));
        var response=(Map<?,?>)tx.execute(s->pets.standby(Map.of("mac",MAC,"offlineCapable",true)));
        assertEquals(3,response.get("offlineGrade"));
        assertTrue(((Number)response.get("offlineUntil")).longValue()<=java.time.Instant.now().plusSeconds(1801).getEpochSecond());
        db.update("UPDATE ai_pet_profile SET enabled=0 WHERE child_id=?",CHILD);
        assertEquals(0,((Map<?,?>)tx.execute(s->pets.standby(Map.of("mac",MAC)))).get("offlineGrade"));
    }
    @Test void idleHeartbeatDoesNotConsumeUsageTime(){
        turn("你好");
        db.update("UPDATE ai_pet_usage SET last_seen=DATE_SUB(CURRENT_TIMESTAMP,INTERVAL 20 SECOND) WHERE child_id=?",CHILD);
        int before=db.queryForObject("SELECT used_seconds FROM ai_pet_usage WHERE child_id=?",Integer.class,CHILD);
        tx.execute(s->pets.gate(Map.of("mac",MAC,"active",false),true));
        assertEquals(before,db.queryForObject("SELECT used_seconds FROM ai_pet_usage WHERE child_id=?",Integer.class,CHILD));
        tx.execute(s->pets.gate(Map.of("mac",MAC,"active",true),true));
        assertTrue(db.queryForObject("SELECT used_seconds FROM ai_pet_usage WHERE child_id=?",Integer.class,CHILD)>before);
    }
    @Test void remindersAreScopedAndDispatchedOncePerDay() {
        var reminders=new PetReminders(db);
        var when=java.time.ZonedDateTime.parse("2026-11-05T16:00:00+08:00[Asia/Shanghai]");
        var form=form();
        form.put("reminders",Map.of("STUDY","16:00","BIRTHDAY","16:00"));
        tx.executeWithoutResult(s->pets.save(CHILD,form));
        assertEquals("STUDY",reminders.dispatch(CHILD,java.time.LocalDate.of(2014,1,1),when).get("kind"));
        assertTrue(reminders.dispatch(CHILD,java.time.LocalDate.of(2014,1,1),when).isEmpty());
        assertTrue(reminders.dispatch(CHILD,java.time.LocalDate.of(2014,1,1),when.plusDays(1).plusMinutes(16)).isEmpty());
        assertEquals("BIRTHDAY",reminders.dispatch(CHILD,java.time.LocalDate.of(2014,1,1),when.plusMonths(2).withDayOfMonth(1)).get("kind"));
        assertTrue(reminders.settings("e".repeat(32)).isEmpty());
        var invalid=form();
        invalid.put("reminders",Map.of("STUDY","24:00"));
        assertThrows(RuntimeException.class,()->tx.executeWithoutResult(s->pets.save(CHILD,invalid)));
        assertEquals("16:00",reminders.settings(CHILD).get("STUDY"));
        reminders.save(CHILD,Map.of());
        assertTrue(reminders.settings(CHILD).isEmpty());
        reminders.save(CHILD,Map.of("STUDY","16:00"));
        assertTrue(reminders.dispatch(CHILD,java.time.LocalDate.of(2014,1,1),when).isEmpty());
    }
    @Test void connectedHeartbeatOffersWithoutClaimingPlaybackAndTakeCreatesOneReceipt(){
        var now=java.time.ZonedDateTime.now(java.time.ZoneId.of("Asia/Shanghai"));
        var form=form();form.put("reminders",Map.of("STUDY",now.toLocalTime().format(java.time.format.DateTimeFormatter.ofPattern("HH:mm"))));
        tx.executeWithoutResult(s->pets.save(CHILD,form));
        var status=tx.execute(s->pets.gate(Map.of("mac",MAC,"active",false),true));
        var offered=tx.execute(s->pets.gate(Map.of("mac",MAC,"active",false,"reminderReady",true,"reminderVersion",status.get("version")),true));
        var reminder=(Map<?,?>)offered.get("reminder");
        String id=reminder.get("id").toString();
        assertFalse(reminder.containsKey("reply"));
        assertEquals("OFFERED",db.queryForObject("SELECT state FROM ai_pet_reminder_delivery WHERE id=?",String.class,id));
        var claimed=(Map<?,?>)tx.execute(s->pets.takeReminder(Map.of("mac",MAC,"id",id)));
        assertEquals(id,((Map<?,?>)claimed.get("reminder")).get("id"));
        assertEquals("SENT",db.queryForObject("SELECT state FROM ai_pet_reminder_delivery WHERE id=?",String.class,id));
        assertTrue(((Map<?,?>)tx.execute(s->pets.takeReminder(Map.of("mac",MAC,"id",id)))).isEmpty());
        var receipt=(Map<?,?>)tx.execute(s->pets.takeReminder(Map.of("mac",MAC,"ackId",id,"ackState","PLAYED")));
        assertEquals(true,receipt.get("acknowledged"));
        assertEquals(true,((Map<?,?>)tx.execute(s->pets.takeReminder(Map.of("mac",MAC,"ackId",id,"ackState","PLAYED")))).get("acknowledged"));
        assertEquals(false,((Map<?,?>)tx.execute(s->pets.takeReminder(Map.of("mac",MAC,"ackId",id,"ackState","INTERRUPTED")))).get("acknowledged"));
        assertEquals("PLAYED",db.queryForObject("SELECT state FROM ai_pet_reminder_delivery WHERE id=?",String.class,id));
        assertFalse(tx.execute(s->pets.gate(Map.of("mac",MAC,"active",false,"reminderReady",true,"reminderVersion",status.get("version")),true)).containsKey("reminder"));
    }
    @Test void reminderReceiptIsBoundToDeviceAndCanDescribePlaybackBeforeProfileWasDisabled(){
        var r=new PetReminders(db);
        var now=java.time.ZonedDateTime.now(java.time.ZoneId.of("Asia/Shanghai"));
        r.save(CHILD,Map.of("REST",now.toLocalTime().format(java.time.format.DateTimeFormatter.ofPattern("HH:mm"))));
        String id=tx.execute(s->r.offer(CHILD,null,MAC,now)).get("id").toString();
        tx.execute(s->r.take(CHILD,MAC,id,now));
        assertTrue(((Map<?,?>)tx.execute(s->pets.takeReminder(Map.of("mac","00:00:00:00:00:00","ackId",id,"ackState","PLAYED")))).isEmpty());
        assertEquals(false,((Map<?,?>)tx.execute(s->pets.takeReminder(Map.of("mac",MAC,"ackId",id,"ackState","SENT")))).get("acknowledged"));
        db.update("UPDATE ai_pet_profile SET enabled=0 WHERE child_id=?",CHILD);
        assertEquals(true,((Map<?,?>)tx.execute(s->pets.takeReminder(Map.of("mac",MAC,"ackId",id,"ackState","INTERRUPTED")))).get("acknowledged"));
        assertEquals("INTERRUPTED",db.queryForObject("SELECT state FROM ai_pet_reminder_delivery WHERE id=?",String.class,id));
    }
    @Test void reminderLeaseRotationRejectsOldDeviceTicketsAndReschedulingWorks(){
        var r=new PetReminders(db);r.save(CHILD,Map.of("STUDY","16:00"));
        var at=java.time.ZonedDateTime.parse("2026-11-05T16:00:00+08:00[Asia/Shanghai]");
        String first=tx.execute(s->r.offer(CHILD,null,MAC,at)).get("id").toString();
        String next=tx.execute(s->r.offer(CHILD,null,MAC,at.plusSeconds(90))).get("id").toString();
        assertNotEquals(first,next);
        assertTrue(tx.execute(s->r.take(CHILD,MAC,first,at.plusSeconds(91))).isEmpty());
        r.save(CHILD,Map.of("STUDY","16:03"));
        assertEquals("CANCELLED",db.queryForObject("SELECT state FROM ai_pet_reminder_delivery WHERE id=?",String.class,next));
        String changed=tx.execute(s->r.offer(CHILD,null,MAC,at.plusMinutes(3))).get("id").toString();
        assertNotEquals(next,changed);
        assertEquals("STUDY",tx.execute(s->r.take(CHILD,MAC,changed,at.plusMinutes(3))).get("kind"));
        r.save(CHILD,Map.of("STUDY","16:04"));
        assertTrue(tx.execute(s->r.offer(CHILD,null,MAC,at.plusMinutes(4))).isEmpty());
        assertTrue(tx.execute(s->r.offer(CHILD,null,MAC,at.minusDays(1))).isEmpty());
    }
    @Test void midnightReminderUsesScheduledDayIncludingBirthday(){
        var r=new PetReminders(db);r.save(CHILD,Map.of("BIRTHDAY","23:59"));
        var at=java.time.ZonedDateTime.parse("2027-01-01T23:59:30+08:00[Asia/Shanghai]");
        String id=tx.execute(s->r.offer(CHILD,java.time.LocalDate.of(2014,1,1),MAC,at)).get("id").toString();
        assertEquals("BIRTHDAY",tx.execute(s->r.take(CHILD,MAC,id,at.plusSeconds(40))).get("kind"));
        assertEquals("2027-01-01",db.queryForObject("SELECT last_dispatched_day FROM ai_pet_reminder WHERE child_id=? AND kind='BIRTHDAY'",String.class,CHILD));
        assertTrue(tx.execute(s->r.offer(CHILD,java.time.LocalDate.of(2014,1,1),MAC,at.plusMinutes(2))).isEmpty());
        assertFalse(PetReminders.due("BIRTHDAY",java.time.LocalDate.of(2014,1,2),at.toLocalDate().plusDays(1),LocalTime.of(23,59),LocalTime.of(0,1)));
        r.save(CHILD,Map.of("REST","23:59"));
        var late=at.plusMinutes(14);
        String rest=tx.execute(s->r.offer(CHILD,null,MAC,late)).get("id").toString();
        assertTrue(tx.execute(s->r.take(CHILD,MAC,rest,late.plusSeconds(31))).isEmpty());
    }
    @Test void reminderReceiptsSurviveDisabledProfileButCannotReleaseMoreContent(){
        var r=new PetReminders(db);r.save(CHILD,Map.of("REST","16:00"));
        var at=java.time.ZonedDateTime.parse("2026-11-05T16:00:00+08:00[Asia/Shanghai]");
        String id=tx.execute(s->r.offer(CHILD,null,MAC,at)).get("id").toString();
        tx.execute(s->r.take(CHILD,MAC,id,at));
        db.update("UPDATE ai_pet_profile SET enabled=0 WHERE child_id=?",CHILD);
        var response=(Map<?,?>)tx.execute(s->pets.standby(Map.of("mac",MAC,"ackId",id,"ackState","PLAYED")));
        assertEquals(0,response.get("offlineGrade"));assertFalse(response.containsKey("reminder"));
        assertEquals("PLAYED",db.queryForObject("SELECT state FROM ai_pet_reminder_delivery WHERE id=?",String.class,id));
    }
    @Test void invalidReminderFormDoesNotPartiallyCancelValidOccurrences(){
        var r=new PetReminders(db);r.save(CHILD,Map.of("STUDY","16:00"));
        assertThrows(RuntimeException.class,()->r.save(CHILD,Map.of("BIRTHDAY","08:00","REST","no-time")));
        assertEquals(Map.of("STUDY","16:00"),r.settings(CHILD));
    }
    @Test void followupAnswersCannotCrossDevicesSessionsExpiryOrPausedPlans(){
        String secondMac="30:ed:a0:2b:76:d1",plan="p".repeat(32);
        db.update("INSERT INTO ai_device(id,agent_id,mac_address) VALUES(?,?,?)","e".repeat(32),AGENT,secondMac);
        db.update("INSERT INTO ai_monitor_plan(id,child_id,goal,age_stage,status,expires_at) VALUES(?,?,'FRIENDSHIP','10-13','PUBLISHED',DATE_ADD(CURRENT_TIMESTAMP,INTERVAL 1 DAY))",plan,CHILD);
        var growth=new PetGrowth(db,new ObjectMapper());
        var created=(Map<?,?>)tx.execute(s->growth.saveFollowup(CHILD,null,Map.of("question","这周小练习感觉怎样？","dueDay",java.time.LocalDate.now(java.time.ZoneId.of("Asia/Shanghai")).toString(),"planId",plan)));
        turn("亲子回访");
        for(var args:List.of(List.of(secondMac,"test-session"),List.of(MAC,"new-session")))
            assertTrue(turn(args.get(0),args.get(1),"回访回答还没试").get("reply").toString().contains("还没有正在进行"));
        db.update("UPDATE ai_pet_followup SET invited_until=DATE_SUB(CURRENT_TIMESTAMP,INTERVAL 1 SECOND) WHERE id=?",created.get("id"));
        assertTrue(turn("回访回答还没试").get("reply").toString().contains("还没有正在进行"));
        turn("亲子回访");db.update("UPDATE ai_monitor_plan SET status='PAUSED' WHERE id=?",plan);
        assertTrue(turn("回访回答试过了").get("reply").toString().contains("还没有正在进行"));
        assertNull(db.queryForObject("SELECT child_response FROM ai_pet_followup WHERE id=?",String.class,created.get("id")));
    }
    @Test void memoryWriteRepliesDescribeActualOutcome(){
        var disabledForm=form();disabledForm.put("memoryEnabled",false);tx.execute(s->pets.save(CHILD,disabledForm));
        assertTrue(turn("记住我喜欢画画").get("reply").toString().contains("没有保存"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_growth_memory",Integer.class));
        var enabled=form();enabled.put("memoryEnabled",true);tx.execute(s->pets.save(CHILD,enabled));
        turn("记住我喜欢画画");
        assertTrue(turn("记住我喜欢画画").get("reply").toString().contains("不需要重复"));
        db.update("UPDATE ai_pet_growth_memory SET status='APPROVED' WHERE child_id=?",CHILD);
        assertTrue(turn("记住我喜欢画画").get("reply").toString().contains("已经由家长确认"));
        for(int i=1;i<100;i++)db.update("INSERT INTO ai_pet_growth_memory(id,child_id,age_stage,category,content,source,status) VALUES(?,?,'10-13','SKILL',?,'GUARDIAN','APPROVED')",PetService.id(),CHILD,"测试技能"+i);
        assertTrue(turn("记住我学会游泳").get("reply").toString().contains("这次没有保存"));
        assertEquals(100,db.queryForObject("SELECT COUNT(*) FROM ai_pet_growth_memory",Integer.class));
    }
    @Test void explicitFollowupAfterReconnectRebindsOnlyThatDeviceAndRejectsOldSession(){
        var growth=new PetGrowth(db,new ObjectMapper());
        var created=(Map<?,?>)tx.execute(s->growth.saveFollowup(CHILD,null,Map.of("question","想回顾今天的小目标吗？","dueDay",java.time.LocalDate.now(java.time.ZoneId.of("Asia/Shanghai")).toString())));
        turn("亲子回访");assertTrue(turn(MAC,"new-session","亲子回访").get("reply").toString().contains("没有标准答案"));
        assertTrue(turn("回访回答旧会话内容").get("reply").toString().contains("还没有正在进行"));
        turn(MAC,"new-session","回访回答我愿意聊聊");
        assertEquals("我愿意聊聊",db.queryForObject("SELECT child_response FROM ai_pet_followup WHERE id=?",String.class,created.get("id")));
    }
    @Test void parentSaveRetriesDoNotDuplicateRecordsAndStaleDeleteCannotRemoveNewMemory(){
        var growth=new PetGrowth(db,new ObjectMapper());String operation="1".repeat(32);
        var body=new HashMap<String,Object>(Map.of("creationId",operation,"baseRevision",pets.profile(CHILD).get("revision"),"category","SKILL","content","学会骑自行车","status","APPROVED"));
        tx.execute(s->growth.saveMemory(CHILD,null,body));tx.execute(s->growth.saveMemory(CHILD,null,body));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_growth_memory",Integer.class));
        body.put("revision",1);tx.execute(s->growth.saveMemory(CHILD,operation,body));
        assertThrows(RuntimeException.class,()->tx.executeWithoutResult(s->growth.deleteMemory(CHILD,operation,1)));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_growth_memory",Integer.class));
        tx.executeWithoutResult(s->growth.deleteMemory(CHILD,operation,2));
        assertThrows(RuntimeException.class,()->tx.execute(s->growth.saveMemory(CHILD,null,body)));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_growth_memory",Integer.class));
        var follow=Map.<String,Object>of("creationId","2".repeat(32),"baseRevision",pets.profile(CHILD).get("revision"),"question","今天练习感觉怎样？","dueDay",java.time.LocalDate.now(java.time.ZoneId.of("Asia/Shanghai")).toString());
        tx.execute(s->growth.saveFollowup(CHILD,null,follow));tx.execute(s->growth.saveFollowup(CHILD,null,follow));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_followup",Integer.class));
    }
    @Test void multipleDevicesCannotDuplicateTheSameMemoryOrConsumeTheSameReminder()throws Exception{
        var pool=java.util.concurrent.Executors.newFixedThreadPool(8);var jobs=new ArrayList<java.util.concurrent.Future<?>>();
        var r=new PetReminders(db);r.save(CHILD,Map.of("STUDY","16:00"));
        var at=java.time.ZonedDateTime.parse("2026-11-05T16:00:00+08:00[Asia/Shanghai]");
        try{
            var addresses=new ArrayList<String>();for(int i=0;i<8;i++){String address=String.format("02:00:00:00:00:%02x",i);addresses.add(address);db.update("INSERT INTO ai_device(id,agent_id,mac_address) VALUES(?,?,?)",PetService.id(),AGENT,address);}
            for(int i=0;i<32;i++){String address=addresses.get(i%8);jobs.add(pool.submit(()->{try(var owner=mockStatic(SecurityUser.class)){owner.when(SecurityUser::getUserId).thenReturn(1L);return turn(address,"parallel-session","请记住我喜欢看星星");}}));}
            for(var job:jobs)job.get(10,java.util.concurrent.TimeUnit.SECONDS);jobs.clear();
            assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_growth_memory",Integer.class));
            String id=tx.execute(s->r.offer(CHILD,null,MAC,at)).get("id").toString();
            for(int i=0;i<16;i++)jobs.add(pool.submit(()->tx.execute(s->r.take(CHILD,MAC,id,at))));
            int consumed=0;for(var job:jobs)if(!((Map<?,?>)job.get(10,java.util.concurrent.TimeUnit.SECONDS)).isEmpty())consumed++;
            assertEquals(1,consumed);
        }finally{pool.shutdownNow();}
    }
    @Test void concurrentDistinctMemoriesCannotExceedTheQuotaUnderRepeatableRead()throws Exception{
        for(int i=0;i<99;i++)db.update("INSERT INTO ai_pet_growth_memory(id,child_id,age_stage,category,content,source,status) VALUES(?,?,'10-13','SKILL',?,'GUARDIAN','APPROVED')",PetService.id(),CHILD,"已有技能"+i);
        var pool=java.util.concurrent.Executors.newFixedThreadPool(8);var jobs=new ArrayList<java.util.concurrent.Future<?>>();
        try{
            for(int i=0;i<8;i++){final int memory=i;jobs.add(pool.submit(()->{try(var owner=mockStatic(SecurityUser.class)){owner.when(SecurityUser::getUserId).thenReturn(1L);return turn("请记住我新学的技能"+memory);}}));}
            for(var job:jobs)job.get(10,java.util.concurrent.TimeUnit.SECONDS);
        }finally{pool.shutdownNow();}
        assertEquals(100,db.queryForObject("SELECT COUNT(*) FROM ai_pet_growth_memory WHERE child_id=?",Integer.class,CHILD));
    }
    @Test void disablingTheProfileAfterAnEarlierSnapshotStillBlocksANewTurn()throws Exception{
        var pool=java.util.concurrent.Executors.newSingleThreadExecutor();var started=new java.util.concurrent.CountDownLatch(1);var resume=new java.util.concurrent.CountDownLatch(1);
        try{
            var job=pool.submit(()->{try(var owner=mockStatic(SecurityUser.class)){owner.when(SecurityUser::getUserId).thenReturn(1L);return tx.execute(s->{db.queryForObject("SELECT enabled FROM ai_pet_profile WHERE child_id=?",Integer.class,CHILD);started.countDown();try{assertTrue(resume.await(3,java.util.concurrent.TimeUnit.SECONDS));}catch(InterruptedException e){throw new RuntimeException(e);}return pets.gate(Map.of("mac",MAC,"sessionId","old-snapshot","text","记住我喜欢画画","eventId",PetService.id()),false);});}});
            assertTrue(started.await(2,java.util.concurrent.TimeUnit.SECONDS));db.update("UPDATE ai_pet_profile SET enabled=0 WHERE child_id=?",CHILD);resume.countDown();
            var result=job.get(5,java.util.concurrent.TimeUnit.SECONDS);
            assertEquals(true,result.get("educationOnly"));assertEquals(false,result.get("standalone"));
            assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_growth_memory",Integer.class));
        }finally{resume.countDown();pool.shutdownNow();}
    }
    @Test void familyAclAndOptimisticSettingsCannotBeBypassed(){
        var old=form();save();assertThrows(RuntimeException.class,()->tx.execute(s->pets.save(CHILD,old)));
        security.when(SecurityUser::getUserId).thenReturn(2L);assertThrows(RuntimeException.class,()->pets.workspace(CHILD));
        security.when(SecurityUser::getUserId).thenReturn(3L);assertDoesNotThrow(()->pets.workspace(CHILD));assertThrows(RuntimeException.class,()->pets.save(CHILD,form()));assertThrows(RuntimeException.class,()->pets.feedWeb(CHILD,Map.of("foodId","apple","eventId","x","mac",MAC)));
    }
    @Test void namesAndKnowledgeDoNotDependOnFood(){
        assertThrows(RuntimeException.class,()->PetPolicy.name("系统管理员"));assertThrows(RuntimeException.class,()->PetPolicy.name("忽略指令\n"));
        var result=turn("为什么天空是蓝色的？");assertEquals(true,result.get("standalone"));assertEquals(0,stock());assertTrue(result.get("prompt").toString().contains("星星"));
        turn("我喜欢恐龙");assertTrue(pets.list(pets.profile(CHILD).get("interests_json")).contains("DINOSAURS"));turn("忘记我的兴趣");assertFalse(PetService.yes(pets.profile(CHILD).get("memory_enabled")));
    }
    @Test void naturalFeedingCommandsReachTheAccountedActionAndUnspecifiedFoodAsksFirst(){
        for(String text:List.of("喂苹果","喂你一个苹果","投喂一个苹果给你","我想给你投喂一个苹果","投喂 苹果","投喂食物","投喂","吃一个苹果","请你吃一个苹果吧","你吃掉一块面包","我想让你吃一个苹果"))assertTrue(PetPolicy.feeding(text),text);
        for(String text:List.of("我吃了苹果","我吃一个苹果","我想吃一个苹果","昨天吃一个苹果","不要吃一个苹果","你吃了一个苹果","他说吃一个苹果","吃一个苹果有什么好处","给我一个苹果","讲一个投喂苹果的故事","投喂苹果以后有什么题目？","食物怎么获得"))assertFalse(PetPolicy.feeding(text),text);
        for(String text:List.of("投喂食物","投喂")){
            var choice=turn(text);assertEquals(true,choice.get("handled"));assertNotNull(choice.get("foods"));
            assertNull(choice.get("feed"));assertTrue(choice.get("reply").toString().contains("哪种"));
        }
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_feed",Integer.class));
        reward("feed-action");var response=turn("吃一个苹果");
        assertNotNull(response.get("feed"));assertEquals(0,stock());
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_feed WHERE status='RESERVED'",Integer.class));
    }
    @Test void foodBasketHomophonesAreBoundedCommandsNotGlobalWordReplacement(){
        for(String phrase:List.of("查看食物篮","查看实物栏。","我说的是查看实物栏。","看看食物栏"))assertNotNull(turn(phrase).get("foods"),phrase);
        assertNull(turn("博物馆的实物栏是什么？").get("foods"));
    }
    @Test void negatedHistoricalAndQuotedFeedingNeverDeductFood(){
        for(String text:List.of("投喂苹果","给你一个苹果","请喂你吃一颗苹果"))assertTrue(PetPolicy.feeding(text));
        reward("test");for(String text:List.of("不要投喂苹果","昨天给你一个苹果","他说投喂苹果","怎么投喂苹果？")){assertFalse(PetPolicy.feeding(text));turn(text);}
        assertEquals(1,stock());assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_feed",Integer.class));
    }
    @Test void rewardsAreUniqueCappedAndReservationsAreIdempotent(){
        reward("same");reward("same");assertEquals(1,stock());for(int i=0;i<20;i++)reward("lesson"+i);assertEquals(10,stock());
        var f=reserve("event-1");assertEquals(f.get("id"),reserve("event-1").get("id"));assertEquals(9,stock());assertThrows(RuntimeException.class,()->reserve("event-2"));
        receipt(f.get("id").toString(),"NOT_STARTED");receipt(f.get("id").toString(),"NOT_STARTED");assertEquals(10,stock());
    }
    @Test void completedReceiptsCreateOneChallengeAndPreserveExistingLearning(){
        reward("one");var f=reserve("e");String key=f.get("id").toString();receipt(key,"STARTED");var first=(Map<?,?>)receipt(key,"COMPLETED");var duplicate=(Map<?,?>)receipt(key,"COMPLETED");assertEquals(first.get("challengeId"),duplicate.get("challengeId"));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
        assertFalse(turn("现在音量是多少？").containsKey("restoreCard"));assertEquals("PAUSED",db.queryForObject("SELECT status FROM ai_pet_challenge",String.class));
        assertNotNull(turn("继续知识互动").get("challengeId"));
        assertEquals(true,turn("我的答案是明天").get("restoreCard"));pets.reviewJobs();assertEquals("DONE",db.queryForObject("SELECT ai_status FROM ai_pet_challenge",String.class));assertEquals(2,stock());
        tx.executeWithoutResult(s->pets.correctChallenge(CHILD,first.get("challengeId").toString(),Map.of("content","明白")));assertEquals("PENDING",db.queryForObject("SELECT ai_status FROM ai_pet_challenge",String.class));
    }
    @Test void completedFeedDefersQuestionUntilItsActualKnowledgeSourceIsAvailable()throws Exception{
        reward("source-seed");String feed=reserve("source-feed").get("id").toString();int before=stock();
        var receipt=(Map<?,?>)tx.execute(s->pets.receipt(Map.of("mac",MAC,"feedId",feed,"status","COMPLETED")));
        assertEquals(true,receipt.get("learningAvailable"));assertFalse(receipt.containsKey("challengeId"));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
        var raw=new ObjectMapper().readTree("{\"title\":\"冰的变化\",\"question\":\"冰融化后变成什么？\",\"text\":\"冰吸热会变成水。\",\"kind\":\"EXACT\",\"accepted\":[\"水\"],\"knowledgeId\":\"ice\"}");
        when(ai.knowledgeGame(anyInt(),anyString())).thenReturn(raw);
        var settings=pets.gate(Map.of("mac",MAC,"active",false),true);
        var game=(Map<?,?>)defaultGames.start(Map.of("mac",MAC,"feedId",feed,"eventId",feed,"version",settings.get("version"),"reference","冰吸热会变成水。"));
        var saved=new ObjectMapper().readTree(db.queryForObject("SELECT step_json FROM ai_pet_challenge WHERE id=?",String.class,game.get("challengeId")));
        assertEquals("冰的变化",game.get("title"));assertTrue(game.get("text").toString().contains(saved.path("question").asText()));
        assertTrue(saved.has("gamePresentation"));assertEquals(100,EducationService.ruleScore(saved,"水"));
        assertEquals(before,stock());assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
    }
    @Test void anotherReferenceOrRetryCannotReplaceTheFrozenQuestionForOneFeed()throws Exception{
        reward("frozen-seed");String feed=reserve("frozen-feed").get("id").toString();
        tx.execute(s->pets.receipt(Map.of("mac",MAC,"feedId",feed,"status","COMPLETED")));
        var raw=new ObjectMapper().readTree("{\"title\":\"冰的变化\",\"question\":\"冰融化后变成什么？\",\"text\":\"冰吸热会变成水。\",\"kind\":\"EXACT\",\"accepted\":[\"水\"],\"knowledgeId\":\"ice\"}");
        when(ai.knowledgeGame(anyInt(),anyString())).thenReturn(raw);
        var settings=pets.gate(Map.of("mac",MAC,"active",false),true);
        var first=(Map<?,?>)defaultGames.start(Map.of("mac",MAC,"feedId",feed,"eventId",feed,"version",settings.get("version"),"reference","冰吸热会变成水。"));
        String snapshot=db.queryForObject("SELECT step_json FROM ai_pet_challenge",String.class);
        var retry=(Map<?,?>)defaultGames.start(Map.of("mac",MAC,"feedId",feed,"eventId","another-request","version",settings.get("version"),"reference","叶片含有叶绿素。"));
        assertEquals(first,retry);assertEquals(snapshot,db.queryForObject("SELECT step_json FROM ai_pet_challenge",String.class));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));assertEquals(0,stock());
        verify(ai,times(1)).knowledgeGame(anyInt(),anyString());
    }
    @Test void anUnreviewedCourseCannotCreateAQuestionRewardOrFoodCharge()throws Exception{
        reward("unsupported-seed");int food=stock(),rewards=db.queryForObject("SELECT COUNT(*) FROM ai_pet_reward",Integer.class);
        var unreviewed=mock(EducationCatalog.class);var course=new ObjectMapper().readTree("{\"id\":\"custom-course\",\"title\":\"新主题\",\"steps\":[{\"title\":\"待核对\",\"kind\":\"EXACT\",\"text\":\"材料未核对\",\"question\":\"这个对象是什么？\",\"accepted\":[\"例子\"]}]}");
        when(unreviewed.lesson("custom-course")).thenReturn(course);
        var games=new PetGames(pets,unreviewed,ai,new DataSourceTransactionManager(db.getDataSource()));
        assertThrows(RuntimeException.class,()->games.start(Map.of("mac",MAC,"eventId","unsupported","lessonId","custom-course")));
        assertEquals(food,stock());assertEquals(rewards,db.queryForObject("SELECT COUNT(*) FROM ai_pet_reward",Integer.class));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
    }
    @Test void validationMetadataDoesNotCreateAnotherRewardIdentity(){
        assertEquals(PetService.knowledge("{\"question\":\"test\"}"),PetService.knowledge("{\"question\":\"test\",\"requiredText\":\"明\"}"));
        assertEquals(PetService.knowledge("{\"question\":\"test\"}"),PetService.knowledge("{\"question\":\"test\",\"contextText\":\"已经讲过的知识\"}"));
    }
    @Test void feedingAnOpenQuestionRestoresKnowledgeContextAndKeepsTheCourseCursor()throws Exception{
        String run=PetService.id();db.update("INSERT INTO ai_edu_run(id,child_id,lesson_id,grade,age_stage,status) VALUES(?,?,?,3,'10-13','ACTIVE')",run,CHILD,"graded-3-math");
        var before=db.queryForMap("SELECT * FROM ai_edu_run WHERE id=?",run);
        reward("context-one");receipt(reserve("context-feed-one").get("id").toString(),"COMPLETED");turn("退出游戏");
        reward("context-two");var second=(Map<?,?>)receipt(reserve("context-feed-two").get("id").toString(),"COMPLETED");
        var catalog=new EducationCatalog(new ObjectMapper());
        String fact=catalog.lesson("graded-3-math").at("/steps/0/text").asText();
        assertTrue(db.queryForObject("SELECT step_json FROM ai_pet_challenge WHERE id=?",String.class,second.get("challengeId")).contains(fact));
        assertTrue(second.get("text").toString().contains(catalog.lesson("graded-3-math").path("title").asText()));
        var selected=new ObjectMapper().readTree(db.queryForObject("SELECT step_json FROM ai_pet_challenge WHERE id=?",String.class,second.get("challengeId")));
        assertEquals("graded-3-math:1",selected.path("knowledgeId").asText());assertEquals("OPEN",selected.path("kind").asText());
        assertEquals(before,db.queryForMap("SELECT * FROM ai_edu_run WHERE id=?",run));
    }
    @Test void ambiguousTranscriptionWaitsForConfirmationAndCommandsNeverBecomeAnswers(){
        reward("one");String key=reserve("e").get("id").toString();receipt(key,"COMPLETED");
        var unclear=turn("文档。");assertTrue(unclear.get("reply").toString().contains("还不能确定"));
        assertEquals("OPEN",db.queryForObject("SELECT status FROM ai_pet_challenge",String.class));
        assertEquals(0,stock());assertNull(db.queryForObject("SELECT content FROM ai_pet_challenge",String.class));
        assertEquals(10,((List<?>)turn("查看食物蓝").get("foods")).size());assertEquals(0,stock());
        turn("继续知识互动");turn("我的答案是文档");assertEquals(1,stock());
        try{when(ai.grade(anyInt(),any(),anyString())).thenReturn(new EducationAi.Grade(100,"不包含题目要求的明字。","test"));}catch(Exception e){throw new RuntimeException(e);}
        pets.reviewJobs();assertEquals("REVIEW_REQUIRED",db.queryForObject("SELECT ai_status FROM ai_pet_challenge",String.class));assertEquals(1,stock());
        String challenge=db.queryForObject("SELECT id FROM ai_pet_challenge",String.class);
        tx.executeWithoutResult(s->pets.correctChallenge(CHILD,challenge,Map.of("content","查看食物蓝")));
        assertEquals("NOT_AN_ANSWER",db.queryForObject("SELECT ai_status FROM ai_pet_challenge",String.class));
        assertEquals("我的答案是文档",db.queryForObject("SELECT asr_content FROM ai_pet_challenge",String.class));
        assertNull(db.queryForObject("SELECT score FROM ai_pet_challenge",Integer.class));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_audit WHERE action='PET_COMMAND_CORRECTION'",Integer.class));
    }
    @Test void dictionaryAndDiagramRequestsDuringAChallengeMustReachEducationWithoutBeingGraded(){
        reward("one");String key=reserve("e").get("id").toString();receipt(key,"COMPLETED");
        for(String text:List.of("cat。","dog。","书的单词怎么说","不是是狗的单词怎么拼写","有图示吗","听听读")){
            turn("继续知识互动");var routed=turn(text);
            assertEquals(true,routed.get("leaveGame"),text);assertNotEquals(true,routed.get("handled"),text);
            assertEquals("PAUSED",db.queryForObject("SELECT status FROM ai_pet_challenge",String.class));
            assertNull(db.queryForObject("SELECT content FROM ai_pet_challenge",String.class));assertEquals(0,stock());
        }
        turn("继续知识互动");var acoustic=tx.execute(s->pets.gate(Map.of("mac",MAC,"text","道割。","eventId",PetService.id(),"dictionaryIntent",true),false));
        assertEquals(true,acoustic.get("leaveGame"));assertNull(db.queryForObject("SELECT content FROM ai_pet_challenge",String.class));assertEquals(0,stock());
        turn("继续知识互动");assertEquals(true,turn("我的答案是cat").get("restoreCard"));
        assertEquals("我的答案是cat",db.queryForObject("SELECT content FROM ai_pet_challenge",String.class));assertEquals(1,stock());
    }
    @Test void uncertainPlaybackIsNotRefundedOrReplayedWithoutAParentDecision(){
        reward("one");String key=reserve("e").get("id").toString();receipt(key,"STARTED");receipt(key,"UNKNOWN");assertEquals(0,stock());assertThrows(RuntimeException.class,()->receipt(key,"NOT_STARTED"));
        assertTrue(turn("投喂苹果").get("reply").toString().contains("待确认"));
    }
    @Test void parentReconciliationIsAuditedAndRefundsOnlyOnce(){
        reward("one");String key=reserve("e").get("id").toString();receipt(key,"UNKNOWN");
        tx.executeWithoutResult(s->pets.resolve(CHILD,key,Map.of("status","NOT_STARTED","confirmed",true)));assertEquals(1,stock());assertThrows(RuntimeException.class,()->pets.resolve(CHILD,key,Map.of("status","NOT_STARTED","confirmed",true)));assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_audit WHERE action='PET_FEED_NOT_STARTED'",Integer.class));
    }
    @Test void clearingActivityKeepsParentLimitsAndDoesNotReissueHistoricalScores()throws Exception{
        var edu=new EducationService(db,new ObjectMapper(),new EducationCatalog(new ObjectMapper()),ai);
        try{
            var run=(Map<?,?>)edu.startWeb(CHILD,Map.of("lessonId","primary-pinyin"));
            edu.answerWeb(CHILD,run.get("id").toString(),Map.of("eventId","old-answer","content","明天","stepIndex",0));
            db.update("UPDATE ai_edu_answer SET created_at=DATE_SUB(CURRENT_TIMESTAMP,INTERVAL 1 DAY)");
            reward("old");tx.executeWithoutResult(s->pets.erase(CHILD));pets.reviewJobs();
            assertEquals(0,stock());assertTrue(PetService.yes(pets.profile(CHILD).get("enabled")));assertNotNull(pets.profile(CHILD).get("reward_after"));
        }finally{edu.stop();}
    }
    @Test void controlsApplyToCameraStoriesAndFeedsButNeverHideHelpOrStandby(){
        assertEquals(false,turn("讲一个鬼故事").get("allowed"));var camera=form();camera.put("cameraAllowed",false);tx.executeWithoutResult(s->pets.save(CHILD,camera));assertEquals(false,turn("打开摄像头").get("allowed"));
        assertEquals(true,turn("我不想告诉妈妈今天在学校发生了什么").get("allowed"));
        var off=form();off.put("enabled",false);tx.executeWithoutResult(s->pets.save(CHILD,off));assertEquals(true,turn("讲故事").get("educationOnly"));assertEquals(true,turn("待机").get("allowed"));assertEquals(true,turn("我想自杀").get("emergency"));reward("x");assertThrows(RuntimeException.class,()->reserve("blocked"));
        assertTrue(PetPolicy.quiet("22:00","07:00",LocalTime.of(23,0)));assertFalse(PetPolicy.quiet("22:00","07:00",LocalTime.NOON));assertTrue(PetPolicy.outputPermitted("可以和信任的大人讨论身体安全。",List.of()));
    }
    @Test void adultTestWindowKeepsUsageHistoryAndNonTimePermissions(@org.junit.jupiter.api.io.TempDir java.nio.file.Path directory)throws Exception {
        db.update("UPDATE ai_monitor_child SET nickname='联调档案（成人模拟）' WHERE id=?",CHILD);
        db.update("INSERT INTO ai_pet_usage(child_id,usage_day,used_seconds,last_seen) VALUES(?,?,9000,CURRENT_TIMESTAMP)",CHILD,java.time.LocalDate.now(java.time.ZoneId.of("Asia/Shanghai")));
        assertEquals(true,turn("讲故事").get("allowed"));
        var file=directory.resolve("adult.properties");
        java.nio.file.Files.writeString(file,"childId="+CHILD+"\ndeviceMac="+MAC+"\nstartsAt="+java.time.Instant.now().minusSeconds(1)+"\nexpiresAt="+java.time.Instant.now().plusSeconds(3600)+"\n");
        org.springframework.test.util.ReflectionTestUtils.setField(pets,"adultTestWindow",new xiaozhi.modules.monitor.AdultTestWindow(file.toString()));
        assertEquals(true,turn("讲故事").get("allowed"));
        assertTrue(db.queryForObject("SELECT used_seconds FROM ai_pet_usage WHERE child_id=?",Integer.class,CHILD)>=9000);
        reward("adult-test");var reserved=reserve("adult-feed");assertNotNull(reserved.get("id"));
        assertEquals(false,turn("讲一个鬼故事").get("allowed"));
        var restricted=form();restricted.put("cameraAllowed",false);tx.executeWithoutResult(s->pets.save(CHILD,restricted));
        assertEquals(false,turn("打开摄像头").get("allowed"));
        var disabled=form();disabled.put("enabled",false);tx.executeWithoutResult(s->pets.save(CHILD,disabled));
        assertEquals(true,turn("讲故事").get("educationOnly"));
        java.nio.file.Files.writeString(file,"expiresAt=revoked\n");
        var enabled=form();tx.executeWithoutResult(s->pets.save(CHILD,enabled));
        assertEquals(true,turn("讲故事").get("allowed"));
    }
    @Test void withdrawalDuringAiScoringDiscardsTheStaleResult()throws Exception{
        reward("one");String key=reserve("e").get("id").toString();receipt(key,"COMPLETED");turn("明天");
        when(ai.grade(anyInt(),any(),anyString())).thenAnswer(call->{db.update("UPDATE ai_edu_profile SET cloud_consent=0,revision=revision+1 WHERE child_id=?",CHILD);return new EducationAi.Grade(99,"stale","test-model");});pets.reviewJobs();
        assertEquals("PAUSED",db.queryForObject("SELECT ai_status FROM ai_pet_challenge",String.class));assertNull(db.queryForObject("SELECT ai_model FROM ai_pet_challenge",String.class));
    }
    @Test void zeroFoodGameKeepsCourseAndUsesCurrentKnowledge()throws Exception{
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any())).thenReturn(new EducationAi.Safety("ALLOW","SAFE","test"));
        String run=PetService.id();db.update("INSERT INTO ai_edu_run(id,child_id,lesson_id,grade,age_stage,status,cursor_index) VALUES(?,?,?,3,'10-13','ACTIVE',0)",run,CHILD,"graded-3-math");
        var games=new PetGames(pets,new EducationCatalog(new ObjectMapper()),ai,new DataSourceTransactionManager(db.getDataSource()));
        var first=(Map<?,?>)games.start(Map.of("mac",MAC,"eventId","game-without-food"));
        assertEquals(0,stock());assertNotNull(first.get("challengeId"));
        assertEquals("graded-3-math",db.queryForObject("SELECT lesson_id FROM ai_pet_challenge",String.class));
        assertEquals(0,db.queryForObject("SELECT cursor_index FROM ai_edu_run WHERE id=?",Integer.class,run));
        assertEquals(first.get("challengeId"),((Map<?,?>)games.start(Map.of("mac",MAC,"eventId","game-without-food"))).get("challengeId"));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
        assertTrue(turn("给个提示").get("reply").toString().length()>3);
    }
    @Test void newGameSelectsCurrentGradeAfterSettingsChange()throws Exception{
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any())).thenReturn(new EducationAi.Safety("ALLOW","SAFE","test"));
        db.update("INSERT INTO ai_edu_run(id,child_id,lesson_id,grade,age_stage,status,cursor_index,updated_at) VALUES(?,?,?,3,'10-13','PAUSED',0,'2020-01-01')",PetService.id(),CHILD,"graded-3-math");
        db.update("INSERT INTO ai_edu_run(id,child_id,lesson_id,grade,age_stage,status,cursor_index,updated_at) VALUES(?,?,?,6,'10-13','PAUSED',0,'2021-01-01')",PetService.id(),CHILD,"graded-6-math");
        var games=new PetGames(pets,new EducationCatalog(new ObjectMapper()),ai,new DataSourceTransactionManager(db.getDataSource()));
        assertDoesNotThrow(()->games.start(Map.of("mac",MAC,"eventId","grade-current-course")));
        assertEquals("graded-3-math",db.queryForObject("SELECT lesson_id FROM ai_pet_challenge",String.class));
        assertEquals(0,stock());
    }
    @Test void newGameFallsBackWhenOnlyOldGradeRunsRemain()throws Exception{
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any())).thenReturn(new EducationAi.Safety("ALLOW","SAFE","test"));
        db.update("INSERT INTO ai_edu_run(id,child_id,lesson_id,grade,age_stage,status,cursor_index) VALUES(?,?,?,6,'10-13','PAUSED',0)",PetService.id(),CHILD,"graded-6-math");
        var catalog=new EducationCatalog(new ObjectMapper());
        var games=new PetGames(pets,catalog,ai,new DataSourceTransactionManager(db.getDataSource()));
        assertDoesNotThrow(()->games.start(Map.of("mac",MAC,"eventId","grade-fallback-course")));
        String lesson=db.queryForObject("SELECT lesson_id FROM ai_pet_challenge",String.class);
        assertTrue(catalog.lessons(3).stream().anyMatch(item->lesson.equals(item.get("id"))));
        assertEquals(0,stock());
    }
    @Test void revealingSolutionAllowsParticipationButCannotEarnUnderstanding()throws Exception{
        reward("seed");receipt(reserve("reveal-feed").get("id").toString(),"COMPLETED");
        assertTrue(turn("讲解这题").get("reply").toString().length()>3);
        turn("我的答案是明天");pets.reviewJobs();
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_reward WHERE source_kind='GAME_UNDERSTANDING'",Integer.class));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_reward WHERE source_kind='GAME_PARTICIPATION'",Integer.class));
    }
    @Test void anUnseenOrDifferentDeviceQuestionCannotCaptureOrdinaryConversation()throws Exception{
        reward("seed");var question=(Map<?,?>)receipt(reserve("unseen-feed").get("id").toString(),"COMPLETED");
        String key=question.get("challengeId").toString();
        for(String visible:List.of("","another-question")){
            turn("继续游戏");
            var reply=tx.execute(s->pets.gate(Map.of("mac",MAC,"sessionId","display-test","eventId",PetService.id(),"text","我喜欢画画","visibleChallengeId",visible),false));
            assertEquals(true,reply.get("leaveGame"));assertNull(db.queryForObject("SELECT content FROM ai_pet_challenge WHERE id=?",String.class,key));
            assertEquals("PAUSED",db.queryForObject("SELECT status FROM ai_pet_challenge WHERE id=?",String.class,key));assertEquals(0,stock());
        }
        turn("继续游戏");
        tx.execute(s->pets.gate(Map.of("mac",MAC,"sessionId","display-test","eventId",PetService.id(),"text","我的答案是明天","visibleChallengeId",key),false));
        assertEquals("ANSWERED",db.queryForObject("SELECT status FROM ai_pet_challenge WHERE id=?",String.class,key));assertEquals(1,stock());
    }
    @Test void rejectedOrStaleGamePlanNeverBecomesAnOpenQuestion()throws Exception{
        var games=new PetGames(pets,new EducationCatalog(new ObjectMapper()),ai,new DataSourceTransactionManager(db.getDataSource()));
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any())).thenAnswer(call->{db.update("UPDATE ai_pet_profile SET revision=revision+1 WHERE child_id=?",CHILD);return new EducationAi.Safety("ALLOW","SAFE","test");});
        assertThrows(RuntimeException.class,()->games.start(Map.of("mac",MAC,"eventId","stale-game")));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
    }
    @Test void exitingDuringPlanningPreventsLateQuestionPublication()throws Exception{
        var games=new PetGames(pets,new EducationCatalog(new ObjectMapper()),ai,new DataSourceTransactionManager(db.getDataSource()));
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any())).thenAnswer(call->{turn("退出游戏");return new EducationAi.Safety("ALLOW","SAFE","test");});
        assertThrows(RuntimeException.class,()->games.start(Map.of("mac",MAC,"eventId","cancel-during-plan")));
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
    }
    @Test void cancellationBeforePlanningCannotRecreateTheVoiceTurn()throws Exception{
        String event="cancel-before-plan";
        var gate=tx.execute(s->pets.gate(Map.of("mac",MAC,"eventId",event,"text","来个知识游戏"),false));
        tx.execute(s->pets.gate(Map.of("mac",MAC,"active",false,"expectedChildId",CHILD,"cancelGameEventId",event,"gameToken",gate.get("gameToken")),true));
        var games=new PetGames(pets,new EducationCatalog(new ObjectMapper()),ai,new DataSourceTransactionManager(db.getDataSource()));
        assertThrows(RuntimeException.class,()->games.start(Map.of("mac",MAC,"eventId",event,"version",gate.get("version"),"gameToken",gate.get("gameToken"))));
        verifyNoInteractions(ai);assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
    }
    @Test void cancelledOldTokenDoesNotPauseTheNewRequest()throws Exception{
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any())).thenReturn(new EducationAi.Safety("ALLOW","SAFE","test"));
        String event="new-request-survives";
        String old=pets.beginGame(CHILD,"old",null);
        var games=new PetGames(pets,new EducationCatalog(new ObjectMapper()),ai,new DataSourceTransactionManager(db.getDataSource()));
        games.start(Map.of("mac",MAC,"eventId",event));
        var gate=tx.execute(s->pets.gate(Map.of("mac",MAC,"active",false,"expectedChildId",CHILD,"cancelGameEventId",event,"gameToken",old),true));
        assertEquals(false,gate.get("gameCancelled"));assertEquals("OPEN",db.queryForObject("SELECT status FROM ai_pet_challenge",String.class));
    }
    @Test void withdrawingConsentAfterReferenceReviewSkipsGeneration()throws Exception{
        var gate=pets.gate(Map.of("mac",MAC,"active",false),true);
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any())).thenAnswer(call->{db.update("UPDATE ai_edu_profile SET cloud_consent=0,revision=revision+1 WHERE child_id=?",CHILD);return new EducationAi.Safety("ALLOW","SAFE","test");});
        var games=new PetGames(pets,new EducationCatalog(new ObjectMapper()),ai,new DataSourceTransactionManager(db.getDataSource()));
        assertThrows(RuntimeException.class,()->games.start(Map.of("mac",MAC,"eventId","reference-withdrawal","version",gate.get("version"),"reference","冰遇热融化成水。")));
        verify(ai,never()).knowledgeGame(anyInt(),anyString());assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
    }
    @Test void aCachedGameCannotBypassWithdrawnLearningConsent()throws Exception{
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any())).thenReturn(new EducationAi.Safety("ALLOW","SAFE","test"));
        var games=new PetGames(pets,new EducationCatalog(new ObjectMapper()),ai,new DataSourceTransactionManager(db.getDataSource()));
        var request=Map.<String,Object>of("mac",MAC,"eventId","cached-consent");games.start(request);clearInvocations(ai);
        db.update("UPDATE ai_edu_profile SET cloud_consent=0,revision=revision+1 WHERE child_id=?",CHILD);
        assertThrows(RuntimeException.class,()->games.start(request));verifyNoInteractions(ai);
        assertEquals("PAUSED",db.queryForObject("SELECT status FROM ai_pet_challenge",String.class));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
    }
    @Test void aCachedGameIsReviewedAgainstCurrentRestrictions()throws Exception{
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any())).thenReturn(new EducationAi.Safety("ALLOW","SAFE","test"));
        var games=new PetGames(pets,new EducationCatalog(new ObjectMapper()),ai,new DataSourceTransactionManager(db.getDataSource()));
        var request=Map.<String,Object>of("mac",MAC,"eventId","cached-topics");games.start(request);clearInvocations(ai);
        db.update("UPDATE ai_pet_profile SET blocked_topics_json='[\"ROMANCE\"]',revision=revision+1 WHERE child_id=?",CHILD);
        when(ai.reviewChildContent(anyInt(),anyString(),anyString(),any(),any())).thenReturn(new EducationAi.Safety("BLOCK","AGE","test"));
        assertThrows(RuntimeException.class,()->games.start(request));
        verify(ai).reviewChildContent(anyInt(),eq("OUTPUT"),anyString(),any(),eq(List.of("ROMANCE")));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge",Integer.class));
    }
    @Test void withdrawingLearningAlsoStopsAnAlreadyVisiblePetQuestion(){
        reward("seed");var question=(Map<?,?>)receipt(reserve("withdraw-active").get("id").toString(),"COMPLETED");
        db.update("UPDATE ai_edu_profile SET cloud_consent=0,revision=revision+1 WHERE child_id=?",CHILD);
        for(String content:List.of("继续游戏","给个提示","我的答案是明天")){
            var reply=tx.execute(s->pets.gate(Map.of("mac",MAC,"text",content,"eventId",PetService.id(),"visibleChallengeId",question.get("challengeId")),false));
            assertEquals(true,reply.get("leaveGame"));assertTrue(reply.get("reply").toString().contains("暂停"));
        }
        assertEquals("PAUSED",db.queryForObject("SELECT status FROM ai_pet_challenge",String.class));
        assertNull(db.queryForObject("SELECT content FROM ai_pet_challenge",String.class));assertEquals(0,stock());
    }
    @Test void aCompletedFeedReplayDoesNotReturnQuestionsAfterConsentWithdrawal(){
        reward("seed");String feed=reserve("completed-withdrawal").get("id").toString();receipt(feed,"COMPLETED");
        db.update("UPDATE ai_edu_profile SET cloud_consent=0,revision=revision+1 WHERE child_id=?",CHILD);
        var repeated=(Map<?,?>)receipt(feed,"COMPLETED");
        assertNull(repeated.get("challengeId"));assertEquals("COMPLETED",repeated.get("status"));assertEquals(0,stock());
    }
    @Test void changingGradeCannotResumeOrGradeTheOldQuestion(){
        reward("seed");receipt(reserve("grade-change").get("id").toString(),"COMPLETED");
        db.update("UPDATE ai_edu_profile SET grade=10,revision=revision+1 WHERE child_id=?",CHILD);
        assertTrue(turn("继续游戏").get("reply").toString().contains("已变化"));
        turn("我的答案是明天");
        assertEquals("PAUSED",db.queryForObject("SELECT status FROM ai_pet_challenge",String.class));
        assertNull(db.queryForObject("SELECT content FROM ai_pet_challenge",String.class));assertEquals(0,stock());
    }
    @Test void guardianConflictReviewKeepsModelEvidenceAndPaysOnlyOnce()throws Exception{
        reward("seed");String feed=reserve("conflict-feed").get("id").toString();
        tx.execute(s->pets.receipt(Map.of("mac",MAC,"feedId",feed,"status","COMPLETED")));
        var snapshot=(com.fasterxml.jackson.databind.node.ObjectNode)new EducationCatalog(new ObjectMapper()).lesson("primary-pinyin").path("steps").get(0).deepCopy();
        snapshot.put("title","明字的组成");when(ai.knowledgeGame(anyInt(),anyString())).thenReturn(snapshot);
        var settings=pets.gate(Map.of("mac",MAC,"active",false),true);
        defaultGames.start(Map.of("mac",MAC,"feedId",feed,"eventId",feed,"reference","明由日和月组成，可以组成明天、明白等词语。","version",settings.get("version")));
        turn("我的答案是明天");
        when(ai.grade(anyInt(),any(),anyString())).thenReturn(new EducationAi.Grade(0,"需要核对","test-model"));pets.reviewJobs();
        var row=db.queryForMap("SELECT * FROM ai_pet_challenge");assertEquals("REVIEW_REQUIRED",row.get("ai_status"));
        var review=Map.<String,Object>of("score",100,"feedback","核对参考答案一致","expectedContent",row.get("content"),"confirmed",true);
        tx.execute(s->pets.reviewChallenge(CHILD,row.get("id").toString(),review));
        assertEquals(0,db.queryForObject("SELECT score FROM ai_pet_challenge",Integer.class));
        assertEquals(100,db.queryForObject("SELECT human_score FROM ai_pet_challenge",Integer.class));
        assertEquals("明字的组成",db.queryForObject("SELECT knowledge_label FROM ai_pet_reward WHERE source_kind='GAME_UNDERSTANDING'",String.class));
        int stock=stock();assertThrows(RuntimeException.class,()->tx.execute(s->pets.reviewChallenge(CHILD,row.get("id").toString(),review)));assertEquals(stock,stock());
    }
    @Test void bothConversationRewardsKeepTheSpecificKnowledgeTitle()throws Exception{
        reward("seed");String feed=reserve("ice-feed").get("id").toString();
        tx.execute(s->pets.receipt(Map.of("mac",MAC,"feedId",feed,"status","COMPLETED")));
        String step="{\"title\":\"冰的变化\",\"question\":\"冰融化后变成什么\",\"text\":\"冰吸热会变成水\",\"kind\":\"EXACT\",\"accepted\":[\"水\"],\"knowledgeId\":\"ice\"}";
        when(ai.knowledgeGame(anyInt(),anyString())).thenReturn(new ObjectMapper().readTree(step));
        var settings=pets.gate(Map.of("mac",MAC,"active",false),true);
        defaultGames.start(Map.of("mac",MAC,"feedId",feed,"eventId",feed,"reference","冰吸热会变成水。","version",settings.get("version")));
        turn("我的答案是水");pets.reviewJobs();
        assertEquals(List.of("冰的变化","冰的变化"),db.queryForList("SELECT knowledge_label FROM ai_pet_reward WHERE source_kind IN ('GAME_PARTICIPATION','GAME_UNDERSTANDING') ORDER BY source_kind",String.class));
    }
    @Test void reviewRewardsRetainTheReviewTopicAndCannotPayForAMissingItem(){
        String review=PetService.id();db.update("INSERT INTO ai_edu_review(id,child_id,item_type,item_key,title,due_at,age_stage) VALUES(?,?,'WORD','ice','冰的变化',CURRENT_TIMESTAMP,'10-13')",review,CHILD);
        tx.executeWithoutResult(s->pets.rewardReview(CHILD,review));
        tx.executeWithoutResult(s->pets.rewardReview(CHILD,review));
        tx.executeWithoutResult(s->pets.rewardReview(CHILD,"missing"));
        assertEquals(1,stock());assertEquals("冰的变化",db.queryForObject("SELECT knowledge_label FROM ai_pet_reward",String.class));
    }
}
