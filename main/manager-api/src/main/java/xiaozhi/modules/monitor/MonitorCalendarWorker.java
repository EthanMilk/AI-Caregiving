package xiaozhi.modules.monitor;

import java.sql.Timestamp;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/** Builds the daily and monthly report memberships even when no guardian has the dashboard open. */
@Component
@RequiredArgsConstructor
public class MonitorCalendarWorker {
    private final JdbcTemplate db;
    private final MonitorService monitor;
    private final PlatformTransactionManager transactions;

    @Scheduled(fixedDelay = 5000, initialDelay = 12000)
    public void updateReports() {
        var pending=db.queryForList("""
            SELECT s.id,s.child_id FROM ai_monitor_session s JOIN ai_monitor_child c ON c.id=s.child_id
            WHERE c.state='ACTIVE' AND c.cloud_consent=1 AND s.assent=1 AND s.revision>0
              AND (s.calendar_revision<>s.revision OR EXISTS (SELECT 1 FROM ai_monitor_calendar_segment g
                WHERE g.session_id=s.id AND g.occurred_at<DATE_SUB(NOW(3),INTERVAL c.retention_days DAY)))
              AND s.updated_at>=DATE_SUB(NOW(3),INTERVAL c.retention_days DAY)
            ORDER BY s.updated_at DESC,s.id LIMIT 16
            """);
        var tx=new TransactionTemplate(transactions);
        for(var session:pending)tx.executeWithoutResult(status->rebuild(session.get("child_id").toString(),session.get("id").toString()));
    }

    void rebuild(String child,String session) {
        // This is the same child-then-session lock order as the session analysis worker.
        var c=monitor.one("SELECT state,cloud_consent,retention_days FROM ai_monitor_child WHERE id=? FOR UPDATE",child);
        if(c==null||!"ACTIVE".equals(c.get("state"))||!MonitorService.flag(c.get("cloud_consent")))return;
        var s=monitor.one("SELECT revision,calendar_revision FROM ai_monitor_session WHERE child_id=? AND id=? AND assent=1 FOR UPDATE",child,session);
        if(s==null)return;
        if(Objects.equals(s.get("revision"),s.get("calendar_revision"))&&monitor.one(
            "SELECT session_id FROM ai_monitor_calendar_segment WHERE session_id=? AND occurred_at<DATE_SUB(NOW(3),INTERVAL ? DAY) LIMIT 1",
            session,c.get("retention_days"))==null)return;
        var revision=s.get("revision");
        var report=monitor.one("SELECT body_json FROM ai_monitor_report WHERE session_id=? AND child_id=? AND source_revision=? AND JSON_VALID(body_json)",session,child,revision);
        Map<String,MonitorCalendarClues.Hint> hints=Map.of();
        if(report!=null&&monitor.decode(report.get("body_json")) instanceof Map<?,?> body)
            hints=MonitorCalendarClues.storedHints(body.get("calendarClues"));
        var events=db.queryForList("""
            SELECT e.id,e.role,e.content,e.correction,e.created_at,a.level AS alert_level FROM ai_monitor_event e
            LEFT JOIN ai_monitor_alert a ON a.event_id=e.id AND a.child_id=e.child_id
            WHERE e.session_id=? AND e.child_id=? AND e.excluded=0 AND e.created_at>=DATE_SUB(NOW(3),INTERVAL ? DAY)
            ORDER BY e.created_at,e.id
            """,session,child,c.get("retention_days"));
        var segments=MonitorCalendarClues.segments(events,hints);
        db.update("DELETE FROM ai_monitor_calendar_segment WHERE session_id=?",session);
        if(!segments.isEmpty())db.batchUpdate("""
            INSERT INTO ai_monitor_calendar_segment(session_id,report_day,report_month,child_id,source_revision,event_id,occurred_at,grade,scene)
            VALUES(?,?,?,?,?,?,?,?,?)
            """,segments,64,(ps,segment)->{
                ps.setString(1,session);ps.setObject(2,segment.day());ps.setObject(3,segment.day().withDayOfMonth(1));
                ps.setString(4,child);ps.setInt(5,MonitorService.number(revision));ps.setString(6,segment.eventId());
                ps.setTimestamp(7,Timestamp.from(segment.at().atZone(ChildAgeStages.ZONE).toInstant()));
                ps.setString(8,segment.grade().name());ps.setString(9,segment.scene().name());
            });
        db.update("UPDATE ai_monitor_session SET calendar_revision=? WHERE id=? AND revision=?",revision,session,revision);
    }
}
