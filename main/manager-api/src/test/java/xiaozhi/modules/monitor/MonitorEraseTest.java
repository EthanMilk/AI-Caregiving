package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.*;
import org.mockito.MockedStatic;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.modules.security.user.SecurityUser;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class MonitorEraseTest {
    JdbcTemplate db;MonitorService service;MockedStatic<SecurityUser> security;
    @BeforeEach void setup(){
        db=mock(JdbcTemplate.class);service=new MonitorService(db,new ObjectMapper());
        security=mockStatic(SecurityUser.class);security.when(SecurityUser::getUserId).thenReturn(7L);
        when(db.queryForList(contains("FROM ai_monitor_child"),eq("child"))).thenReturn(List.of(Map.of("family_id","family")));
        when(db.queryForList(contains("FROM ai_monitor_member"),eq("family"),eq(7L))).thenReturn(List.of(Map.of("role","OWNER")));
    }
    @AfterEach void close(){security.close();}
    @Test void observationCleanupKeepsAllIndependentLearningData(){
        service.erase("child",false);
        verify(db).update("DELETE FROM ai_monitor_session WHERE child_id=?","child");
        verify(db,never()).update(contains("ai_edu_"),eq("child"));
    }
    @Test void deletingTheWholeProfileAlsoErasesOfflineLearningViewsAndGrants(){
        service.erase("child",true);
        verify(db).update("DELETE FROM ai_edu_offline_view WHERE child_id=?","child");
        verify(db).update("DELETE FROM ai_edu_offline_pack WHERE child_id=?","child");
        verify(db).update("DELETE FROM ai_edu_profile WHERE child_id=?","child");
    }
}
