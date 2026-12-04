package xiaozhi.modules.monitor;

import java.util.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;
import xiaozhi.common.exception.RenException;

/** Durable site inbox. No external messages; unique source keys make reconciliation retryable. */
@Component
public class MonitorInbox {
    private final JdbcTemplate db;
    private final TransactionTemplate reportReconciliation;

    public MonitorInbox(JdbcTemplate db, PlatformTransactionManager transactions){
        this.db=db;
        this.reportReconciliation=new TransactionTemplate(transactions);
        // INSERT ... SELECT defaults to locking source ranges under InnoDB's
        // repeatable read. A read-committed snapshot releases the child,
        // session and event rows to the foreground authorization requests.
        reportReconciliation.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);
        reportReconciliation.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        reportReconciliation.setTimeout(3);
    }

    public void reconcile(){
        db.update("""
            INSERT IGNORE INTO ai_monitor_notification(id,child_id,recipient_id,source_type,source_id,level)
            SELECT REPLACE(UUID(),'-',''),a.child_id,a.recipient_id,'SAFETY',a.id,a.level
            FROM ai_monitor_alert a JOIN ai_monitor_child c ON c.id=a.child_id AND c.safety_contact_id=a.recipient_id
            JOIN ai_monitor_member m ON m.family_id=c.family_id AND m.user_id=a.recipient_id AND m.role IN ('OWNER','GUARDIAN')
            WHERE c.state='ACTIVE' AND c.cloud_consent=1 AND a.status<>'ACKNOWLEDGED'
            """);
        db.update("""
            INSERT IGNORE INTO ai_monitor_notification(id,child_id,recipient_id,source_type,source_id,level)
            SELECT REPLACE(UUID(),'-',''),a.child_id,a.recipient_id,'ATTENTION',a.id,'ATTENTION'
            FROM ai_monitor_attention a JOIN ai_monitor_child c ON c.id=a.child_id AND c.safety_contact_id=a.recipient_id
            JOIN ai_monitor_member m ON m.family_id=c.family_id AND m.user_id=a.recipient_id AND m.role IN ('OWNER','GUARDIAN')
            JOIN ai_monitor_attention_signal sig ON sig.attention_id=a.id
            JOIN ai_monitor_event e ON e.id=sig.event_id AND e.excluded=0 AND e.correction IS NULL
            WHERE c.state='ACTIVE' AND c.cloud_consent=1 AND a.status<>'RESOLVED'
            GROUP BY a.id,a.child_id,a.recipient_id HAVING COUNT(*)>=2 OR MAX(sig.explicit_signal)=1
            """);
        reportReconciliation.executeWithoutResult(status->db.update("""
            INSERT IGNORE INTO ai_monitor_notification(id,child_id,recipient_id,source_type,source_id,level)
            SELECT REPLACE(UUID(),'-',''),r.child_id,m.user_id,'REPORT',r.id,'INFO'
            FROM ai_monitor_report r JOIN ai_monitor_child c ON c.id=r.child_id
            JOIN ai_monitor_session s ON s.id=r.session_id AND s.revision=r.source_revision
            JOIN ai_monitor_member m ON m.family_id=c.family_id AND m.role IN ('OWNER','GUARDIAN')
            LEFT JOIN ai_monitor_notification n ON n.recipient_id=m.user_id AND n.source_type='REPORT' AND n.source_id=r.id
            WHERE c.state='ACTIVE' AND c.cloud_consent=1 AND n.id IS NULL AND NOT EXISTS (
              SELECT 1 FROM ai_monitor_event e STRAIGHT_JOIN ai_monitor_alert a ON a.event_id=e.id
              WHERE e.session_id=s.id AND a.category='SAFE_CONTACT' AND a.recipient_id<>m.user_id)
            LIMIT 128
            """));
        db.update("""
            INSERT IGNORE INTO ai_monitor_notification(id,child_id,recipient_id,source_type,source_id,level)
            SELECT REPLACE(UUID(),'-',''),r.child_id,m.user_id,'REVIEW',r.id,'INFO'
            FROM ai_monitor_review r JOIN ai_monitor_child c ON c.id=r.child_id
            JOIN ai_monitor_member m ON m.family_id=c.family_id AND m.role IN ('OWNER','GUARDIAN')
            WHERE c.state='ACTIVE' AND c.cloud_consent=1 AND r.state='DONE' AND (r.restricted_to IS NULL OR r.restricted_to=m.user_id)
            """);
        // Old sources disappear with deletion/correction; never leave misleading reminders behind.
        db.update("""
            DELETE n FROM ai_monitor_notification n WHERE
             (n.source_type='SAFETY' AND NOT EXISTS(SELECT 1 FROM ai_monitor_alert a WHERE a.id=n.source_id)) OR
             (n.source_type='ATTENTION' AND NOT EXISTS(SELECT 1 FROM ai_monitor_attention a JOIN ai_monitor_attention_signal sig ON sig.attention_id=a.id JOIN ai_monitor_event e ON e.id=sig.event_id AND e.excluded=0 AND e.correction IS NULL WHERE a.id=n.source_id GROUP BY a.id HAVING COUNT(*)>=2 OR MAX(sig.explicit_signal)=1)) OR
             (n.source_type='REPORT' AND NOT EXISTS(SELECT 1 FROM ai_monitor_report r JOIN ai_monitor_session s ON s.id=r.session_id AND r.source_revision=s.revision WHERE r.id=n.source_id)) OR
             (n.source_type='REVIEW' AND NOT EXISTS(SELECT 1 FROM ai_monitor_review r WHERE r.id=n.source_id))
            """);
        db.update("UPDATE ai_monitor_notification n JOIN ai_monitor_alert a ON n.source_type='SAFETY' AND n.source_id=a.id SET n.state='HANDLED',n.handled_at=a.acknowledged_at WHERE a.status='ACKNOWLEDGED' AND n.state<>'HANDLED'");
        db.update("UPDATE ai_monitor_notification n JOIN ai_monitor_attention a ON n.source_type='ATTENTION' AND n.source_id=a.id SET n.state='HANDLED',n.handled_at=a.handled_at WHERE a.status='RESOLVED' AND n.state<>'HANDLED'");
    }
    public Object list(Map<String,Object> child,long actor){
        if(!Set.of("OWNER","GUARDIAN").contains(Objects.toString(child.get("role"),"")) && db.queryForList("SELECT role FROM ai_monitor_member WHERE family_id=? AND user_id=? AND role IN ('OWNER','GUARDIAN')",child.get("family_id"),actor).isEmpty())return List.of();
        return db.queryForList("""
            SELECT n.id,n.source_type,n.source_id,n.level,n.state,n.created_at,n.read_at,n.handled_at,n.note,
              'STORED_IN_INBOX' AS delivery_state
            FROM ai_monitor_notification n JOIN ai_monitor_child c ON c.id=n.child_id
            WHERE n.child_id=? AND n.recipient_id=? AND c.state='ACTIVE' AND c.cloud_consent=1
              AND (n.source_type NOT IN ('SAFETY','ATTENTION') OR c.safety_contact_id=n.recipient_id)
              AND (n.source_type<>'REVIEW' OR EXISTS(SELECT 1 FROM ai_monitor_review r WHERE r.id=n.source_id AND (r.restricted_to IS NULL OR r.restricted_to=n.recipient_id)))
              AND (n.source_type<>'REPORT' OR NOT EXISTS(SELECT 1 FROM ai_monitor_report r JOIN ai_monitor_alert a JOIN ai_monitor_event e ON e.id=a.event_id AND e.session_id=r.session_id WHERE r.id=n.source_id AND a.category='SAFE_CONTACT' AND a.recipient_id<>n.recipient_id))
            ORDER BY (n.state='UNREAD') DESC,(n.level='URGENT') DESC,n.created_at DESC,n.id DESC LIMIT 100
            """,child.get("id"),actor);
    }
    @Transactional public void update(Map<String,Object> c,String id,long actor,Map<String,Object> b){
        var rows=db.queryForList("SELECT * FROM ai_monitor_notification WHERE id=? AND child_id=? AND recipient_id=? FOR UPDATE",id,c.get("id"),actor);
        if(rows.isEmpty())throw new RenException("提醒不存在或无权访问");
        var n=rows.getFirst();String state=MonitorService.text(b,"state",16);
        if(!Set.of("READ","HANDLED").contains(state))throw new RenException("提醒状态无效");
        if(Set.of("SAFETY","ATTENTION").contains(n.get("source_type"))&&MonitorService.longNumber(c.get("safety_contact_id"))!=actor)throw new RenException("该提醒已不在当前联系人范围");
        // Safety/attention handling belongs to its existing, audited workflow.
        if(state.equals("HANDLED")&&Set.of("SAFETY","ATTENTION").contains(n.get("source_type")))throw new RenException("请在对应安全或关注事项中记录处理情况");
        db.update("UPDATE ai_monitor_notification SET state=IF(state='HANDLED',state,?),read_at=COALESCE(read_at,?),handled_at=IF(?='HANDLED',?,handled_at),note=? WHERE id=?",state,MonitorService.now(),state,MonitorService.now(),state.equals("HANDLED")?MonitorService.text(b,"note",500):null,id);
    }
}
