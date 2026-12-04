package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.*;
import org.mockito.MockedStatic;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.modules.security.user.SecurityUser;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

class MonitorMessagesTest {
    JdbcTemplate db;
    MonitorService service;
    MockedStatic<SecurityUser> security;

    @BeforeEach void setup() {
        db=mock(JdbcTemplate.class);service=new MonitorService(db,new ObjectMapper());
        security=mockStatic(SecurityUser.class);security.when(SecurityUser::getUserId).thenReturn(7L);
        when(db.queryForList(contains("FROM ai_monitor_child"),eq("child"))).thenReturn(List.of(Map.of("family_id","family","share_evidence",1)));
        when(db.queryForList(contains("FROM ai_monitor_member"),eq("family"),eq(7L))).thenReturn(List.of(Map.of("role","GUARDIAN")));
        when(db.queryForList(startsWith("SELECT id FROM ai_monitor_session"),eq("session"),eq("child"))).thenReturn(List.of(Map.of("id","session")));
        when(db.queryForObject(anyString(),eq(Long.class),eq("child"),eq("session"))).thenReturn(245L);
    }
    @AfterEach void close() { security.close(); }

    @Test void canReadMessagesBeyondTheFormerTwoHundredRowCutoff() {
        Map<String,Object> event=Map.of("id","event201","role","CHILD","content","原有识别文字","correction","监护人修订","excluded",1,"source","DEVICE_CONFIRMED");
        when(db.queryForList(contains("ORDER BY created_at,id LIMIT ? OFFSET ?"),eq("child"),eq("session"),eq(20),eq(200L))).thenReturn(List.of(event));
        var page=(Map<?,?>)service.messages("child","session",11,20,null);
        assertEquals(245L,page.get("total"));assertEquals(11,page.get("page"));assertEquals(20,page.get("limit"));
        assertEquals(event,((List<?>)page.get("list")).get(0));
        verify(db).update(contains("INSERT INTO ai_monitor_audit"),anyString(),eq("family"),eq(7L),eq("CHAT_VIEWED"),eq("session"));
    }
    @Test void locatesAQuotedMessageOnItsActualPageIncludingEqualTimestamps() {
        var timestamp=MonitorService.now();
        when(db.queryForList(startsWith("SELECT id,created_at FROM ai_monitor_event"),eq("child"),eq("session"),eq("quote211"))).thenReturn(List.of(Map.of("id","quote211","created_at",timestamp)));
        when(db.queryForObject(contains("AND id<?"),eq(Long.class),eq("child"),eq("session"),eq(timestamp),eq(timestamp),eq("quote211"))).thenReturn(210L);
        var page=(Map<?,?>)service.messages("child","session",1,20,"quote211");
        assertEquals(11,page.get("page"));
        verify(db).queryForList(contains("ORDER BY created_at,id LIMIT ? OFFSET ?"),eq("child"),eq("session"),eq(20),eq(200L));
    }
    @Test void missingOrForeignQuotesNeverSelectAnUnrelatedMessage() {
        assertThrows(RuntimeException.class,()->service.messages("child","session",1,20,"foreign-event"));
        verify(db,never()).queryForList(contains("LIMIT ? OFFSET ?"),any(Object[].class));
    }
    @Test void lastPageIsClampedAfterRecordsExpire() {
        when(db.queryForObject(anyString(),eq(Long.class),eq("child"),eq("session"))).thenReturn(221L);
        var page=(Map<?,?>)service.messages("child","session",99,20,null);
        assertEquals(12,page.get("page"));
        verify(db).queryForList(contains("LIMIT ? OFFSET ?"),eq("child"),eq("session"),eq(20),eq(220L));
    }
    @Test void invalidPaginationIsRejectedBeforeReadingEvents() {
        assertThrows(RuntimeException.class,()->service.messages("child","session",0,20,null));
        assertThrows(RuntimeException.class,()->service.messages("child","session",1,41,null));
        verify(db,never()).queryForObject(anyString(),eq(Long.class),any(Object[].class));
    }
    @Test void summaryOnlyMembersCannotReadChatEvenWhenOriginalSharingIsEnabled() {
        when(db.queryForList(contains("FROM ai_monitor_member"),eq("family"),eq(7L))).thenReturn(List.of(Map.of("role","VIEWER")));
        assertThrows(RuntimeException.class,()->service.messages("child","session",1,20,null));
        verify(db,never()).queryForObject(anyString(),eq(Long.class),any(Object[].class));
    }
    @Test void originalSharingConsentIsRequiredForBothEndpoints() {
        when(db.queryForList(contains("FROM ai_monitor_child"),eq("child"))).thenReturn(List.of(Map.of("family_id","family","share_evidence",0)));
        assertThrows(RuntimeException.class,()->service.messages("child","session",1,20,null));
        assertThrows(RuntimeException.class,()->service.evidence("child","session"));
    }
    @Test void sessionMustBelongToTheAuthorizedChild() {
        when(db.queryForList(startsWith("SELECT id FROM ai_monitor_session"),eq("session"),eq("child"))).thenReturn(List.of());
        assertThrows(RuntimeException.class,()->service.messages("child","session",1,20,null));
        verify(db,never()).queryForObject(anyString(),eq(Long.class),any(Object[].class));
    }
    @Test void safetyContactRestrictionsApplyToEveryMessagePage() {
        when(db.queryForList(contains("FROM ai_monitor_alert"),eq("session"),eq(7L))).thenReturn(List.of(Map.of("id","restricted")));
        assertThrows(RuntimeException.class,()->service.messages("child","session",2,20,null));
        assertThrows(RuntimeException.class,()->service.evidence("child","session"));
        verify(db,never()).queryForObject(anyString(),eq(Long.class),any(Object[].class));
    }
    @Test void anUnrelatedFamilyCannotCountOrReadMessages() {
        when(db.queryForList(contains("FROM ai_monitor_member"),eq("family"),eq(7L))).thenReturn(List.of());
        assertThrows(RuntimeException.class,()->service.messages("child","session",1,20,null));
        verify(db,never()).queryForObject(anyString(),eq(Long.class),any(Object[].class));
    }
}
