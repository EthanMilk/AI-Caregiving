package xiaozhi.modules.monitor;

import java.sql.Timestamp;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.modules.security.user.SecurityUser;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

class MonitorWorkspaceTest {
    private final JdbcTemplate db=mock(JdbcTemplate.class);
    private final MonitorService monitor=mock(MonitorService.class);
    private final MonitorSupportPlans plans=mock(MonitorSupportPlans.class);
    private final MonitorWorkspace workspace=new MonitorWorkspace(db,monitor,plans,mock(MonitorPeriodReviews.class),mock(MonitorAttention.class));
    private Map<String,Object> child(String role){return new LinkedHashMap<>(Map.of("id","child","family_id","family","birth_date","2015-01-01","role",role,"safety_contact_id",7L,"active_plan_id","active"));}

    @Test void dateRangeUsesSevenWholeShanghaiCalendarDaysAndBoundParameters(){
        List<Object> values=new ArrayList<>();
        String sql=MonitorWindow.where("r.created_at",7,values);
        assertEquals(" AND r.created_at>=? AND r.created_at<?",sql);
        LocalDate today=LocalDate.now(ChildAgeStages.ZONE);
        assertEquals(today.minusDays(6).atStartOfDay(ChildAgeStages.ZONE).toInstant(),((Timestamp)values.get(0)).toInstant());
        assertEquals(today.plusDays(1).atStartOfDay(ChildAgeStages.ZONE).toInstant(),((Timestamp)values.get(1)).toInstant());
        assertThrows(RuntimeException.class,()->MonitorWindow.where("r.created_at",-1,new ArrayList<>()));
        assertEquals("",MonitorWindow.where("r.created_at",0,new ArrayList<>()));
    }
    @Test void foreignChildIsDeniedBeforeAnyWorkspaceQuery(){
        when(monitor.child("foreign",false)).thenThrow(new RuntimeException("denied"));
        assertThrows(RuntimeException.class,()->workspace.page("foreign","feedback","current",0,1,5,null,null,null,null));
        verifyNoInteractions(db,plans);
    }
    @Test void feedbackCanPagePastTheOldThirtyRowsAndRetainsSourceRestriction(){
        when(db.queryForObject(anyString(),eq(Long.class),any(Object[].class))).thenReturn(63L);
        when(db.queryForList(anyString(),any(Object[].class))).thenReturn(List.of(Map.of("id","feedback41")));
        var result=workspace.page(child("OWNER"),7,"feedback","10-13",0,9,5,null,null,null,null);
        assertEquals(63L,result.get("total"));assertEquals(9,result.get("page"));
        verify(db).queryForList(contains("a.recipient_id<>?"),eq("child"),eq(7L),eq(5),eq(40L));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
    @Test void currentPlanIsLookedUpByIdentityInsteadOfTheFirstFiftyRows(){
        var query=workspace.query(child("OWNER"),7,"plans","10-13","current",null,null);
        assertTrue(query.from().contains("p.id=?"));
        assertTrue(query.from().contains("p.status='PUBLISHED'"));
        assertEquals(List.of("child","active"),query.args());
    }
    @Test void notificationsRecheckSourceMembershipRevisionAndSafetyContact(){
        var q=workspace.query(child("OWNER"),7,"inbox",null,"UNREAD","REPORT",null);
        assertTrue(q.from().contains("n.recipient_id=?"));
        assertTrue(q.from().contains("r.source_revision=s.revision"));
        assertTrue(q.from().contains("restricted.recipient_id<>n.recipient_id"));
        assertTrue(q.from().contains("c.safety_contact_id=n.recipient_id"));
        assertTrue(q.from().contains("ev.excluded=0 AND ev.correction IS NULL"));
        assertEquals(List.of("child",7L,"UNREAD","REPORT"),q.args());
        assertTrue(workspace.query(child("VIEWER"),7,"inbox",null,null,null,null).from().contains("AND 1=0"));
    }
    @Test void previouslyReadUrgentItemsRemainAheadOfOrdinaryUnreadItems(){
        var q=workspace.query(child("OWNER"),7,"inbox",null,null,null,null);
        assertTrue(q.order().startsWith("(n.level='URGENT' AND "));
        assertTrue(q.order().contains("<>'HANDLED') DESC,("));
        assertTrue(q.order().endsWith("='UNREAD') DESC,n.created_at DESC,n.id DESC"));
        var safety=workspace.query(child("OWNER"),7,"alerts",null,"pending",null,null);
        assertTrue(safety.from().contains("a.status<>'ACKNOWLEDGED'"));
        assertFalse(safety.from().contains("created_at>"));
    }
    @Test void chronologicalInboxPagesBeforeGroupingAndUsesLiveHandlingStatus(){
        when(monitor.child("child",false)).thenReturn(child("OWNER"));
        when(monitor.member("family",false)).thenReturn("OWNER");
        when(db.queryForObject(anyString(),eq(Long.class),any(Object[].class))).thenReturn(64L);
        when(db.queryForList(anyString(),any(Object[].class))).thenReturn(List.of());
        try(var auth=mockStatic(SecurityUser.class)){
            auth.when(SecurityUser::getUserId).thenReturn(7L);
            var result=workspace.page("child","inbox","10-13",0,2,6,"READ","ATTENTION",null,null,"recent");
            assertEquals(64L,result.get("scope_unread"));
            verify(db).queryForList(argThat(sql -> sql.contains("WHEN t.status='RESOLVED' THEN 'HANDLED'")
                && sql.contains("WHEN a.status='ACKNOWLEDGED' THEN 'HANDLED'")
                && sql.contains("ORDER BY n.created_at DESC,n.id DESC LIMIT ? OFFSET ?")),
                eq("child"),eq(7L),eq("10-13"),eq("READ"),eq("ATTENTION"),eq(6),eq(6L));
        }
    }
    @Test void arbitraryFilterValuesAreRejectedAndSourceIdsStayBound(){
        assertThrows(RuntimeException.class,()->workspace.query(child("OWNER"),7,"inbox",null,null,"REPORT' OR 1=1",null));
        var q=workspace.query(child("OWNER"),7,"reviews","10-13",null,null,"p' OR 1=1");
        assertTrue(q.from().contains("r.plan_id=?"));assertFalse(q.from().contains("OR 1=1"));
        assertEquals(List.of("child","p' OR 1=1"),q.args());
    }
    @Test void restrictedExecutionHistoryCannotBeRead(){
        when(monitor.one(anyString(),eq("plan"),eq("child"))).thenReturn(Map.of("id","plan","age_stage","10-13"));
        when(plans.sourceRestricted(anyMap(),eq(7L))).thenReturn(true);
        assertThrows(RuntimeException.class,()->workspace.query(child("OWNER"),7,"activity","10-13",null,null,"plan"));
        verifyNoInteractions(db);
    }
    @Test void exactReviewNavigationStillChecksChildAndAgeScope(){
        when(db.queryForObject(anyString(),eq(Long.class),any(Object[].class))).thenReturn(0L);
        when(db.queryForList(anyString(),any(Object[].class))).thenReturn(List.of());
        workspace.page(child("OWNER"),7,"reviews","10-13",7,1,6,null,null,null,"review101");
        verify(db).queryForList(argThat(sql->sql.contains("r.child_id=?")&&sql.contains("p.age_stage='10-13'")&&sql.contains("r.id=?")&&!sql.contains("r.created_at>=?")),eq("child"),eq("review101"),eq(6),eq(0L));
    }
}
