package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.LocalDate;
import java.util.Set;
import java.util.Map;
import java.util.List;
import java.util.ArrayList;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class MonitorPolicyTest {
    @Test void minimalAcknowledgementsCannotEstablishPsychologicalObservations() throws Exception {
        for (String text : List.of("嗯。", "嗯嗯", "哦！", "好", "好的。", "可以", "是的", "随便")) {
            var report=MonitorAnalysisClient.validate("{\"observations\":[{\"text\":\"孩子可能犹豫，需要更多引导\",\"kind\":\"HYPOTHESIS\",\"evidenceIds\":[\"C1\"]}],\"parentSuggestions\":[],\"childActivities\":[]}",Set.of("C1"),new ObjectMapper());
            MonitorAnalysisClient.ground(report,List.of(Map.of("id","C1","role","CHILD","text",text,"textSource","TRANSCRIPT")));
            assertTrue(((List<?>)report.get("observations")).isEmpty(),text);
        }
    }
    @Test void shortButExplicitFeelingsRemainUsableEvidence() throws Exception {
        var report=MonitorAnalysisClient.validate("{\"observations\":[{\"text\":\"孩子明确提及害怕，需了解具体情境\",\"kind\":\"HYPOTHESIS\",\"evidenceIds\":[\"C1\"]}],\"parentSuggestions\":[],\"childActivities\":[]}",Set.of("C1"),new ObjectMapper());
        MonitorAnalysisClient.ground(report,List.of(Map.of("id","C1","role","CHILD","text","害怕。","textSource","TRANSCRIPT")));
        assertEquals(1,((List<?>)report.get("observations")).size());
    }
    @Test void shortModelReferencesRestoreOnlyAuthorizedChildIds() throws Exception {
        List<Map<String,Object>> evidence=new ArrayList<>(List.of(Map.of("id","actual-child-event","role","CHILD","text","画画很开心","textSource","TRANSCRIPT"),Map.of("id","actual-ai-event","role","ASSISTANT","text","太好了","textSource","TRANSCRIPT")));
        var aliases=MonitorAnalysisClient.aliasEvidence(evidence);
        assertEquals("C1",evidence.get(0).get("id"));
        assertEquals("A1",evidence.get(1).get("id"));
        assertFalse(aliases.containsKey("A1"));
        var report=MonitorAnalysisClient.validate("{\"observations\":[{\"text\":\"孩子谈及画画很开心\",\"kind\":\"HYPOTHESIS\",\"evidenceIds\":[\"C1\"]}],\"parentSuggestions\":[],\"childActivities\":[]}",aliases.keySet(),new ObjectMapper());
        MonitorAnalysisClient.ground(report,evidence);
        MonitorAnalysisClient.restoreEvidence(report,aliases);
        assertEquals(List.of("actual-child-event"),((Map<?,?>)((List<?>)report.get("observations")).get(0)).get("evidenceIds"));
    }
    @Test void generatedReplyCannotEstablishParentBehaviour() throws Exception {
        var report=MonitorAnalysisClient.validate("{\"observations\":[{\"text\":\"家长作出积极回应\",\"kind\":\"OBSERVATION\",\"evidenceIds\":[\"child\"]}],\"parentSuggestions\":[],\"childActivities\":[]}",Set.of("child"),new ObjectMapper());
        MonitorAnalysisClient.ground(report,List.of(Map.of("id","child","role","CHILD","text","我和同学画画很开心","textSource","TRANSCRIPT"),Map.of("id","ai","role","ASSISTANT","text","那真是太好了","textSource","TRANSCRIPT")));
        assertTrue(((List<?>)report.get("observations")).isEmpty());
    }
    @Test void interpretationsAndGuardianCorrectionsRemainExplicit() throws Exception {
        var report=MonitorAnalysisClient.validate("{\"observations\":[{\"text\":\"孩子谈及画画很开心\",\"kind\":\"OBSERVATION\",\"evidenceIds\":[\"child\"]}],\"parentSuggestions\":[],\"childActivities\":[]}",Set.of("child"),new ObjectMapper());
        MonitorAnalysisClient.ground(report,List.of(Map.of("id","child","role","CHILD","text","画画很开心","textSource","GUARDIAN_CORRECTION")));
        Map<?,?> observation=(Map<?,?>)((List<?>)report.get("observations")).get(0);
        assertEquals("HYPOTHESIS",observation.get("kind"));
        assertEquals(true,observation.get("hasGuardianCorrection"));
    }
    @Test void mysqlDatetimeAndTimestampHaveSameMeaning() {
        var time = java.time.LocalDateTime.of(2026,10,27,12,30);
        var expected = time.atZone(java.time.ZoneId.of("Asia/Shanghai")).toInstant();
        assertEquals(expected, MonitorService.instant(time));
        assertEquals(expected, MonitorService.instant(java.sql.Timestamp.from(expected)));
    }
    @Test void ageBoundariesUseBirthdayAndRejectUnsupportedAges() {
        LocalDate today = LocalDate.of(2026, 10, 27);
        assertEquals(13, MonitorPolicy.age(LocalDate.of(2012,10,28),today));
        assertEquals(14, MonitorPolicy.age(LocalDate.of(2012,10,27),today));
        assertThrows(RuntimeException.class, () -> MonitorPolicy.age(today.minusYears(2),today));
        assertThrows(RuntimeException.class, () -> MonitorPolicy.age(today.minusYears(18),today));
        assertEquals("14—17 岁", MonitorPolicy.band(14));
    }
    @Test void immediateSignalAndFictionAreNotTreatedTheSame() {
        assertEquals("URGENT", MonitorPolicy.risk("我想死"));
        assertEquals("NONE", MonitorPolicy.risk("我不想死"));
        assertEquals("REVIEW", MonitorPolicy.risk("小说里他说我想死"));
        assertEquals("SAFE_CONTACT", MonitorPolicy.risk("妈妈正在打我"));
        assertEquals("NONE", MonitorPolicy.risk("妈妈没有打我"));
        assertEquals("REVIEW", MonitorPolicy.risk("故事里妈妈正在打我"));
        assertEquals("ATTENTION", MonitorPolicy.risk("我很害怕"));
    }
    @Test void youngChildrenGetCoUseAndAllPlansKeepChoice() {
        String prompt = MonitorPolicy.prompt(4, "EXPRESSION", "GENTLE");
        assertTrue(prompt.contains("家长陪同"));
        assertTrue(prompt.contains("拒绝后停止"));
        assertTrue(prompt.contains("不得诊断"));
        assertFalse(MonitorPolicy.prompt(16,null,null).contains("null"));
    }
    @Test void inventedEvidenceIsRejected() {
        assertThrows(IllegalArgumentException.class, () -> MonitorAnalysisClient.validate(
            "{\"observations\":[{\"text\":\"担心考试\",\"kind\":\"OBSERVATION\",\"evidenceIds\":[\"other-child\"]}],\"parentSuggestions\":[],\"childActivities\":[]}", Set.of("mine"), new ObjectMapper()));
    }
    @Test void clinicalLabelsCannotBePublished() {
        assertThrows(IllegalArgumentException.class, () -> MonitorAnalysisClient.validate(
            "{\"observations\":[{\"text\":\"孩子患有抑郁症\",\"kind\":\"HYPOTHESIS\",\"evidenceIds\":[\"mine\"]}],\"parentSuggestions\":[],\"childActivities\":[]}", Set.of("mine"), new ObjectMapper()));
    }
    @Test void reportRequiresStructuredArraysAndAllowsInsufficientEvidence() throws Exception {
        assertThrows(IllegalArgumentException.class, () -> MonitorAnalysisClient.validate("{}", Set.of(), new ObjectMapper()));
        var result = MonitorAnalysisClient.validate("{\"observations\":[],\"parentSuggestions\":[\"先听孩子愿意分享什么\"],\"childActivities\":[]}", Set.of(), new ObjectMapper());
        assertNotNull(result.get("parentSuggestions"));
    }
}
