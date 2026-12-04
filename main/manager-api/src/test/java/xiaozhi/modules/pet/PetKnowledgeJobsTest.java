package xiaozhi.modules.pet;

import java.util.*;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.common.exception.RenException;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

/** Small pure regressions. The root release owns the fresh isolated SQL check. */
class PetKnowledgeJobsTest {
    @Test void safetyAndAuthorizationArePermanentButTransportCanRetry(){
        assertFalse(PetKnowledgeJobs.classify(new RenException("这个内容不适合当前知识互动")).retryable());
        assertFalse(PetKnowledgeJobs.classify(new RenException("请家长先开启学习与模型处理授权")).retryable());
        assertFalse(PetKnowledgeJobs.classify(new RenException("unknown private message")).retryable());
        assertTrue(PetKnowledgeJobs.classify(new RuntimeException("private transport message")).retryable());
        assertTrue(PetKnowledgeJobs.classify(new RenException("本次知识互动已取消或切换")).cancelled());
    }
    @Test void statusHasAnExplicitReasonAndStopsRetryingAtTheAttemptLimit(){
        var row=new HashMap<String,Object>(Map.of("status","FAILED","reason","REVIEW_UNAVAILABLE","retryable",1,"attempts",1));
        assertEquals(true,PetKnowledgeJobs.view(row).get("knowledgeRetryable"));
        assertFalse(PetKnowledgeJobs.view(row).get("reply").toString().isBlank());
        row.put("attempts",2);assertEquals(false,PetKnowledgeJobs.view(row).get("knowledgeRetryable"));
        row.put("status","CANCELLED");assertEquals(false,PetKnowledgeJobs.view(row).get("knowledgeRetryable"));
        assertEquals("NOT_REQUESTED",PetKnowledgeJobs.view(null).get("knowledgeState"));
    }
    @Test void unclearSourceIsNotMislabeledAsUnsafeOrAutomaticallyRetried(){
        var failure=PetKnowledgeJobs.classify(new RenException("知识内容需要进一步明确，请换个知识点"));
        assertEquals("SOURCE_UNCLEAR",failure.reason());assertFalse(failure.retryable());
        var state=PetKnowledgeJobs.view(Map.of("status","FAILED","reason",failure.reason(),"retryable",false,"attempts",1));
        assertEquals(false,state.get("knowledgeRetryable"));assertTrue(state.get("reply").toString().contains("需要进一步明确"));assertFalse(state.get("reply").toString().contains("安全限制"));
    }
    @Test void anotherDeviceCannotClaimAnExistingJob(){
        var db=mock(JdbcTemplate.class);var row=Map.<String,Object>of("device_mac","other-device","policy_version","v","feed_id","f","status","PREPARING");
        when(db.queryForList(anyString(),eq("c"),eq("event"))).thenReturn(List.of(row));
        var ticket=new PetKnowledgeJobs(db).claim("c","event","f","this-device","v","turn");
        assertFalse(ticket.acquired());assertEquals("CONTEXT_CHANGED",ticket.row().get("reason"));
        verify(db,never()).update(startsWith("UPDATE ai_pet_knowledge_job SET status='PREPARING'"),any(Object[].class));
    }
    @Test void lateCompletionAndCancellationRemainBoundToTheirLeaseAndTurn(){
        var db=mock(JdbcTemplate.class);var jobs=new PetKnowledgeJobs(db);
        assertFalse(jobs.ready(new PetKnowledgeJobs.Ticket("c","event","old-lease",Map.of(),true),"challenge"));
        var sql=ArgumentCaptor.forClass(String.class);
        verify(db).update(sql.capture(),eq("challenge"),eq("c"),eq("event"),eq("old-lease"));
        assertTrue(sql.getValue().contains("lease_id=? AND status='PREPARING'"));
        jobs.cancel("c","event","old-turn");
        verify(db).update(contains("game_token=?"),eq("c"),eq("event"),eq("old-turn"));
    }
}
