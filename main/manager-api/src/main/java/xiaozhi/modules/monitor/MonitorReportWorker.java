package xiaozhi.modules.monitor;

import jakarta.annotation.PreDestroy;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

@Component
@RequiredArgsConstructor
public class MonitorReportWorker {
    private final JdbcTemplate db;
    private final MonitorService service;
    private final MonitorAnalysisClient analyzer;
    private final PlatformTransactionManager transactions;
    @Value("${monitor.analysis.model-id:}")
    private String analysisModelId = "";
    private final AtomicBoolean busy = new AtomicBoolean();
    private final ExecutorService executor = Executors.newSingleThreadExecutor(r -> { Thread t = new Thread(r, "child-report-worker"); t.setDaemon(true); return t; });

    @Scheduled(fixedDelay = 5000, initialDelay = 15000)
    public void tick() {
        if (!busy.compareAndSet(false, true)) return;
        executor.submit(() -> { try { processOne(); } finally { busy.set(false); } });
    }
    void processOne() {
        db.update("UPDATE ai_monitor_session SET job_state='PENDING',lease_token=NULL WHERE job_state='RUNNING' AND available_at<?", MonitorService.now());
        Map<String,Object> s = service.one("SELECT s.*,c.birth_date,c.policy_version,a.llm_model_id FROM ai_monitor_session s JOIN ai_monitor_child c ON c.id=s.child_id JOIN ai_agent a ON a.id=BINARY c.agent_id WHERE c.state='ACTIVE' AND c.cloud_consent=1 AND s.job_state='PENDING' AND s.available_at<=? AND s.revision>s.report_revision ORDER BY s.available_at LIMIT 1", MonitorService.now());
        if (s == null) return;
        String token = MonitorService.id(), session = s.get("id").toString(), childId = s.get("child_id").toString();
        int revision = MonitorService.number(s.get("revision"));
        if (db.update("UPDATE ai_monitor_session SET job_state='RUNNING',lease_token=?,available_at=? WHERE id=? AND job_state='PENDING' AND revision=?", token, MonitorService.after(180), session, revision) != 1) return;
        try {
            List<Map<String,Object>> evidence = db.queryForList("SELECT * FROM (SELECT id,role,content,correction,created_at FROM ai_monitor_event WHERE session_id=? AND excluded=0 ORDER BY created_at DESC,id DESC LIMIT 120) recent ORDER BY created_at,id", session);
            String model = analysisModelId.isBlank() ? Objects.toString(s.get("llm_model_id"), "") : analysisModelId.strip();
            String stage=Objects.toString(s.get("age_stage"),ChildAgeStages.keyAt(s.get("birth_date"),s.get("created_at")));
            var consent = service.one("SELECT s.id FROM ai_monitor_session s JOIN ai_monitor_child c ON c.id=s.child_id WHERE s.id=? AND s.lease_token=? AND s.revision=? AND c.state='ACTIVE' AND c.cloud_consent=1 AND c.policy_version=?",
                session, token, revision, s.get("policy_version"));
            if (consent == null || consent.isEmpty()) {
                db.update("UPDATE ai_monitor_session SET job_state='PENDING',lease_token=NULL,available_at=? WHERE id=? AND lease_token=?",
                    MonitorService.after(60), session, token);
                return;
            }
            Map<String,Object> report = analyzer.analyze(model, ChildAgeStages.label(stage), evidence);
            Integer total = db.queryForObject("SELECT COUNT(*) FROM ai_monitor_event WHERE session_id=? AND excluded=0", Integer.class, session);
            if (report.get("coverage") instanceof Map<?,?> coverage) {
                Map<String,Object> actualCoverage = new LinkedHashMap<>();
                coverage.forEach((k,v) -> actualCoverage.put(k.toString(), v));
                actualCoverage.put("availableMessages", total);
                actualCoverage.put("partial", MonitorService.flag(coverage.get("partial")) || MonitorService.number(coverage.get("analyzedMessages")) < total);
                report.put("coverage", actualCoverage);
            }
            new TransactionTemplate(transactions).executeWithoutResult(status -> {
                Map<String,Object> c = service.one("SELECT state,cloud_consent,policy_version FROM ai_monitor_child WHERE id=? FOR UPDATE", childId);
                Map<String,Object> current = service.one("SELECT revision,lease_token FROM ai_monitor_session WHERE id=? FOR UPDATE", session);
                if (current == null || !token.equals(current.get("lease_token"))) return;
                if (c == null || !"ACTIVE".equals(c.get("state")) || !MonitorService.flag(c.get("cloud_consent")) || !c.get("policy_version").equals(s.get("policy_version")) || MonitorService.number(current.get("revision")) != revision) {
                    db.update("UPDATE ai_monitor_session SET job_state='PENDING',lease_token=NULL,available_at=? WHERE id=?", MonitorService.after(60), session);
                    return;
                }
                db.update("INSERT INTO ai_monitor_report(id,child_id,session_id,source_revision,model_id,body_json) VALUES(?,?,?,?,?,?) ON DUPLICATE KEY UPDATE model_id=VALUES(model_id),body_json=VALUES(body_json),created_at=CURRENT_TIMESTAMP(3)", MonitorService.id(), childId, session, revision, model, service.encode(report));
                db.update("UPDATE ai_monitor_session SET job_state='DONE',report_revision=?,calendar_revision=-1,lease_token=NULL,error_code=NULL WHERE id=?", revision, session);
            });
        } catch (Exception failure) {
            // No raw model error, transcript or credential in logs or parent-facing errors.
            String reason = Objects.toString(failure.getMessage(), "");
            String code = reason.matches("MODEL_HTTP_[0-9]{3}|MODEL_UNAVAILABLE|MODEL_OUTPUT_TRUNCATED|INVALID_REPORT|UNSAFE_REPORT|MISSING_EVIDENCE|INVALID_EVIDENCE") ? reason : failure instanceof java.net.http.HttpTimeoutException ? "MODEL_TIMEOUT" : failure instanceof com.fasterxml.jackson.core.JsonProcessingException ? "INVALID_REPORT_JSON" : "ANALYSIS_RETRY_REQUIRED";
            org.slf4j.LoggerFactory.getLogger(MonitorReportWorker.class).warn("Child report retry: {} ({})", code, failure.getClass().getSimpleName());
            db.update("UPDATE ai_monitor_session SET attempts=attempts+1,job_state=IF(attempts>=3,'ERROR','PENDING'),error_code=?,lease_token=NULL,available_at=? WHERE id=? AND lease_token=?", code, MonitorService.after(60), session, token);
        }
    }
    @Scheduled(fixedDelay = 3600000, initialDelay = 60000)
    public void retention() {
        db.update("DELETE s FROM ai_monitor_session s JOIN ai_monitor_child c ON c.id=s.child_id WHERE s.updated_at < DATE_SUB(NOW(3), INTERVAL c.retention_days DAY)");
        db.update("DELETE f FROM ai_monitor_feedback f JOIN ai_monitor_child c ON c.id=f.child_id WHERE f.created_at < DATE_SUB(NOW(3), INTERVAL c.retention_days DAY)");
        db.update("DELETE a FROM ai_monitor_attention a LEFT JOIN ai_monitor_attention_signal s ON s.attention_id=a.id WHERE s.event_id IS NULL");
        db.update("DELETE FROM ai_monitor_invite WHERE expires_at<?", MonitorService.now());
        db.update("DELETE r FROM ai_monitor_review r JOIN ai_monitor_child c ON c.id=r.child_id WHERE r.created_at<DATE_SUB(NOW(3),INTERVAL c.retention_days DAY)");
        db.update("DELETE n FROM ai_monitor_notification n JOIN ai_monitor_child c ON c.id=n.child_id WHERE n.created_at<DATE_SUB(NOW(3),INTERVAL c.retention_days DAY)");
    }
    @PreDestroy public void close() { executor.shutdownNow(); }
}
