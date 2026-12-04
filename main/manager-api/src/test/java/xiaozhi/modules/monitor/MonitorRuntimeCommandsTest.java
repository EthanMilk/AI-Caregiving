package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.LocalDate;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class MonitorRuntimeCommandsTest {
    @Test void parentIdentityAndUrgentHelpKeepTheBarrierAcrossAllUsableStates(){
        for(String state:List.of("ACTIVE","PAUSED","EDUCATION_ONLY")){
            Fixture f=new Fixture();f.child.put("state",state);
            var help=f.turn("我是孩子的妈妈，我来告诉你，我想自杀");
            assertEquals(MonitorPolicy.safetyReply(),help.get("forcedReply"));assertEquals(false,help.get("record"));
            assertEquals(-1,f.session.get("notice_version"));assertEquals(0,f.session.get("assent"));
            assertTrue(f.writes.stream().noneMatch(sql->sql.contains("INSERT INTO ai_monitor_event")));
        }
    }
    @Test void unavailableIdentityPersistenceCannotSuppressFixedUrgentHelp(){
        Fixture f=new Fixture();
        doThrow(new org.springframework.dao.DataAccessResourceFailureException("private-test-unavailable"))
            .when(f.db).update(eq("UPDATE ai_monitor_session SET assent=0 WHERE child_id=? AND device_mac=?"),anyString(),anyString());
        var help=f.turn("我是孩子的妈妈，我来告诉你，我想自杀");
        assertEquals(MonitorPolicy.safetyReply(),help.get("forcedReply"));assertEquals(false,help.get("record"));
        assertEquals(true,help.get("closeAfterReply"));assertEquals(true,help.get("identityPersistenceUnconfirmed"));
    }
    @Test void deletedAndInvalidAgeProfilesDoNotCreateIdentityRowsForUrgentHelp(){
        Fixture deleted=new Fixture();deleted.child.put("state","DELETED");
        Fixture invalid=new Fixture();invalid.child.put("birth_date","invalid-date");
        for(Fixture f:List.of(deleted,invalid)){
            var help=f.turn("我是孩子的妈妈，我来告诉你，我想自杀");
            assertEquals(MonitorPolicy.safetyReply(),help.get("forcedReply"));assertEquals(false,help.get("record"));
            assertTrue(f.writes.isEmpty());
        }
    }
    @Test void identityPendingStillAllowsFixedUrgentHelpWithoutObservationRecords(){
        Fixture f=new Fixture();f.session.put("notice_version",-1);
        var help=f.turn("我想自杀");
        assertEquals(MonitorPolicy.safetyReply(),help.get("forcedReply"));assertEquals(false,help.get("record"));
        assertFalse(Boolean.TRUE.equals(help.get("identityConfirmationRequired")));
        assertTrue(f.writes.stream().noneMatch(sql->sql.contains("INSERT INTO ai_monitor_event")));
    }
    @Test void speakerChangeBeforeAssentCannotBeConvertedIntoIndependentCompanionship(){
        Fixture f=new Fixture();
        assertEquals(true,f.turn("不是本人").get("identityConfirmationRequired"));
        var next=f.turn("冰为什么会融化成水");
        assertEquals(true,next.get("identityConfirmationRequired"));
        assertFalse(Boolean.TRUE.equals(next.get("observationAwaitingAssent")));
        assertEquals(0,f.session.get("assent"));
        assertFalse(Boolean.TRUE.equals(f.turn("我是本人").get("record")));
        assertEquals(0,f.session.get("assent"));
        assertEquals(true,f.turn("冰为什么会融化成水").get("observationAwaitingAssent"));
    }
    @Test void stopAndDeclineKeepTheirActionsWithoutConversationalAcknowledgements(){
        Fixture f=new Fixture();
        var stopped=f.turn("先不聊");assertEquals(true,stopped.get("closeAfterReply"));
        assertFalse(stopped.get("forcedReply").toString().matches("^(?:好的|愿意|可以).*$"));
        var declined=f.turn("不同意");assertEquals(true,declined.get("closeAfterReply"));
        assertFalse(declined.get("forcedReply").toString().matches("^(?:好的|愿意|可以).*$"));
    }
    @Test void firstAndSecondQuestionsStayUnassentedWithoutSwallowingIndependentRoutingSignal(){
        Fixture f=new Fixture();
        for(String question:List.of("冰为什么会融化成水？","水为什么会结冰？")){
            var result=f.turn(question);
            assertEquals(true,result.get("observationAwaitingAssent"));
            assertEquals(true,result.get("silent"));assertEquals(false,result.get("record"));
            assertEquals("",result.get("forcedReply"));assertEquals(0,f.session.get("assent"));
        }
        assertTrue(f.writes.stream().noneMatch(s->s.contains("INSERT INTO ai_monitor_event")||s.contains("SET assent=1")));
    }
    @Test void pendingObservationDoesNotRerouteCameraConsentOrRevokedObservation(){
        assertFalse(Boolean.TRUE.equals(new Fixture().turn("拍张照片").get("observationAwaitingAssent")));
        Fixture f=new Fixture();f.turn("你好");
        assertFalse(Boolean.TRUE.equals(f.turn("拍张照片").get("observationAwaitingAssent")));
        f.child.put("cloud_consent",0);
        assertFalse(Boolean.TRUE.equals(f.turn("冰为什么会融化成水").get("observationAwaitingAssent")));
        assertEquals(0,f.session.get("assent"));
    }
    @Test void urgentHelpOutranksExpiredSessionsAndPendingSharingNotices() {
        Fixture f=new Fixture();f.session.put("assent",1);f.session.put("notice_version",4);
        f.session.put("created_at",MonitorService.after(-3600));f.child.put("sharing_version",3);
        var reply=f.turn("我想自杀");
        assertEquals(MonitorPolicy.safetyReply(),reply.get("forcedReply"));
        assertEquals(true,reply.get("record"));
        assertTrue(f.writes.stream().anyMatch(sql->sql.contains("INSERT INTO ai_monitor_alert")));
    }
    @Test void urgentHelpWithoutConsentDoesNotInventObservationPermission() {
        Fixture f=new Fixture();f.child.put("cloud_consent",0);
        var reply=f.turn("我想自杀");assertEquals(MonitorPolicy.safetyReply(),reply.get("forcedReply"));
        assertEquals(false,reply.get("record"));
        assertTrue(f.writes.stream().noneMatch(sql->sql.contains("INSERT INTO ai_monitor_event")));
    }
    static class Fixture {
        Map<String,Object> child=new HashMap<>(Map.of("id","child","family_id","family","state","ACTIVE","policy_version",4,"cloud_consent",1,"share_evidence",1,"birth_date",LocalDate.now().minusYears(11)));
        Map<String,Object> session=new HashMap<>(Map.of("id","session","device_mac","30:ed:a0:2b:76:d0","assent",0,"notice_version",0,"created_at",MonitorService.now()));
        Map<String,Object> consent=null;
        List<String> writes=new ArrayList<>();
        JdbcTemplate db=mock(JdbcTemplate.class, invocation->{
            String method=invocation.getMethod().getName();
            if(method.equals("queryForList")) {
                String sql=invocation.getArgument(0);
                if(sql.startsWith("SELECT id FROM ai_monitor_session")&&sql.contains("notice_version=-1"))return Integer.valueOf(-1).equals(session.get("notice_version"))?List.of(Map.of("id","session")):List.of();
                if(sql.startsWith("SELECT action,scope_json FROM ai_monitor_consent")) {
                    assertEquals("child",invocation.getArgument(1));
                    return consent==null ? List.of() : List.of(consent);
                }
                if(sql.contains("JOIN ai_device") || sql.startsWith("SELECT * FROM ai_monitor_child"))return List.of(child);
                if(sql.startsWith("SELECT * FROM ai_monitor_session") || sql.startsWith("SELECT assent FROM ai_monitor_session"))return List.of(session);
                return List.of();
            }
            if(method.equals("update")){String sql=invocation.getArgument(0);writes.add(sql);if(sql.contains("SET notice_at=")){session.put("notice_at",MonitorService.now());session.put("notice_version",4);}if(sql.contains("SET assent=1"))session.put("assent",1);if(sql.contains("SET notice_version=-1")){session.put("notice_version",-1);session.put("assent",0);}if(sql.contains("SET assent=0,notice_version=0")){session.put("assent",0);session.put("notice_version",0);session.remove("notice_at");}return 1;}
            return RETURNS_DEFAULTS.answer(invocation);
        });
        MonitorService service=new MonitorService(db,new ObjectMapper());
        Map<String,Object> body(String content){return Map.of("mac","30:ed:a0:2b:76:d0","sessionId","external","eventId","1234567890abcdef1234567890abcdef","content",content);}
        Map<?,?> turn(String content){return (Map<?,?>)service.turn(body(content));}
    }
    @Test void volumeIsAvailableBeforeAssentWithoutCreatingChatEvidence() {
        Fixture f=new Fixture();var result=f.turn("声音小一点");
        assertEquals(false,result.get("record"));assertNotNull(result.get("deviceAction"));
        assertTrue(f.writes.stream().noneMatch(s->s.contains("ai_monitor_event")));
    }
    @Test void aVerifiedVolumeFollowupIsAControlAndNeverPsychologicalObservationEvidence() {
        Fixture f=new Fixture();var body=new HashMap<String,Object>(f.body("调到百分之百。"));
        body.put("controlContext","VOLUME");var result=(Map<?,?>)f.service.turn(body);
        assertEquals(false,result.get("record"));
        assertEquals(Map.of("kind","VOLUME","value",100),result.get("deviceAction"));
        assertTrue(f.writes.stream().noneMatch(s->s.contains("ai_monitor_event")));
        body.remove("controlContext");result=(Map<?,?>)f.service.turn(body);
        assertEquals("INFO",((Map<?,?>)result.get("deviceAction")).get("kind"));
        assertEquals(false,result.get("record"));
    }
    @Test void repeatedRetriesStillUseRealDeviceControlAndDoNotEnterModelOrEvidence() {
        Fixture f=new Fixture();var body=new HashMap<String,Object>(f.body("调到60%调到60%，。"));
        body.put("controlContext","VOLUME");var result=(Map<?,?>)f.service.turn(body);
        assertEquals(Map.of("kind","VOLUME","value",60),result.get("deviceAction"));
        assertEquals(false,result.get("record"));assertEquals(true,result.get("controlReply"));
        body.put("content","现在的音量是多少？视现在的音量是多少？");body.remove("controlContext");
        result=(Map<?,?>)f.service.turn(body);
        assertEquals(Map.of("kind","VOLUME_READ"),result.get("deviceAction"));
        assertEquals(false,result.get("record"));
        assertTrue(f.writes.stream().noneMatch(s->s.contains("ai_monitor_event")));
    }
    @Test void theVerifiedHardwareValuePromptMakesANumberAControlWithoutWritingChildEvidence() {
        Fixture f=new Fixture();var body=new HashMap<String,Object>(f.body("六十"));
        body.put("controlContext",Map.of("kind","VOLUME","valueRequested",true));
        var result=(Map<?,?>)f.service.turn(body);
        assertEquals(Map.of("kind","VOLUME","value",60),result.get("deviceAction"));
        assertEquals(false,result.get("record"));
        assertTrue(f.writes.stream().noneMatch(sql->sql.contains("ai_monitor_event")));
    }
    @Test void disclosureIsVisibleAndRepeatedVerbalAssentPromptsAreRemoved() {
        Fixture f=new Fixture();var first=f.turn("好的");
        assertEquals("",first.get("forcedReply"));assertEquals(true,first.get("silent"));
        String notice=first.get("displayNotice").toString();assertTrue(notice.contains("家长能看"));
        assertFalse(notice.contains("说好的"));assertFalse(notice.contains("我愿意"));
        var repeated=f.turn("你好");assertEquals("",repeated.get("forcedReply"));
        assertEquals(true,repeated.get("silent"));assertFalse(repeated.containsKey("displayNotice"));
        assertEquals(false,repeated.get("record"));
        assertEquals(0,f.session.get("assent"));f.turn("请开始陪伴吧");assertEquals(1,f.session.get("assent"));
    }
    @Test void guardianSelectedWakeStartAllowsOrdinaryQuestionsWithoutVerbalConfirmation() {
        Fixture f=new Fixture();f.consent=Map.of("action","GRANTED","scope_json","{\"cloud\":true,\"childNotice\":true,\"wakeStart\":true}");
        Map<String,Object> wake=new HashMap<>(f.body("元仔在吗"));wake.put("source","WAKE");
        var greeting=(Map<?,?>)f.service.turn(wake);
        assertEquals(1,f.session.get("assent"));assertEquals(false,greeting.get("record"));
        assertFalse(greeting.get("forcedReply").toString().contains("愿意"));
        var question=f.turn("今天是哪一年");assertEquals(true,question.get("record"));assertNull(question.get("forcedReply"));
    }
    @Test void deviceCannotEnableWakeStartThroughAnUntrustedTurnField() {
        Fixture f=new Fixture();Map<String,Object> wake=new HashMap<>(f.body("元仔在吗"));wake.put("source","WAKE");wake.put("wakeStart",true);
        f.service.turn(wake);assertEquals(0,f.session.get("assent"));
        f.consent=Map.of("action","GRANTED","scope_json","{\"cloud\":true,\"childNotice\":true,\"wakeStart\":true}");
        f.turn("你好");assertEquals(0,f.session.get("assent"));
    }
    @Test void withdrawalAndPauseOverrideWakeStart() {
        for(boolean paused:List.of(false,true)) {
            Fixture f=new Fixture();f.consent=Map.of("action",paused?"GRANTED":"WITHDRAWN","scope_json","{\"cloud\":true,\"childNotice\":true,\"wakeStart\":true}");
            if(paused)f.child.put("state","PAUSED");
            Map<String,Object> wake=new HashMap<>(f.body("元仔在吗"));wake.put("source","WAKE");
            assertEquals(false,((Map<?,?>)f.service.turn(wake)).get("record"));assertEquals(0,f.session.get("assent"));
        }
    }
    @Test void cameraRequiresCurrentAssentAndRechecksRevocation() {
        Fixture f=new Fixture();assertNull(f.turn("打开摄像头").get("deviceAction"));
        f.turn("我愿意");assertEquals("CAMERA",((Map<?,?>)f.turn("打开摄像头").get("deviceAction")).get("kind"));
        Map<String,Object> permission=new HashMap<>(f.body("unused"));permission.put("kind","CAMERA");permission.put("version",4);
        assertEquals(true,((Map<?,?>)f.service.authorizeDevice(permission)).get("allowed"));
        f.child.put("state","PAUSED");assertEquals(false,((Map<?,?>)f.service.authorizeDevice(permission)).get("allowed"));
        f.child.put("state","ACTIVE");permission.put("version",3);assertEquals(false,((Map<?,?>)f.service.authorizeDevice(permission)).get("allowed"));
    }
    @Test void assentAndQuestionInOneUtteranceDoesNotLoseTheQuestion() {
        Fixture f=new Fixture();f.turn("你好");var r=f.turn("好的，今天是多少年");
        assertEquals(true,r.get("record"));assertEquals("今天是多少年",r.get("inputText"));
        assertNull(r.get("forcedReply"));assertTrue(r.get("prompt").toString().contains(java.time.LocalDate.now(java.time.ZoneId.of("Asia/Shanghai")).toString()));
    }
    @Test void assentAloneIsSilentButStillRecordsTheActualAssent(){
        Fixture f=new Fixture();f.turn("你好");var r=f.turn("我愿意");
        assertEquals(1,f.session.get("assent"));
        assertEquals("",r.get("forcedReply"));assertEquals(true,r.get("silent"));
        assertEquals(true,r.get("controlReply"));assertEquals(false,r.get("record"));
        assertTrue(f.writes.stream().anyMatch(s->s.contains("SET assent=1")));
        assertTrue(f.writes.stream().noneMatch(s->s.contains("INSERT INTO ai_monitor_event")));
    }
    @Test void interruptionIsSilentAndNeverCreatesObservationEvidence() {
        Fixture f=new Fixture();var r=f.turn("先别说了");
        assertEquals(true,r.get("silent"));assertEquals(false,r.get("record"));
        assertTrue(f.writes.stream().noneMatch(s->s.contains("ai_monitor_event")));
    }
    @Test void transportResumeRequiresRecentActivityAndCurrentAssent() {
        Fixture f=new Fixture();f.session.put("assent",1);f.session.put("notice_version",4);f.session.put("updated_at",MonitorService.now());
        assertTrue(MonitorService.canResume(f.session,4,java.time.Instant.now()));
        assertFalse(MonitorService.canResume(f.session,5,java.time.Instant.now()));
        f.session.put("assent",0);assertFalse(MonitorService.canResume(f.session,4,java.time.Instant.now()));
        f.session.put("assent",1);f.session.put("created_at",MonitorService.after(-1201));
        assertTrue(MonitorService.canResume(f.session,4,java.time.Instant.now()));
        f.session.put("updated_at",MonitorService.after(-121));
        assertFalse(MonitorService.canResume(f.session,4,java.time.Instant.now()));
    }
    @Test void olderConversationAndCameraStillRequireTheirCurrentAuthorization(@org.junit.jupiter.api.io.TempDir java.nio.file.Path directory)throws Exception {
        Fixture f=new Fixture();f.child.put("id","c".repeat(32));f.child.put("nickname","联调档案（成人模拟）");
        f.session.put("assent",1);f.session.put("notice_version",4);f.session.put("created_at",MonitorService.after(-3600));
        assertEquals(true,f.turn("讲一个故事").get("record"));
        var file=directory.resolve("adult.properties");
        java.nio.file.Files.writeString(file,"childId="+"c".repeat(32)+"\ndeviceMac=30:ed:a0:2b:76:d0\nstartsAt="+java.time.Instant.now().minusSeconds(1)+"\nexpiresAt="+java.time.Instant.now().plusSeconds(3600)+"\n");
        org.springframework.test.util.ReflectionTestUtils.setField(f.service,"adultTestWindow",new AdultTestWindow(file.toString()));
        assertEquals(true,f.turn("讲一个故事").get("record"));
        assertNotNull(((Map<?,?>)f.service.runtime("30:ed:a0:2b:76:d0")).get("adultTestWindowUntil"));
        var camera=new HashMap<>(f.body("unused"));camera.put("kind","CAMERA");camera.put("version",4);
        assertEquals(true,((Map<?,?>)f.service.authorizeDevice(camera)).get("allowed"));
        camera.put("version",3);assertEquals(false,((Map<?,?>)f.service.authorizeDevice(camera)).get("allowed"));
        camera.put("version",4);f.session.put("assent",0);assertEquals(false,((Map<?,?>)f.service.authorizeDevice(camera)).get("allowed"));f.session.put("assent",1);
        f.child.put("state","PAUSED");assertEquals(false,f.turn("讲一个故事").get("record"));
        f.child.put("state","ACTIVE");f.child.put("cloud_consent",0);assertEquals(false,f.turn("讲一个故事").get("record"));
        f.child.put("cloud_consent",1);f.child.put("nickname","孩子");
        assertEquals(true,f.turn("讲一个故事").get("record"));
    }
    @Test void powerWordEndsTheSessionWithoutClaimingElectricalShutdown() {
        Fixture f=new Fixture();var r=f.turn("请关机吧");assertEquals(true,r.get("closeAfterReply"));assertEquals(true,r.get("controlReply"));
        assertTrue(r.get("forcedReply").toString().contains("待机"));assertTrue(r.get("forcedReply").toString().contains("电源开关"));
    }
    @Test void knownSparkBotBrightnessConflictNeverDispatchesAWrite() {
        Fixture f=new Fixture();f.child.put("device_board","esp-sparkbot");f.child.put("device_app_version","2.5.3");
        var result=f.turn("屏幕亮度调到20%");
        assertEquals("INFO",((Map<?,?>)result.get("deviceAction")).get("kind"));
        assertEquals(false,result.get("record"));
    }
    @Test void upgradedSparkBotDisplayDimmerCanChangeAndReadBrightnessWithoutChatEvidence() {
        Fixture f=new Fixture();f.child.put("device_board","esp-sparkbot");f.child.put("device_app_version","2.5.3");
        for(String content:List.of("屏幕亮度调到20%","屏幕亮一点","现在屏幕亮度是多少")) {
            Map<String,Object> body=new HashMap<>(f.body(content));body.put("brightnessControl","display-v1");
            var result=(Map<?,?>)f.service.turn(body);
            assertTrue(((Map<?,?>)result.get("deviceAction")).get("kind").toString().startsWith("BRIGHTNESS"));
            assertEquals(false,result.get("record"));
        }
        assertTrue(f.writes.stream().noneMatch(s->s.contains("ai_monitor_event")));
    }
    @Test void explicitChassisCommandsAreHardwareControlsWithoutObservationEvidence() {
        Fixture f=new Fixture();
        for(String content:List.of("前进","后退一下","向左转","向右转")) {
            var result=f.turn(content);
            assertEquals("CHASSIS_MOVE",((Map<?,?>)result.get("deviceAction")).get("kind"));
            assertEquals(false,result.get("record"));
            assertEquals(true,result.get("controlReply"));
        }
        assertTrue(f.writes.stream().noneMatch(s->s.contains("ai_monitor_event")));
    }
    @Test void unknownDisplayCapabilityLeavesOldSparkBotBrightnessBlocked() {
        Fixture f=new Fixture();f.child.put("device_board","esp-sparkbot");f.child.put("device_app_version","2.5.3");
        Map<String,Object> body=new HashMap<>(f.body("屏幕亮度调到20%"));body.put("brightnessControl","unverified");
        var result=(Map<?,?>)f.service.turn(body);
        assertEquals("INFO",((Map<?,?>)result.get("deviceAction")).get("kind"));
    }
}
