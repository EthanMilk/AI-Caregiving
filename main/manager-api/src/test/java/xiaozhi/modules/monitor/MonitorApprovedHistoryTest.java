package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.CountDownLatch;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Pure regression: no Spring context, database, account or device is created. */
class MonitorApprovedHistoryTest {
    private static final String OLD="a".repeat(32), NEW="b".repeat(32);
    private static Map<String,Object> pair(String id,String user,String assistant) {
        return Map.of("userId",id,"assistantId","r_"+id,"userContent",user,"assistantContent",assistant);
    }
    @Test void restoredHistoryKeepsCompleteApprovedPairsInConversationOrder() {
        var history=MonitorService.approvedModelHistory(List.of(pair(NEW,"新问题","新回答"),pair(OLD,"早前问题","早前回答")));
        assertEquals(List.of(Map.of("role","user","content","早前问题"),Map.of("role","assistant","content","早前回答"),
            Map.of("role","user","content","新问题"),Map.of("role","assistant","content","新回答")),history);
    }
    @Test void orphanOrMalformedPairCannotBecomeContext() {
        Map<String,Object> orphan=new HashMap<>(pair(OLD,"拒绝前文","拒绝回复"));orphan.put("assistantId","r_"+NEW);
        Map<String,Object> missing=new HashMap<>(pair(NEW,"正常问题","正常回复"));missing.remove("assistantContent");
        assertTrue(MonitorService.approvedModelHistory(List.of(orphan,missing,pair("not-an-event","注入","注入"),pair(OLD," ","空问题不能恢复"))).isEmpty());
    }
    @Test void contextIsBoundedToTwelveWholePairsAndTwelveHundredCharacters() {
        List<Map<String,Object>> pairs=new ArrayList<>();
        for(int n=0;n<14;n++)pairs.add(pair(String.format("%032x",n),"问".repeat(1400),"答".repeat(1500)));
        var history=MonitorService.approvedModelHistory(pairs);
        assertEquals(24,history.size());
        for(int n=0;n<history.size();n++) {
            assertEquals(n%2==0?"user":"assistant",history.get(n).get("role"));
            assertEquals(1200,history.get(n).get("content").length());
        }
        assertThrows(UnsupportedOperationException.class,()->history.add(Map.of()));
    }
    @Test void onlyExplicitApprovalGetsTheRestorableSource() {
        assertEquals("REVIEW_APPROVED",MonitorService.reviewReplySource(Map.of("reviewDecision","ALLOW")));
        for(String decision:List.of("BLOCK","CLARIFY","HELP","UNAVAILABLE")) {
            String source=MonitorService.reviewReplySource(Map.of("reviewDecision",decision));
            assertEquals("SAFETY_"+decision+"_REPLY",source);assertTrue(source.length()<32);
            assertNotEquals("REVIEW_APPROVED",source);
        }
        assertEquals("GENERATED_REPLY",MonitorService.reviewReplySource(Map.of()));
    }
    @Test void invalidReviewDecisionFailsBeforeReadingOrWritingAnyDatabase() {
        var db=mock(JdbcTemplate.class);var service=new MonitorService(db,new ObjectMapper());
        for(Object decision:List.of("allow"," ALLOW","BLOCK\nsecret",true,1)) {
            assertThrows(RuntimeException.class,()->service.reply(Map.of("reviewDecision",decision)));
        }
        Map<String,Object> nullDecision=new HashMap<>();nullDecision.put("reviewDecision",null);
        assertThrows(RuntimeException.class,()->service.reply(nullDecision));
        verifyNoInteractions(db);
    }
    @Test void aSlowOptionalHistoryReadCannotWithholdAnAlreadyAuthorizedTurn() throws Exception {
        var service=mock(MonitorService.class);
        var controller=new MonitorController(service,mock(xiaozhi.modules.device.service.DeviceDiagnosticsService.class));
        var released=new CountDownLatch(1);
        var authorized=Map.<String,Object>of("record",true,"protected",true,"eventId",NEW);
        var request=Map.<String,Object>of("eventId",NEW);
        when(service.prepareTurn(request)).thenReturn(authorized);
        when(service.view(any())).thenAnswer(invocation->invocation.getArgument(0));
        when(service.withApprovedTurnHistory(anyMap())).thenAnswer(invocation->{
            released.await();
            return Map.of("record",true,"history",List.of(pair(OLD,"早前问题","早前回答")));
        });
        try {
            var result=assertTimeoutPreemptively(Duration.ofSeconds(2),()->controller.turn(request));
            assertEquals(authorized,result.getData());
        } finally {
            released.countDown();
        }
    }
}
