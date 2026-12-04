package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.modules.security.user.SecurityUser;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

class MonitorAccessTest {
    @Test void crossFamilyAccessDeniedEvenForAnAuthenticatedAccount() {
        JdbcTemplate db = mock(JdbcTemplate.class);
        MonitorService service = new MonitorService(db, new ObjectMapper());
        try (var security = mockStatic(SecurityUser.class)) {
            security.when(SecurityUser::getUserId).thenReturn(7L);
            when(db.queryForList(anyString(), eq("foreign-family"), eq(7L))).thenReturn(List.of());
            assertThrows(RuntimeException.class, () -> service.member("foreign-family",false));
        }
    }
    @Test void readOnlyMembershipCannotPublishOrChangeConsent() {
        JdbcTemplate db = mock(JdbcTemplate.class);
        MonitorService service = new MonitorService(db, new ObjectMapper());
        try (var security = mockStatic(SecurityUser.class)) {
            security.when(SecurityUser::getUserId).thenReturn(7L);
            when(db.queryForList(anyString(), eq("family"), eq(7L))).thenReturn(List.of(Map.of("role","VIEWER")));
            assertEquals("VIEWER", service.member("family",false));
            assertThrows(RuntimeException.class, () -> service.member("family",true));
        }
    }
    @Test void largeAccountIdsRemainExactInBrowserResponses() {
        MonitorService service = new MonitorService(mock(JdbcTemplate.class), new ObjectMapper());
        var value = (Map<?,?>) service.view(Map.of("user_id",2114768045384908802L,"policy_version",3));
        assertEquals("2114768045384908802",value.get("userId"));
        assertEquals(3,value.get("policyVersion"));
    }
    @Test void familyDiagnosticsStillRequiresMembershipAndMatchingBoundDevice() {
        JdbcTemplate db=mock(JdbcTemplate.class);
        MonitorService service=new MonitorService(db,new ObjectMapper());
        when(db.queryForList(contains("ai_monitor_child"),eq("child"))).thenReturn(List.of(Map.of("family_id","family","agent_id","agent")));
        try(var security=mockStatic(SecurityUser.class)) {
            security.when(SecurityUser::getUserId).thenReturn(7L);
            assertThrows(RuntimeException.class,()->service.checkDeviceDiagnosticsAccess("child","30:ed:a0:2b:76:d0"));
            when(db.queryForList(contains("ai_monitor_member"),eq("family"),eq(7L))).thenReturn(List.of(Map.of("role","VIEWER")));
            assertThrows(RuntimeException.class,()->service.checkDeviceDiagnosticsAccess("child","30:ed:a0:2b:76:d0"));
            when(db.queryForList(contains("ai_device"),eq("agent"),eq("30:ed:a0:2b:76:d0"))).thenReturn(List.of(Map.of("id","device")));
            assertDoesNotThrow(()->service.checkDeviceDiagnosticsAccess("child","30:ed:a0:2b:76:d0"));
        }
    }
}
