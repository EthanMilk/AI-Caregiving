package xiaozhi.modules.monitor;

import java.time.*;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@RequiredArgsConstructor
public class MonitorDevicePlans {
    private final JdbcTemplate db;
    private final MonitorSupportPlans plans;
    private Map<String,Object> active(String mac) {
        var p=plans.one("""
            SELECT p.*,c.birth_date FROM ai_child_primary_device b JOIN ai_device d
              ON d.mac_address=b.device_mac AND BINARY d.agent_id=BINARY b.agent_id
            JOIN ai_monitor_child c ON BINARY c.agent_id=BINARY b.agent_id
            JOIN ai_monitor_plan p ON p.id=c.active_plan_id AND p.child_id=c.id
            WHERE b.device_mac=? AND c.state='ACTIVE' AND c.cloud_consent=1 AND p.status='PUBLISHED'
              AND p.expires_at>CURRENT_TIMESTAMP AND p.spec_json IS NOT NULL
            FOR UPDATE
            """,mac);
        if(p==null || !ChildAgeStages.current(p).equals(p.get("age_stage")) || !plans.sourceCurrent(p))return null;
        return p;
    }
    @Transactional
    public boolean needsSync(String mac,Object receivedId,Object receivedVersion) {
        var p=active(mac);
        if(p==null)return receivedId instanceof String id && !id.isEmpty();
        if(!p.get("id").equals(receivedId) || !(receivedVersion instanceof Number n)
                || n.longValue()!=MonitorService.number(p.get("version")))return true;
        db.update("INSERT IGNORE INTO ai_monitor_plan_receipt(plan_id,version,device_mac) VALUES(?,?,?)",p.get("id"),p.get("version"),mac);
        return false;
    }
    @Transactional
    public String payload(String mac) {
        var p=active(mac);
        if(p==null)return plans.encode(Map.of("clear",true));
        var spec=MonitorPlanSpec.parse(plans.decode(p.get("spec_json")),p.get("goal").toString());
        var wire=new LinkedHashMap<String,Object>();
        wire.put("id",p.get("id"));wire.put("version",p.get("version"));
        wire.put("ttl",Math.max(0,Duration.between(Instant.now(),MonitorService.instant(p.get("expires_at"))).getSeconds()));
        for(String k:List.of("invitation","steps","stopRule","frequencyDays"))wire.put(k,spec.get(k));
        return plans.encode(wire);
    }
}
