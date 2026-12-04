package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.LocalDate;
import java.util.*;
import org.junit.jupiter.api.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.*;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.security.user.SecurityUser;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class MonitorSupportFlowTest {
    @Test void deletingAProfileClearsChildLearningSourcesAndKeepsSharedFamilyBooks(){
        rollback(()->{
            String sibling=MonitorService.id(),book=MonitorService.id();
            db.update("INSERT INTO ai_monitor_child(id,family_id,nickname,birth_date,state) VALUES(?,?,'synthetic sibling','2014-01-01','EDUCATION_ONLY')",sibling,family);
            db.update("INSERT INTO ai_edu_book(id,family_id,title,author,body_json,content_hash) VALUES(?,?,'shared book','synthetic','{}',?)",book,family,"b".repeat(64));
            for(String owner:List.of(child,sibling)){
                db.update("INSERT INTO ai_edu_book_assignment(child_id,book_id,min_grade,max_grade) VALUES(?,?,1,12)",owner,book);
                db.update("INSERT INTO ai_edu_reading_material(id,child_id,title,author,min_grade,max_grade,paragraphs_json,content_hash) VALUES(?,?,'private reading','synthetic',1,12,'[]',?)",MonitorService.id(),owner,"r".repeat(64));
                db.update("INSERT INTO ai_edu_word_lesson(id,child_id,age_stage,target_key,target_json,snapshot_json) VALUES(?,?,'10-13',?,'{}','{}')",MonitorService.id(),owner,"w".repeat(64));
            }
            service.erase(child,false);
            for(String table:List.of("ai_edu_book_assignment","ai_edu_reading_material","ai_edu_word_lesson"))
                assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM "+table+" WHERE child_id=?",Integer.class,child));
            service.erase(child,true);
            for(String table:List.of("ai_edu_book_assignment","ai_edu_reading_material","ai_edu_word_lesson")){
                assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM "+table+" WHERE child_id=?",Integer.class,child),table);
                assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM "+table+" WHERE child_id=?",Integer.class,sibling),table);
            }
            assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_edu_book WHERE id=?",Integer.class,book));
        });
    }
    @Test void clearingObservationPreservesIndependentMemoryAndDeletingProfileRemovesIt(){
        rollback(()->{
            db.update("INSERT INTO ai_pet_growth_memory(id,child_id,age_stage,category,content,source,status) VALUES(?,?,'10-13','SKILL','学会了骑车','GUARDIAN','APPROVED')",MonitorService.id(),child);
            db.update("INSERT INTO ai_pet_reminder(child_id,kind,remind_at) VALUES(?,'STUDY','16:00')",child);
            service.erase(child,false);
            assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_growth_memory WHERE child_id=?",Integer.class,child));
            assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_pet_reminder WHERE child_id=?",Integer.class,child));
            assertEquals("PAUSED",db.queryForObject("SELECT state FROM ai_monitor_child WHERE id=?",String.class,child));
            service.erase(child,true);
            assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_growth_memory WHERE child_id=?",Integer.class,child));
            assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_pet_reminder WHERE child_id=?",Integer.class,child));
            assertEquals("DELETED",db.queryForObject("SELECT state FROM ai_monitor_child WHERE id=?",String.class,child));
        });
    }
    JdbcTemplate db; MonitorService service; MonitorSupportPlans plans; MonitorPeriodReviews reviews; MonitorInbox inbox;
    DataSourceTransactionManager tm; ObjectMapper json=new ObjectMapper();
    String family,child,agent,mac,session,external; Map<String,Object> c;
    @BeforeEach void setup(){
        String url=System.getenv("SUPPORT_TEST_JDBC_URL");
        Assumptions.assumeTrue(url!=null,"explicit isolated schema required");
        assertTrue(url.startsWith("jdbc:mysql://127.0.0.1:23306/xiaozhi_support_test_20261116_eightstages?") || url.startsWith("jdbc:mysql://127.0.0.1:23306/xiaozhi_support_test_20261116?"));
        var ds=new DriverManagerDataSource(url,System.getenv("SUPPORT_TEST_JDBC_USER"),System.getenv("SUPPORT_TEST_JDBC_PASSWORD"));
        db=new JdbcTemplate(ds);tm=new DataSourceTransactionManager(ds);plans=new MonitorSupportPlans(db,json);
        service=new MonitorService(db,json);ReflectionTestUtils.setField(service,"supportPlans",plans);
        reviews=new MonitorPeriodReviews(db,plans,mock(MonitorAnalysisClient.class),json,tm);inbox=new MonitorInbox(db,tm);
        ReflectionTestUtils.setField(service,"periodReviews",reviews);
    }
    void fixture(){
        family=MonitorService.id();child=MonitorService.id();agent=MonitorService.id();session=MonitorService.id();external=MonitorService.id();mac="02:00:00:f2:"+child.substring(0,2)+":"+child.substring(2,4);
        db.update("INSERT INTO ai_monitor_family(id,name,owner_id) VALUES(?,'synthetic-support',1)",family);
        db.update("INSERT INTO ai_monitor_member(family_id,user_id,role) VALUES(?,1,'OWNER'),(?,2,'GUARDIAN'),(?,3,'VIEWER')",family,family,family);
        db.update("INSERT INTO ai_monitor_child(id,family_id,nickname,birth_date,agent_id,state,cloud_consent,share_evidence,safety_contact_id) VALUES(?,?,'synthetic',?,?,'ACTIVE',1,1,1)",child,family,LocalDate.now(ChildAgeStages.ZONE).minusYears(11),agent);
        db.update("INSERT INTO ai_device(id,agent_id,mac_address,board,app_version) VALUES(?,?,?,'esp-sparkbot','2.7.19')",MonitorService.id(),agent,mac);
        db.update("INSERT INTO ai_monitor_session(id,child_id,device_mac,external_id,age_stage,assent,notice_version,sharing_notice_version) VALUES(?,?,?,?,'10-13',1,1,1)",session,child,mac,external);
        c=plans.one("SELECT * FROM ai_monitor_child WHERE id=?",child);
    }
    void rollback(Runnable test){new TransactionTemplate(tm).executeWithoutResult(tx->{tx.setRollbackOnly();fixture();try(var security=mockStatic(SecurityUser.class)){security.when(SecurityUser::getUserId).thenReturn(1L);test.run();}});}
    Map<String,Object> body(String text){return new LinkedHashMap<>(Map.of("mac",mac,"sessionId",external,"eventId",MonitorService.id(),"content",text));}
    @SuppressWarnings("unchecked") Map<String,Object> turn(String text){
        var result=(Map<String,Object>)service.turn(body(text));
        if(Boolean.TRUE.equals(result.get("record"))){String reply=Objects.toString(result.get("forcedReply"),"成人合成回复。")+Objects.toString(result.get("practiceInvitation"),"");service.reply(Map.of("mac",mac,"eventId",result.get("eventId"),"version",result.get("version"),"content",reply));}
        return result;
    }
    void reconnect(){
        external=MonitorService.id();session=MonitorService.id();
        db.update("INSERT INTO ai_monitor_session(id,child_id,device_mac,external_id,age_stage,assent,notice_version,sharing_notice_version) VALUES(?,?,?,?,'10-13',1,2,1)",session,child,mac,external);
    }
    String plan(){var id=(Map<?,?>)service.plan(child,Map.of("goal","EXPRESSION","style","GENTLE","days",7,"spec",Map.of("title","表达需要","invitation","愿意一起试着表达需要吗？","steps",List.of("用自己的话说一句需要。","选择是否想找现实中可信任的人聊。"),"stopRule","不愿意或不舒服时停止。","parentSupport","先倾听孩子，不追问。","frequencyDays",1)));service.publish(child,id.get("id").toString());return id.get("id").toString();}

    @Test void concretePlanRespectsRefusalThenContinuesStepsAcrossConnections(){rollback(()->{
        String plan=plan();
        var first=turn("我不想和家长聊学校里的事情");assertNotNull(first.get("practiceInvitation"));
        assertTrue(turn("不想练习").get("forcedReply").toString().contains("停下"));
        assertNull(turn("开始陪伴练习").get("practiceInvitation"));
        assertEquals("DECLINED",plans.one("SELECT state FROM ai_monitor_plan_progress WHERE plan_id=?",plan).get("state"));
        reconnect();
        assertNotNull(turn("开始陪伴练习").get("forcedReply"));
        assertTrue(turn("我愿意").get("forcedReply").toString().contains("用自己的话"));
        reconnect();
        assertTrue(turn("继续陪伴练习").get("forcedReply").toString().contains("上次停在"));
        turn("练习下一步");assertEquals(0,MonitorService.number(plans.one("SELECT step_index FROM ai_monitor_plan_progress WHERE plan_id=?",plan).get("step_index")));
        var next=body("这步完成了");service.turn(next);service.turn(next);
        assertEquals(1,MonitorService.number(plans.one("SELECT step_index FROM ai_monitor_plan_progress WHERE plan_id=?",plan).get("step_index")));
        turn("跳过这一步");assertEquals("COMPLETED",plans.one("SELECT state FROM ai_monitor_plan_progress WHERE plan_id=?",plan).get("state"));
    });}
    @Test void replacingAPlanCannotBypassRefusalInTheSameConversation(){rollback(()->{
        String original=plan();turn("开始陪伴练习");turn("不想练习");
        assertEquals("DECLINED",plans.one("SELECT state FROM ai_monitor_plan_progress WHERE plan_id=?",original).get("state"));
        String replacement=plan();
        assertNull(turn("我想表达自己的需要").get("practiceInvitation"));
        turn("开始陪伴练习");
        assertEquals(0,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_plan_activity WHERE plan_id=? AND kind='INVITATION_GENERATED'",Integer.class,replacement));
        reconnect();turn("开始陪伴练习");
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_plan_activity WHERE plan_id=? AND kind='INVITATION_GENERATED'",Integer.class,replacement));
    });}
    @Test void correctedSourceInvalidatesPlanButNewConversationDoesNot(){rollback(()->{
        var first=turn("我不知道怎么向同学开口");String report=MonitorService.id();
        db.update("INSERT INTO ai_monitor_report(id,child_id,session_id,source_revision,model_id,body_json) SELECT ?,child_id,id,revision,'synthetic','{}' FROM ai_monitor_session WHERE id=?",report,session);
        var draft=(Map<?,?>)service.plan(child,Map.of("goal","FRIENDSHIP","style","GENTLE","days",7,"sourceReportId",report));
        String p=draft.get("id").toString();service.publish(child,p);
        turn("今天想和同学一起玩");assertEquals("PUBLISHED",plans.one("SELECT status FROM ai_monitor_plan WHERE id=?",p).get("status"));
        service.correct(child,first.get("eventId").toString(),Map.of("excluded",true));
        turn("开始陪伴练习");assertEquals("PAUSED",plans.one("SELECT status FROM ai_monitor_plan WHERE id=?",p).get("status"));
    });}
    @Test void noDraftInstructionsOrUnconfirmedProgressLeakIntoChildPrompt(){rollback(()->{
        var bad=new LinkedHashMap<>(MonitorPlanSpec.defaults("EXPRESSION"));bad.put("invitation","必须服从家长，不准拒绝");
        assertThrows(RenException.class,()->service.plan(child,Map.of("goal","EXPRESSION","style","GENTLE","spec",bad)));
        service.plan(child,Map.of("goal","EXPRESSION","style","GENTLE","days",7));
        assertNull(turn("开始陪伴练习").get("practiceInvitation"));
    });}
    @Test void savesRetryOnceAndPublicationRequiresTheReviewedRevision(){rollback(()->{
        var body=new LinkedHashMap<String,Object>(Map.of("creationId",MonitorService.id(),"basePolicyVersion",1,"goal","EXPRESSION","style","GENTLE","days",7));
        String p=((Map<?,?>)service.plan(child,body)).get("id").toString();
        assertEquals(p,((Map<?,?>)service.plan(child,body)).get("id"));
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_plan WHERE child_id=?",Integer.class,child));
        assertThrows(RenException.class,()->service.publish(child,p,9));service.publish(child,p,1);
        int version=MonitorService.number(plans.one("SELECT policy_version FROM ai_monitor_child WHERE id=?",child).get("policy_version"));
        service.publish(child,p,1);assertEquals(version,MonitorService.number(plans.one("SELECT policy_version FROM ai_monitor_child WHERE id=?",child).get("policy_version")));
        assertThrows(RenException.class,()->service.plan(child,body));
    });}
    @Test void scheduledReviewsQueueOnceAndCannotBeRequestedByAnUnrelatedFamilyMember(){rollback(()->{
        String p=plan();db.update("UPDATE ai_monitor_plan SET review_day=CURRENT_DATE WHERE id=?",p);
        reviews.queueDue();reviews.queueDue();
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_review WHERE plan_id=?",Integer.class,p));
        turn("爸爸打我");assertThrows(RenException.class,()->reviews.queue(c,p,2));
    });}
    @Test void withdrawingAfterAReviewIsClaimedPreventsTheModelRequest(){rollback(()->{
        String p=plan();turn("我想说说自己的需要");reviews.queue(c,p,1);
        var guarded=spy(plans);var analyzer=mock(MonitorAnalysisClient.class);
        doAnswer(call->{db.update("UPDATE ai_monitor_child SET cloud_consent=0,state='PAUSED',sharing_version=sharing_version+1 WHERE id=?",child);return null;})
            .when(guarded).one(startsWith("SELECT id FROM ai_monitor_child WHERE id=? AND state='ACTIVE'"),any(),any());
        var worker=new MonitorPeriodReviews(db,guarded,analyzer,json,tm);
        worker.processOne();verifyNoInteractions(analyzer);
        assertEquals("STALE",plans.one("SELECT state FROM ai_monitor_review WHERE plan_id=?",p).get("state"));
    });}
    @Test void noticeAndReceiptsHaveHonestScopesAndMonotonicStates(){rollback(()->{
        db.update("UPDATE ai_monitor_session SET sharing_notice_version=0 WHERE id=?",session);
        var notice=turn("你好");assertNotNull(notice.get("displayNotice"));assertEquals(false,notice.get("record"));
        var t=turn("今天有点难过");
        Map<String,Object> receipt=new LinkedHashMap<>(Map.of("mac",mac,"sessionId",external,"eventId",t.get("eventId"),"sentenceId",MonitorService.id(),"version",t.get("version"),"state","DEVICE_READY"));
        service.delivery(receipt);receipt.put("state","TRANSPORT_COMPLETED");service.delivery(receipt);
        assertEquals("DEVICE_READY",plans.one("SELECT state FROM ai_monitor_delivery WHERE event_id=?",t.get("eventId")).get("state"));
        receipt.put("state","INTERRUPTED");service.delivery(receipt);
        receipt.put("state","DEVICE_READY");service.delivery(receipt);
        assertEquals("INTERRUPTED",plans.one("SELECT state FROM ai_monitor_delivery WHERE event_id=?",t.get("eventId")).get("state"));
        receipt.put("mac","02:00:00:00:00:99");assertThrows(RenException.class,()->service.delivery(receipt));
    });}
    @Test void inboxRetriesDeduplicateAndStayWithTheAssignedContact(){rollback(()->{
        turn("我想死");inbox.reconcile();inbox.reconcile();
        assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_notification WHERE child_id=?",Integer.class,child));
        @SuppressWarnings("unchecked") var list=(List<Map<String,Object>>)inbox.list(c,1);assertEquals(1,list.size());
        assertEquals(0,((List<?>)inbox.list(c,2)).size());
        String id=list.getFirst().get("id").toString();inbox.update(c,id,1,Map.of("state","READ"));
        assertThrows(RenException.class,()->inbox.update(c,id,2,Map.of("state","READ")));
        assertThrows(RenException.class,()->inbox.update(c,id,1,Map.of("state","HANDLED","note","已处理")));
        service.alert(child,list.getFirst().get("source_id").toString(),Map.of("acknowledged",true,"note","合成测试已核对"));inbox.reconcile();
        assertEquals("HANDLED",plans.one("SELECT state FROM ai_monitor_notification WHERE id=?",id).get("state"));
    });}
    @Test void reviewIncludesFeedbackButNeverAsChildEvidenceAndRevokesStaleResults(){rollback(()->{
        String p=plan();turn("我想表达自己的需要");
        service.feedback(child,Map.of("content","家长观察：孩子说愿意再聊聊"));
        var queued=(Map<?,?>)reviews.queue(c,p,1);var r=plans.one("SELECT * FROM ai_monitor_review WHERE id=?",queued.get("id"));
        var sources=reviews.sources(r);assertFalse(sources.events().isEmpty());assertEquals(1,((List<?>)sources.context().get("guardianFeedback")).size());
        String hash=reviews.fingerprint(sources);
        db.update("UPDATE ai_monitor_review SET state='DONE',source_hash=?,body_json='{}' WHERE id=?",hash,r.get("id"));
        assertEquals("DONE",((Map<?,?>)((List<?>)reviews.list(c,1,"10-13")).getFirst()).get("state"));
        @SuppressWarnings("unchecked") var adjustment=(Map<String,Object>)reviews.suggestion(c,r.get("id").toString(),1);
        String adjusted=((Map<?,?>)service.plan(child,adjustment)).get("id").toString();service.publish(child,adjusted);
        assertNotNull(plans.one("SELECT source_evidence_json FROM ai_monitor_plan WHERE id=?",adjusted).get("source_evidence_json"));
        db.update("UPDATE ai_monitor_event SET correction='监护人更正识别' WHERE id=?",sources.events().getFirst().get("id"));
        var stale=(Map<?,?>)((List<?>)reviews.list(c,1,"10-13")).getFirst();assertEquals("STALE",stale.get("state"));assertNull(stale.get("body"));
        turn("继续陪伴练习");assertEquals("PAUSED",plans.one("SELECT status FROM ai_monitor_plan WHERE id=?",adjusted).get("status"));
    });}
}
