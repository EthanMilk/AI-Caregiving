package xiaozhi.modules.monitor;

import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.PlatformTransactionManager;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

class MonitorReportModelTest {
    @Test void reportModelCanChangeIndependentlyOfVoiceConversation() throws Exception { verifyModel("analysis-model","analysis-model",true); }
    @Test void unconfiguredInstallationsKeepTheAgentModel() throws Exception { verifyModel("","dialogue-model",true); }
    @Test void revokedConsentAfterClaimPreventsSendingDialogue() throws Exception { verifyModel("","",false); }
    private void verifyModel(String configured,String expected,boolean authorized) throws Exception {
        var db=mock(JdbcTemplate.class); var service=mock(MonitorService.class); var analyzer=mock(MonitorAnalysisClient.class);
        var worker=new MonitorReportWorker(db,service,analyzer,mock(PlatformTransactionManager.class));
        ReflectionTestUtils.setField(worker,"analysisModelId",configured);
        when(service.one(startsWith("SELECT s.*"),any())).thenReturn(Map.of("id","session","child_id","child","revision",1,"birth_date","2016-04-03","policy_version",1,"llm_model_id","dialogue-model"));
        if (authorized) when(service.one(startsWith("SELECT s.id FROM"),eq("session"),any(),eq(1),eq(1))).thenReturn(Map.of("id","session"));
        when(db.update(startsWith("UPDATE ai_monitor_session SET job_state='RUNNING'"),any(),any(),eq("session"),eq(1))).thenReturn(1);
        when(analyzer.analyze(anyString(),anyString(),anyList())).thenThrow(new IllegalStateException("MODEL_UNAVAILABLE"));
        try {
            worker.processOne();
            if (authorized) verify(analyzer).analyze(eq(expected),anyString(),anyList());
            else verifyNoInteractions(analyzer);
        }
        finally {worker.close();}
    }
}
