package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.security.user.SecurityUser;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mockStatic;

class MonitorAttentionTest {
    @Test void recognizesClearSignalsWithoutRoutingSafetyOrQuotedSpeechHere() {
        assertEquals(new MonitorAttention.Signal("EMOTION",true),signal("我最近总是很难过"));
        assertEquals(new MonitorAttention.Signal("EMOTION",false),signal("我今天有点难过"));
        assertEquals(new MonitorAttention.Signal("LEARNING",true),signal("我这几天一直听不懂数学课"));
        assertEquals(new MonitorAttention.Signal("HELP",true),signal("可以帮我联系老师吗"));
        for (String text : List.of("这道题我不会做","我并不难过","我最近没有觉得那么害怕","朋友最近说我很难过",
            "故事里我最近很难过","如果我难过怎么办","有人正在打我","爸爸打我"))
            assertNull(signal(text),text);
    }

    @Test void authorizedTurnsDeduplicateAndAllowOnlyTheRecipientToHandle() {
        String url=System.getenv("MONITOR_TEST_JDBC_URL");
        Assumptions.assumeTrue(url!=null,"explicit isolated JDBC configuration required");
        assertTrue(url.startsWith("jdbc:mysql://127.0.0.1:23306/xiaozhi_monitor_v2_test?"));
        var ds=new DriverManagerDataSource(url,System.getenv("MONITOR_TEST_JDBC_USER"),System.getenv("MONITOR_TEST_JDBC_PASSWORD"));
        var db=new JdbcTemplate(ds);
        var service=new MonitorService(db,new ObjectMapper());
        var attention=new MonitorAttention(db);
        ReflectionTestUtils.setField(service,"attention",attention);
        new TransactionTemplate(new DataSourceTransactionManager(ds)).executeWithoutResult(tx -> {
            tx.setRollbackOnly();
            String family=MonitorService.id(), child=MonitorService.id(), agent=MonitorService.id();
            String session=MonitorService.id(), external=MonitorService.id(), mac="02:00:00:00:02:03";
            db.update("INSERT INTO ai_monitor_family(id,name,owner_id) VALUES(?,'isolated',1)",family);
            db.update("INSERT INTO ai_monitor_member(family_id,user_id,role) VALUES(?,1,'OWNER'),(?,2,'GUARDIAN'),(?,3,'VIEWER')",family,family,family);
            db.update("INSERT INTO ai_monitor_child(id,family_id,nickname,birth_date,agent_id,state,cloud_consent,share_evidence,safety_contact_id) VALUES(?,?,'simulation',?,?,'ACTIVE',1,1,1)",
                child,family,LocalDate.now(ChildAgeStages.ZONE).minusYears(11),agent);
            db.update("INSERT INTO ai_device(id,agent_id,mac_address,board,app_version) VALUES(?,?,?,'esp-sparkbot','2.7.14')",MonitorService.id(),agent,mac);
            db.update("INSERT INTO ai_monitor_session(id,child_id,device_mac,external_id,age_stage,assent,notice_version) VALUES(?,?,?,?,'10-13',1,1)",session,child,mac,external);
            var recorded=(Map<?,?>)service.turn(turn(mac,external,MonitorService.id(),"我最近总是很难过"));
            assertEquals(true,recorded.get("record"));
            assertEquals(0,attention.pending(child,1,"10-13"));
            try (var security=mockStatic(SecurityUser.class)) {
                security.when(SecurityUser::getUserId).thenReturn(1L);
                var settings=new java.util.HashMap<String,Object>(Map.of("enabled",true,"shareEvidence",true,"growthAttention",true,"safetyContactId",1L));
                assertThrows(RenException.class,()->service.consent(child,settings));
                settings.put("confirmed",true);
                service.consent(child,settings);
                // Simulate informed assent to the new scope within the isolated fixture.
                db.update("UPDATE ai_monitor_session SET assent=1,notice_version=2 WHERE id=?",session);
                var first=turn(mac,external,MonitorService.id(),"我今天有点难过");
                service.turn(first);
                service.turn(first);
                assertEquals(0,attention.pending(child,1,"10-13"));
                service.turn(turn(mac,external,MonitorService.id(),"我现在还是很难过"));
                service.turn(turn(mac,external,MonitorService.id(),"我一直听不懂数学课"));
                service.turn(turn(mac,external,MonitorService.id(),"爸爸打我"));
                assertEquals(2,attention.pending(child,1,"10-13"));
                assertEquals(1,db.queryForObject("SELECT COUNT(*) FROM ai_monitor_alert WHERE child_id=?",Integer.class,child));
                assertEquals(0,attention.pending(child,1,"6-9"));
                assertEquals(0,attention.pending(child,2,"10-13"));
                var emotion=attention.list(child,1,"10-13").stream().filter(row->"EMOTION".equals(row.get("category"))).findFirst().orElseThrow();
                String reminder=emotion.get("id").toString();
                assertEquals(2,((Number)emotion.get("seen_count")).intValue());
                security.when(SecurityUser::getUserId).thenReturn(2L);
                assertThrows(RenException.class,()->service.handleAttention(child,reminder,Map.of("status","RESOLVED","expectedStatus","OPEN")));
                security.when(SecurityUser::getUserId).thenReturn(3L);
                assertThrows(RenException.class,()->service.handleAttention(child,reminder,Map.of("status","RESOLVED","expectedStatus","OPEN")));
                security.when(SecurityUser::getUserId).thenReturn(1L);
                service.handleAttention(child,reminder,Map.of("status","OBSERVING","expectedStatus","OPEN"));
                assertThrows(RenException.class,()->service.handleAttention(child,reminder,Map.of("status","RESOLVED","expectedStatus","OPEN")));
                service.handleAttention(child,reminder,Map.of("status","RESOLVED","expectedStatus","OBSERVING"));
                service.turn(turn(mac,external,MonitorService.id(),"我还是有点难过"));
                assertEquals(1,attention.pending(child,1,"10-13"));
                service.correct(child,first.get("eventId").toString(),Map.of("excluded",true));
                assertEquals(2,((Number)attention.list(child,1,"10-13").stream()
                    .filter(row->reminder.equals(row.get("id"))).findFirst().orElseThrow().get("seen_count")).intValue());
                verifyFeedbackAndPagination(db,service,child,session);
            }
        });
    }

    private static void verifyFeedbackAndPagination(JdbcTemplate db,MonitorService service,String child,String session) {
        String report=MonitorService.id();
        db.update("INSERT INTO ai_monitor_report(id,child_id,session_id,source_revision,model_id,body_json) SELECT ?,child_id,id,revision,'test','{}' FROM ai_monitor_session WHERE id=?",report,session);
        service.feedback(child,Map.of("reportId",report,"content","模拟家长观察"));
        service.feedback(child,Map.of("ageStage","6-9","content","模拟历史年龄段观察"));
        db.update("DELETE FROM ai_monitor_report WHERE id=?",report);
        var detail=(Map<?,?>)service.detail(child,false,"10-13");
        var feedback=(List<?>)detail.get("feedback");
        assertEquals(1,feedback.size());
        assertEquals(session,((Map<?,?>)feedback.getFirst()).get("session_id"));
        assertNull(((Map<?,?>)feedback.getFirst()).get("report_id"));
        db.update("INSERT INTO ai_monitor_session(id,child_id,device_mac,external_id,age_stage) VALUES(?,?,?,?,'10-13')",MonitorService.id(),child,"mock",MonitorService.id());
        var page=(Map<?,?>)service.sessions(child,8,1,"10-13","work");
        assertEquals(1L,page.get("total"));
        assertEquals(2L,page.get("allTotal"));
        assertEquals(1,page.get("page"));
        assertEquals(session,((Map<?,?>)((List<?>)page.get("list")).getFirst()).get("id"));
    }

    private static MonitorAttention.Signal signal(String text) {
        return MonitorAttention.classify(text,MonitorPolicy.risk(text));
    }

    private static Map<String,Object> turn(String mac,String session,String event,String content) {
        return Map.of("mac",mac,"sessionId",session,"eventId",event,"content",content,"source","AUDIO");
    }
}
