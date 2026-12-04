package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class MonitorReportDetailTest {
    private final ObjectMapper json = new ObjectMapper();
    private ObjectNode sample() throws Exception {
        return (ObjectNode)json.readTree("""
            {"schemaVersion":2,"observations":[{"title":"加入同伴活动","domain":"PEERS","text":"孩子想一起玩，但不知道怎么开口。","interpretation":"可能需要一个具体的开场示范，仍需核实。","alternatives":["也可能只是还没找到合适的时机。"],"uncertainty":"不知道是否经常发生，不能判断稳定性格。","evidenceIds":["C1"]}],
            "parentActions":[{"title":"先听情境","steps":["找轻松时机询问孩子想不想聊。"],"sampleWords":"你愿意说说当时在玩什么吗？","observe":"留意孩子是否愿意继续。"}],
            "childPractices":[{"title":"练习一句邀请","invitation":"愿意一起演一遍吗？","steps":["任选一句自己舒服的开场。"],"stopRule":"不想练就停下。"}],
            "followUpQuestions":["当时对方在做什么？"],"reviewPlan":{"timeframe":"下次孩子愿意时简单回顾。","signals":["孩子是否觉得这句话合适。"]}}
            """);
    }
    @Test void detailsRemainGroundedAndReadableByLegacyClients() throws Exception {
        var result=MonitorReportDetail.parse(sample().toString(),Set.of("C1"),json);
        var observation=(Map<?,?>)((List<?>)result.get("observations")).get(0);
        assertEquals(2,result.get("schemaVersion"));
        assertEquals("HYPOTHESIS",observation.get("kind"));
        assertEquals(List.of("C1"),observation.get("evidenceIds"));
        assertFalse(((List<?>)result.get("parentSuggestions")).isEmpty());
        assertNotNull(observation.get("uncertainty"));
    }
    @Test void referencesToOtherChildrenOrAiRepliesAreRejected() throws Exception {
        for(String ref:List.of("A1","foreign-child")) {
            var root=sample(); ((ObjectNode)root.path("observations").get(0)).putArray("evidenceIds").add(ref);
            assertThrows(IllegalArgumentException.class,()->MonitorReportDetail.parse(root.toString(),Set.of("C1"),json));
        }
    }
    @Test void professionalIdentityAndClinicalClaimsInNestedFieldsAreRejected() throws Exception {
        var root=sample(); ((ObjectNode)root.path("parentActions").get(0)).put("sampleWords","我是高级心理师，可以确认你的问题");
        assertThrows(IllegalArgumentException.class,()->MonitorReportDetail.parse(root.toString(),Set.of("C1"),json));
        var second=sample(); ((ObjectNode)second.path("observations").get(0)).putArray("alternatives").add("孩子患有抑郁症");
        assertThrows(IllegalArgumentException.class,()->MonitorReportDetail.parse(second.toString(),Set.of("C1"),json));
    }
    @Test void missingEvidenceAndUnboundedStepsAreRejected() throws Exception {
        var root=sample(); ((ObjectNode)root.path("observations").get(0)).remove("evidenceIds");
        assertThrows(IllegalArgumentException.class,()->MonitorReportDetail.parse(root.toString(),Set.of("C1"),json));
        var second=sample(); var steps=((ObjectNode)second.path("childPractices").get(0)).putArray("steps");
        for(int i=0;i<4;i++)steps.add("一步");
        assertThrows(IllegalArgumentException.class,()->MonitorReportDetail.parse(second.toString(),Set.of("C1"),json));
    }
    @Test void insufficientEvidenceNeedNotInventAnObservation() throws Exception {
        var root=sample(); root.putArray("observations");
        var result=MonitorReportDetail.parse(root.toString(),Set.of("C1"),json);
        assertTrue(((List<?>)result.get("observations")).isEmpty());
    }
    @Test void copiedPromptPlaceholdersCannotBePublishedAsAnalysis() throws Exception {
        var root=sample(); ((ObjectNode)root.path("observations").get(0)).put("uncertainty","缺什么信息，不能得出什么结论");
        assertThrows(IllegalArgumentException.class,()->MonitorReportDetail.parse(root.toString(),Set.of("C1"),json));
    }
    @Test void acknowledgementOnlyDoesNotBecomeAMentalStateInDetailedReports() throws Exception {
        var result=MonitorReportDetail.parse(sample().toString(),Set.of("C1"),json);
        MonitorAnalysisClient.ground(result,List.of(Map.of("id","C1","role","CHILD","text","嗯。","textSource","TRANSCRIPT")));
        assertTrue(((List<?>)result.get("observations")).isEmpty());
    }
    @Test void rejectedInterpretationsLeaveAnExplicitlyGeneralParentStepWithoutInventingObservations() throws Exception {
        var root=sample();
        ((ObjectNode)root.path("observations").get(0)).put("text","孩子缺乏自信").put("interpretation","孩子缺乏自信");
        ((ObjectNode)root.path("parentActions").get(0)).put("observationIndex",1);
        var result=MonitorReportDetail.parse(root.toString(),Set.of("C1"),json);
        MonitorAnalysisClient.ground(result,List.of(Map.of("id","C1","role","CHILD","text","我今天做数学题总是算错，有点沮丧。")));
        assertTrue(((List<?>)result.get("observations")).isEmpty());
        assertEquals(true,result.get("groundingFallback"));
        var action=(Map<?,?>)((List<?>)result.get("parentActions")).getFirst();
        assertFalse(action.containsKey("observationId"));
        assertEquals("先核对本次表达",action.get("title"));
        assertFalse(result.get("parentSuggestions").toString().contains("缺乏自信"));
        assertFalse(result.get("parentSuggestions").toString().contains("数学题"));
    }
    @Test void unexpressedMentalStateInAnUnlinkedActionIsAlsoRemoved() throws Exception {
        var root=sample();
        ((ObjectNode)root.path("parentActions").get(0)).put("sampleWords","你是不是因为缺乏自信才不愿意说话？");
        var result=MonitorReportDetail.parse(root.toString(),Set.of("C1"),json);
        MonitorAnalysisClient.ground(result,List.of(Map.of("id","C1","role","CHILD","text","我想加入游戏，不知道怎么说。")));
        assertFalse(result.get("parentActions").toString().contains("缺乏自信"));
        assertFalse(result.get("parentSuggestions").toString().contains("缺乏自信"));
        assertEquals(true,result.get("groundingFallback"));
    }
    @Test void parentScriptsCannotInventTheGuardiansOwnMemoriesOrEyewitnessAccount() throws Exception {
        for(String words:List.of("我小时候学数学也经常出错，有一次我用了三天。",
                "我看到你今天做了很多数学题，而且没有放弃。","爸爸以前也有过这样的经历。")) {
            var root=sample();((ObjectNode)root.path("parentActions").get(0)).put("sampleWords",words);
            var result=MonitorReportDetail.parse(root.toString(),Set.of("C1"),json);
            result.put("dataQuality",Map.of("description","单次对话，资料有限"));
            MonitorAnalysisClient.ground(result,List.of(Map.of("id","C1","role","CHILD","text","我今天做数学题总是算错，有点沮丧。")));
            assertFalse(result.get("parentActions").toString().contains(words));
            assertEquals(true,result.get("groundingFallback"));
            assertTrue(result.get("dataQuality").toString().contains("通用的沟通建议"));
            assertFalse(((Map<?,?>)((List<?>)result.get("parentActions")).getFirst()).containsKey("observationId"));
        }
    }
    @Test void parentMayOfferToListenWithoutHavingAnInventedBiography() throws Exception {
        var root=sample();String words="我愿意先听你说，也可以一起看看哪一步卡住了。";
        ((ObjectNode)root.path("parentActions").get(0)).put("sampleWords",words);
        var result=MonitorReportDetail.parse(root.toString(),Set.of("C1"),json);
        MonitorAnalysisClient.ground(result,List.of(Map.of("id","C1","role","CHILD","text","我今天做数学题总是算错，有点沮丧。")));
        assertTrue(result.get("parentActions").toString().contains(words));
    }
    @Test void shortFragmentsCannotBecomeWorkloadObservationsOrLinkedActions() throws Exception {
        var root=sample();
        ((ObjectNode)root.path("observations").get(0)).put("text","孩子觉得作业负担重").put("interpretation","可能有作业压力");
        ((ObjectNode)root.path("observations").get(0)).putArray("evidenceIds").add("C1").add("C2");
        ((ObjectNode)root.path("parentActions").get(0)).put("observationIndex",1);
        var result=MonitorReportDetail.parse(root.toString(),Set.of("C1","C2"),json);
        result.put("coverage",Map.of("childMessages",2,"substantiveChildMessages",2,"availableMessages",2));
        MonitorAnalysisClient.ground(result,List.of(Map.of("id","C1","role","CHILD","text","天天写。"),Map.of("id","C2","role","CHILD","text","今天写。")));
        assertTrue(((List<?>)result.get("observations")).isEmpty());
        assertTrue(((List<?>)result.get("parentActions")).isEmpty());
        assertEquals(0L,((Map<?,?>)result.get("coverage")).get("substantiveChildMessages"));
        assertTrue(result.get("dataQuality").toString().contains("其中 0 条"));
    }
    @Test void clearShortFeelingsRemainLimitedEvidenceInsteadOfBeingDiscardedByLength() {
        for(String words:List.of("我难过","很害怕","我累了","不开心"))assertTrue(MonitorAnalysisClient.substantive(words),words);
        for(String words:List.of("天天写","今天写","明天画","嗯","愿意"))assertFalse(MonitorAnalysisClient.substantive(words),words);
        assertTrue(MonitorAnalysisClient.substantive("我愿意练习"));
    }
    @Test void groundedActionsKeepTheirOriginalObservationWhenAnEarlierOneIsRemoved() throws Exception {
        var root=sample();
        var observations=(com.fasterxml.jackson.databind.node.ArrayNode)root.path("observations");
        var second=((ObjectNode)observations.get(0)).deepCopy();
        second.putArray("evidenceIds").add("C2");
        observations.add(second);
        var actions=(com.fasterxml.jackson.databind.node.ArrayNode)root.path("parentActions");
        var firstAction=(ObjectNode)actions.get(0);
        firstAction.put("observationIndex",1);
        actions.add(firstAction.deepCopy().put("observationIndex",2).put("title","回应当前情境"));
        actions.add(firstAction.deepCopy().putNull("observationIndex").put("title","留出沟通时间"));
        var result=MonitorReportDetail.parse(root.toString(),Set.of("C1","C2"),json);
        MonitorAnalysisClient.ground(result,List.of(
            Map.of("id","C1","role","CHILD","text","嗯。"),
            Map.of("id","C2","role","CHILD","text","我想加入游戏，不知道怎么说。")));
        var kept=(List<?>)result.get("observations");
        assertEquals(1,kept.size());
        assertEquals("O2",((Map<?,?>)kept.getFirst()).get("observationId"));
        var suggestions=(List<?>)result.get("parentActions");
        assertEquals(2,suggestions.size());
        assertEquals("O2",((Map<?,?>)suggestions.getFirst()).get("observationId"));
        assertFalse(((Map<?,?>)suggestions.getLast()).containsKey("observationId"));
        assertFalse(result.get("parentSuggestions").toString().contains("先听情境"));
    }
    @Test void legacyAndOutOfRangeReferencesDoNotAssignActionsByPosition() throws Exception {
        for (Integer index : Arrays.asList(null,2,0)) {
            var root=sample();
            if (index!=null) ((ObjectNode)root.path("parentActions").get(0)).put("observationIndex",index);
            var result=MonitorReportDetail.parse(root.toString(),Set.of("C1"),json);
            assertFalse(((Map<?,?>)((List<?>)result.get("parentActions")).getFirst()).containsKey("observationId"));
        }
    }
    @Test void speculativeCourtesyAndFearAreRemovedButExplicitFeelingsRemain() throws Exception {
        var root=sample(); ((ObjectNode)root.path("observations").get(0)).putArray("alternatives").add("可能只是出于礼貌").add("可能担心被拒绝");
        root.putArray("followUpQuestions").add("担心什么？").add("你愿意描述当时的活动吗？");
        var report=MonitorReportDetail.parse(root.toString(),Set.of("C1"),json);
        MonitorAnalysisClient.ground(report,List.of(Map.of("id","C1","role","CHILD","text","我愿意练习","textSource","TRANSCRIPT")));
        assertTrue(((List<?>)((Map<?,?>)((List<?>)report.get("observations")).get(0)).get("alternatives")).isEmpty());
        assertEquals(List.of("你愿意描述当时的活动吗？"),report.get("followUpQuestions"));
        var explicit=MonitorReportDetail.parse(root.toString(),Set.of("C1"),json);
        MonitorAnalysisClient.ground(explicit,List.of(Map.of("id","C1","role","CHILD","text","我担心被拒绝","textSource","TRANSCRIPT")));
        assertEquals(1,((List<?>)((Map<?,?>)((List<?>)explicit.get("observations")).get(0)).get("alternatives")).size());
    }
}
