package xiaozhi.modules.pet;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.LocalDate;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import xiaozhi.modules.education.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** No database: a setting after a question must never become a quiz answer. */
class PetCommandRoutingTest {
    @Test void anOpenFeedingQuestionDoesNotConsumeAnEllipticalVolumeCommand() {
        var db=mock(JdbcTemplate.class);
        var ai=mock(EducationAi.class);
        String child="c".repeat(32), challenge="d".repeat(32);
        var writes=new ArrayList<String>();
        doAnswer(invocation->{writes.add(invocation.getArgument(0));return 1;})
            .when(db).update(anyString(),any(Object[].class));
        var service=new PetService(db,new ObjectMapper(),mock(EducationCatalog.class),ai,mock(PlatformTransactionManager.class)) {
            @Override Map<String,Object> one(String sql,Object... args) {
                if(sql.startsWith("SELECT c.* FROM ai_monitor_child c JOIN ai_device")
                        || sql.equals("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE"))
                    return new HashMap<>(Map.of("id",child,"state","EDUCATION_ONLY","policy_version",1,
                                  "birth_date",LocalDate.now().minusYears(11)));
                if(sql.startsWith("SELECT id FROM ai_monitor_child")) return Map.of("id",child);
                if(sql.startsWith("SELECT revision,enabled,cloud_consent FROM ai_edu_profile"))
                    return Map.of("revision",1,"enabled",1,"cloud_consent",1);
                if(sql.startsWith("SELECT used_seconds FROM ai_pet_usage")) return Map.of("used_seconds",0);
                if(sql.startsWith("SELECT * FROM ai_pet_challenge"))
                    return Map.of("id",challenge,"step_json","{\"answer\":\"明天\"}");
                if(sql.startsWith("SELECT child_id FROM ai_edu_profile")) return Map.of("child_id",child);
                return null;
            }
            @Override Map<String,Object> profile(String id) {
                var value=super.profile(id);
                value.put("revision",1);value.put("quiet_start","00:00");value.put("quiet_end","00:00");
                return value;
            }
        };
        try {
            var body=new HashMap<String,Object>(Map.of("mac","30:ed:a0:2b:76:d0","text","调到百分之百。"));
            body.put("controlContext","VOLUME");
            var result=service.gate(body,false);
            assertEquals(Map.of("kind","VOLUME","value",100),result.get("deviceAction"));
            assertNull(result.get("handled"));assertEquals(true,result.get("standalone"));
            body.put("text","调到60%调到60%，。");result=service.gate(body,false);
            assertEquals(Map.of("kind","VOLUME","value",60),result.get("deviceAction"));
            assertNull(result.get("handled"));
            body.put("text","六十");body.put("controlContext",Map.of("kind","VOLUME","valueRequested",true));
            result=service.gate(body,false);
            assertEquals(Map.of("kind","VOLUME","value",60),result.get("deviceAction"));
            assertNull(result.get("handled"));
            body.put("text","调到60%");
            body.remove("controlContext");result=service.gate(body,false);
            assertEquals("INFO",((Map<?,?>)result.get("deviceAction")).get("kind"));
            assertNull(result.get("handled"));
            assertTrue(writes.stream().noneMatch(sql->sql.contains("score=")||sql.contains("ai_pet_reward")));
            verifyNoInteractions(ai);
        } finally { service.stop(); }
    }
}
