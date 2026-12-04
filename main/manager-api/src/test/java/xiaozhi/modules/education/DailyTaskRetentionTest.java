package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.extension.ExtendWith;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.support.FreshEducationTestDatabase;
import xiaozhi.modules.security.user.SecurityUser;
import org.mockito.MockedStatic;
import static org.mockito.Mockito.*;
import static org.junit.jupiter.api.Assertions.*;

/** Uses the existing one-time, literal-schema fixture; runs no model or device requests. */
@ExtendWith(FreshEducationTestDatabase.class)
class DailyTaskRetentionTest {
    static final String FAMILY="f".repeat(32), CHILD="c".repeat(32), AGENT="a".repeat(32);
    JdbcTemplate db;
    EducationService data;
    MockedStatic<SecurityUser> security;
    @BeforeEach void setup() throws Exception {
        db=FreshEducationTestDatabase.currentTemplate();
        db.update("INSERT INTO ai_monitor_family VALUES(?,'isolated retention simulation',1)",FAMILY);
        db.update("INSERT INTO ai_monitor_member VALUES(?,1,'OWNER')",FAMILY);
        db.update("INSERT INTO ai_agent VALUES(?,1)",AGENT);
        db.update("INSERT INTO ai_monitor_child VALUES(?,?,'adult retention simulation','2014-01-01',?,'EDUCATION_ONLY')",CHILD,FAMILY,AGENT);
        var json=new ObjectMapper();
        data=new EducationService(db,json,new EducationCatalog(json),mock(EducationAi.class));
        security=mockStatic(SecurityUser.class);
        security.when(SecurityUser::getUserId).thenReturn(1L);
        data.saveProfile(CHILD,Map.of("grade",3,"semester","上","textbook","isolated retention test","enabled",true,"cloudConsent",true,"retentionDays",7));
    }
    @AfterEach void close() {
        if(security!=null)security.close();
        if(data!=null)data.stop();
    }
    @Test void rebuildPreservesHistoricalRowsAndReusesOnlyAnUnstartedMatchingKey() throws Exception {
        var mapper = new ObjectMapper();
        var flow = new EducationLearningFlow(db, mapper, new EducationCatalog(mapper));
        var oldPlan = (Map<?,?>) data.savePlan(CHILD, Map.of("title", "old retained plan",
            "lessonIds", List.of("primary-pinyin"), "minutes", 8, "days", 1));
        var newPlan = (Map<?,?>) data.savePlan(CHILD, Map.of("title", "current retained plan",
            "lessonIds", List.of("primary-pinyin"), "minutes", 8, "days", 1));
        var old = db.queryForMap("SELECT * FROM ai_edu_plan WHERE id=?", oldPlan.get("id"));
        var current = db.queryForMap("SELECT * FROM ai_edu_plan WHERE id=?", newPlan.get("id"));
        String stage = flow.stage(CHILD);
        var lesson = mapper.readTree("{\"id\":\"primary-pinyin\",\"title\":\"拼音\",\"minutes\":6}");
        assertTrue(flow.addTask(CHILD, stage, 3, old, "NEW", lesson, null, 0));
        db.update("UPDATE ai_edu_daily_task SET status='SUPERSEDED' WHERE plan_id=?", old.get("id"));
        var historical = db.queryForMap("SELECT * FROM ai_edu_daily_task WHERE plan_id=?", old.get("id"));

        assertTrue(flow.addTask(CHILD, stage, 3, current, "NEW", lesson, null, 1));
        var ready = db.queryForMap("SELECT * FROM ai_edu_daily_task WHERE plan_id=?", current.get("id"));
        assertFalse(flow.addTask(CHILD, stage, 3, current, "NEW", lesson, null, 1),
            "An already READY key must not consume another task/budget slot");

        var attemptedLesson = mapper.readTree("{\"id\":\"graded-3-math\",\"title\":\"数学\",\"minutes\":6}");
        assertTrue(flow.addTask(CHILD, stage, 3, current, "NEW", attemptedLesson, null, 2));
        var run = (Map<?,?>) data.startWeb(CHILD, Map.of("lessonId", "graded-3-math"));
        db.update("UPDATE ai_edu_daily_task SET status='ACTIVE',run_id=? WHERE plan_id=? AND lesson_id=?",
            run.get("id"), current.get("id"), "graded-3-math");
        var attempted = db.queryForMap("SELECT * FROM ai_edu_daily_task WHERE run_id=?", run.get("id"));

        flow.rebuild(CHILD);
        assertEquals(historical, db.queryForMap("SELECT * FROM ai_edu_daily_task WHERE id=?", historical.get("id")),
            "An older plan's SUPERSEDED/no-run row must survive byte for byte");
        assertEquals(attempted, db.queryForMap("SELECT * FROM ai_edu_daily_task WHERE id=?", attempted.get("id")),
            "An attempted ACTIVE task must remain intact");
        assertEquals("SUPERSEDED", db.queryForObject("SELECT status FROM ai_edu_daily_task WHERE id=?", String.class, ready.get("id")));
        assertTrue(flow.addTask(CHILD, stage, 3, current, "NEW", lesson, null, 9));
        var reused = db.queryForMap("SELECT * FROM ai_edu_daily_task WHERE id=?", ready.get("id"));
        assertEquals("READY", reused.get("status"));
        assertEquals(9, ((Number) reused.get("position_index")).intValue());
        assertEquals(ready.get("created_at"), reused.get("created_at"));
        assertEquals(ready.get("task_key"), reused.get("task_key"));
        assertFalse(flow.addTask(CHILD, stage, 3, current, "NEW", lesson, null, 9));
        flow.rebuild(CHILD);
        assertTrue(flow.addTask(CHILD, stage, 3, current, "NEW", lesson, null, 1));
        assertEquals(3, db.queryForObject("SELECT COUNT(*) FROM ai_edu_daily_task", Integer.class));
        assertEquals(historical, db.queryForMap("SELECT * FROM ai_edu_daily_task WHERE id=?", historical.get("id")));

        db.update("UPDATE ai_edu_daily_task SET status='SUPERSEDED' WHERE id=?", attempted.get("id"));
        var attemptedSuperseded = db.queryForMap("SELECT * FROM ai_edu_daily_task WHERE id=?", attempted.get("id"));
        assertFalse(flow.addTask(CHILD, stage, 3, current, "NEW", attemptedLesson, null, 2));
        assertEquals(attemptedSuperseded, db.queryForMap("SELECT * FROM ai_edu_daily_task WHERE id=?", attempted.get("id")),
            "A task with an existing run must never be reactivated or replaced");
    }
}
