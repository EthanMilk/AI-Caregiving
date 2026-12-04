package xiaozhi.modules.monitor;

import java.util.Map;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class MonitorDirectWakeTest {
    @Test void aLongRunningAuthorizedConversationStillAcceptsAnOrdinaryQuestion() {
        var fixture = new MonitorRuntimeCommandsTest.Fixture();
        fixture.child.put("sharing_version", 1);
        fixture.session.put("assent", 1);
        fixture.session.put("notice_version", 4);
        fixture.session.put("sharing_notice_version", 1);
        fixture.session.put("created_at", MonitorService.after(-3600));

        var reply = fixture.turn("树叶为什么是绿色的");

        assertEquals(true, reply.get("record"));
        assertEquals("树叶为什么是绿色的", reply.get("inputText"));
        assertFalse(reply.containsKey("rest"));
        assertTrue(fixture.writes.stream().anyMatch(sql -> sql.contains("INSERT INTO ai_monitor_event")));
    }

    @Test void wakeOpensListeningWithoutNewSubtitleOrObservationEvidence() {
        var policy=MonitorService.quietWake(Map.of("id","child","policy_version",6));
        assertEquals(true,policy.get("wakeListening"));
        assertEquals(true,policy.get("silent"));
        assertEquals(false,policy.get("record"));
        assertEquals("",policy.get("forcedReply"));
        assertFalse(policy.containsKey("displayNotice"));
        assertFalse(policy.containsKey("eventId"));
        assertFalse(policy.containsKey("childAssent"));
        assertEquals("child",policy.get("childId"));
        assertEquals(6,policy.get("version"));
    }
}
