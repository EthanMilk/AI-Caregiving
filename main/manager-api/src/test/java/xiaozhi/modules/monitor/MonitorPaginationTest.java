package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.modules.security.user.SecurityUser;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

class MonitorPaginationTest {
    @Test void pageBoundsHandleEmptyAndDeletedLastPages() {
        assertEquals(1,MonitorService.pageNumber(8,5,0));
        assertEquals(9,MonitorService.pageNumber(99,5,41));
        assertEquals(42,MonitorService.pageNumber(42,1,50));
        assertThrows(RuntimeException.class,()->MonitorService.pageNumber(0,5,10));
        assertThrows(RuntimeException.class,()->MonitorService.pageNumber(1,41,100));
    }
    @Test void historyReadsRejectForeignFamilyBeforeCountingAnything() {
        var db=mock(JdbcTemplate.class); var service=new MonitorService(db,new ObjectMapper());
        try(var security=mockStatic(SecurityUser.class)) {
            security.when(SecurityUser::getUserId).thenReturn(7L);
            when(db.queryForList(contains("FROM ai_monitor_child"),eq("child"))).thenReturn(List.of(Map.of("family_id","foreign")));
            assertThrows(RuntimeException.class,()->service.reports("child",1,1,null));
            assertThrows(RuntimeException.class,()->service.sessions("child",1,5));
            verify(db,never()).queryForObject(anyString(),eq(Long.class),any(Object[].class));
        }
    }
    @Test void sessionsCanPageBeyondTheOldFortyRowLimit() {
        var db=mock(JdbcTemplate.class); var service=spy(new MonitorService(db,new ObjectMapper()));
        doReturn(Map.of()).when(service).child("child",false);
        when(db.queryForObject(anyString(),eq(Long.class),eq("child"))).thenReturn(50L);
        when(db.queryForList(contains("LIMIT ? OFFSET ?"),eq("child"),eq(5),eq(40L))).thenReturn(List.of(Map.of("id","session41")));
        var page=(Map<?,?>)service.sessions("child",9,5);
        assertEquals(50L,page.get("total")); assertEquals(9,page.get("page"));
        assertEquals("session41",((Map<?,?>)((List<?>)page.get("list")).get(0)).get("id"));
    }
    @Test void anchorKeepsCurrentReportWhenNewReportsArrive() {
        var db=mock(JdbcTemplate.class); var service=spy(new MonitorService(db,new ObjectMapper()));
        doReturn(Map.of()).when(service).child("child",false);
        var created=MonitorService.now();
        doReturn(Map.of("id","report","created_at",created)).when(service).one(startsWith("SELECT r.id,r.created_at"),eq("child"),eq("report"));
        when(db.queryForObject(anyString(),eq(Long.class),eq("child"))).thenReturn(4L);
        when(db.queryForObject(anyString(),eq(Long.class),eq("child"),eq(created),eq(created),eq("report"))).thenReturn(2L);
        var page=(Map<?,?>)service.reports("child",1,1,"report");
        assertEquals(3,page.get("page"));
        verify(db).queryForList(contains("LIMIT ? OFFSET ?"),eq("child"),eq(1),eq(2L));
    }
    @Test void readOnlyUserCannotRegenerateReports() {
        var db=mock(JdbcTemplate.class); var service=new MonitorService(db,new ObjectMapper());
        try(var security=mockStatic(SecurityUser.class)) {
            security.when(SecurityUser::getUserId).thenReturn(7L);
            when(db.queryForList(contains("FROM ai_monitor_child"),eq("child"))).thenReturn(List.of(Map.of("family_id","family")));
            when(db.queryForList(contains("FROM ai_monitor_member"),eq("family"),eq(7L))).thenReturn(List.of(Map.of("role","VIEWER")));
            assertThrows(RuntimeException.class,()->service.requestReport("child","session"));
            verify(db,never()).update(anyString(),any(Object[].class));
        }
    }
    @Test void paginatedReportsRedactEveryDetailedFieldForOtherSafetyContacts() {
        var db=mock(JdbcTemplate.class); var service=spy(new MonitorService(db,new ObjectMapper()));
        doReturn(Map.of()).when(service).child("child",false);
        when(db.queryForObject(anyString(),eq(Long.class),eq("child"))).thenReturn(1L);
        var report=new LinkedHashMap<String,Object>(Map.of("id","report","session_id","session","body_json","{\"schemaVersion\":2,\"observations\":[],\"parentActions\":[{\"sampleWords\":\"private details\"}],\"reviewPlan\":{\"timeframe\":\"private review\"}}"));
        when(db.queryForList(contains("LIMIT ? OFFSET ?"),eq("child"),eq(1),eq(0L))).thenReturn(List.of(report));
        when(db.queryForList(contains("FROM ai_monitor_alert"),eq("session"),eq(7L))).thenReturn(List.of(Map.of("id","alert")));
        try(var security=mockStatic(SecurityUser.class)) {
            security.when(SecurityUser::getUserId).thenReturn(7L);
            var page=(Map<?,?>)service.reports("child",1,1,null);
            var body=(Map<?,?>)((Map<?,?>)((List<?>)page.get("list")).get(0)).get("body");
            assertEquals(true,body.get("restricted"));
            assertFalse(body.containsKey("parentActions")); assertFalse(body.containsKey("reviewPlan"));
            assertFalse(report.containsKey("body_json"));
        }
    }
}
