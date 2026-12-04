package xiaozhi.modules.device.service;

import java.util.List;
import java.util.Map;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.education.EducationService;
import xiaozhi.modules.monitor.MonitorService;

@Service
public class ChildDeviceWorkspaceService {
    private final JdbcTemplate db;
    private final EducationService education;
    private final MonitorService monitor;

    public ChildDeviceWorkspaceService(JdbcTemplate db, EducationService education, MonitorService monitor) {
        this.db = db;
        this.education = education;
        this.monitor = monitor;
    }

    public record DeviceContext(String id, String macAddress, String board, String alias, String agentId,
                                String agentName, String familyId, String childId, String childName,
                                boolean owner) {}
    public record FamilyChoice(String id, String name) {}
    public record ChildChoice(String id, String familyId, String nickname) {}
    public record Setup(DeviceContext device, String state, List<FamilyChoice> families, List<ChildChoice> children) {}
    public record SetupRequest(String familyId, String childId, String nickname, String birthDate,
                               Boolean guardianDeclaration) {}

    /** Families may view their own primary devices. Ordinary devices are visible to their owner. */
    @Transactional(readOnly = true)
    public List<DeviceContext> devices(Long actor) {
        return db.query("""
            SELECT d.id,d.mac_address,d.board,d.alias,a.id agent_id,a.agent_name,
                   c.family_id,c.id child_id,c.nickname,
                   (d.user_id=? AND a.user_id=?) owned
            FROM ai_device d
            JOIN ai_agent a ON BINARY a.id=BINARY d.agent_id
            LEFT JOIN ai_monitor_child c ON BINARY c.agent_id=BINARY a.id
            LEFT JOIN ai_child_primary_device p ON BINARY p.child_id=BINARY c.id
                 AND BINARY p.agent_id=BINARY a.id
            LEFT JOIN ai_monitor_member m ON BINARY m.family_id=BINARY c.family_id AND m.user_id=?
            WHERE (c.id IS NULL AND d.user_id=? AND a.user_id=?)
               OR (c.state<>'DELETED' AND m.user_id IS NOT NULL
                   AND BINARY d.mac_identity=BINARY REPLACE(p.device_mac,':',''))
            ORDER BY c.id IS NULL, COALESCE(NULLIF(d.alias,''),d.board), d.id
            """, (r, index) -> new DeviceContext(
                r.getString("id"), r.getString("mac_address"), r.getString("board"), r.getString("alias"),
                r.getString("agent_id"), r.getString("agent_name"), r.getString("family_id"),
                r.getString("child_id"), r.getString("nickname"), r.getBoolean("owned")),
            actor, actor, actor, actor, actor);
    }

    @Transactional(readOnly = true)
    public Setup firstSetup(String deviceId, Long actor) {
        String agentId = ownedAgent(deviceId, actor);
        DeviceContext device = context(deviceId, actor);
        if (device == null) return new Setup(null, "protected", List.of(), List.of());
        if (device.childId() != null) return new Setup(device, "assigned", List.of(), List.of());
        if (deviceCount(agentId) != 1) return new Setup(device, "needsDedicatedAgent", List.of(), List.of());
        if (!hasCredential(deviceId)) return new Setup(device, "needsPairing", List.of(), List.of());
        var families = writableFamilies(actor);
        var children = db.query("""
            SELECT c.id,c.family_id,c.nickname FROM ai_monitor_child c
            JOIN ai_monitor_member m ON BINARY m.family_id=BINARY c.family_id
            WHERE m.user_id=? AND m.role IN ('OWNER','GUARDIAN') AND c.agent_id IS NULL
                AND c.state<>'DELETED'
            ORDER BY c.nickname,c.id
            """, (r, index) -> new ChildChoice(r.getString(1), r.getString(2), r.getString(3)), actor);
        return new Setup(device, "available", families, children);
    }

    /** Creating the archive and assigning the hardware commit in one transaction. */
    @Transactional
    public DeviceContext assign(String deviceId, Long actor, SetupRequest input) {
        if (actor == null || input == null || !Boolean.TRUE.equals(input.guardianDeclaration())) {
            throw new RenException("请确认监护关系及设备专供此孩子使用");
        }
        db.queryForList("SELECT id FROM sys_user WHERE id=? FOR UPDATE", actor);
        String agentId = ownedAgent(deviceId, actor);
        if (db.queryForList("SELECT id FROM ai_agent WHERE id=? AND user_id=? FOR UPDATE", agentId, actor).isEmpty()) {
            throw new RenException("设备归属已变化，请刷新");
        }
        var attached = db.queryForList("""
            SELECT id,user_id FROM ai_device WHERE BINARY agent_id=BINARY ? ORDER BY id FOR UPDATE
            """, agentId);
        if (attached.size() != 1 || !deviceId.equals(attached.getFirst().get("id"))
                || !(attached.getFirst().get("user_id") instanceof Number owner) || owner.longValue() != actor) {
            throw new RenException("首次设置需要一台设备使用独立智能体，请核对当前设备");
        }
        DeviceContext current = context(deviceId, actor);
        if (current == null) throw new RenException("当前设备已有受保护的绑定，请联系档案监护人");
        String childId = clean(input.childId());
        if (current.childId() != null) {
            if (!childId.isEmpty() && !childId.equals(current.childId())) {
                throw new RenException("设备已关联孩子。为同一孩子换设备请使用换机迁移");
            }
            return current;
        }
        if (!hasCredential(deviceId)) throw new RenException("请先用设备六位验证码完成身份验证");
        String familyId = clean(input.familyId());
        if (childId.isEmpty()) {
            familyId = resolveFamily(actor, familyId);
            childId = resultId(education.createChild(familyId, Map.of(
                "nickname", clean(input.nickname()), "birthDate", clean(input.birthDate()))));
        } else {
            var allowed = db.queryForList("""
                SELECT c.id FROM ai_monitor_child c JOIN ai_monitor_member m ON BINARY m.family_id=BINARY c.family_id
                WHERE c.id=? AND c.family_id=? AND c.state<>'DELETED' AND c.agent_id IS NULL
                    AND m.user_id=? AND m.role IN ('OWNER','GUARDIAN') FOR UPDATE
                """, childId, familyId, actor);
            if (allowed.isEmpty()) throw new RenException("该档案已关联设备或无法管理，请刷新档案列表");
        }
        monitor.bind(childId, Map.of("agentId", agentId, "dedicatedDevice", true));
        DeviceContext assigned = context(deviceId, actor);
        if (assigned == null || !childId.equals(assigned.childId())) {
            throw new RenException("未能核实设备与孩子的主绑定，请重新打开首次设置");
        }
        return assigned;
    }

    private DeviceContext context(String deviceId, Long actor) {
        return devices(actor).stream().filter(d -> d.id().equals(deviceId)).findFirst().orElse(null);
    }

    private String ownedAgent(String deviceId, Long actor) {
        var agents = db.queryForList("""
            SELECT a.id FROM ai_device d JOIN ai_agent a ON BINARY a.id=BINARY d.agent_id
            WHERE d.id=? AND d.user_id=? AND a.user_id=?
            """, String.class, deviceId, actor, actor);
        if (agents.isEmpty()) throw new RenException("设备不存在或无权进行首次设置");
        return agents.getFirst();
    }

    private int deviceCount(String agentId) {
        return db.queryForObject("SELECT COUNT(*) FROM ai_device WHERE BINARY agent_id=BINARY ?", Integer.class, agentId);
    }

    private boolean hasCredential(String deviceId) {
        return !db.queryForList("""
            SELECT k.device_id FROM ai_device_credential k JOIN ai_device d
                 ON BINARY k.device_id=BINARY d.id AND BINARY k.mac=BINARY d.mac_address
            WHERE d.id=?
            """, deviceId).isEmpty();
    }

    private List<FamilyChoice> writableFamilies(Long actor) {
        return db.query("""
            SELECT f.id,f.name FROM ai_monitor_family f JOIN ai_monitor_member m ON BINARY m.family_id=BINARY f.id
            WHERE m.user_id=? AND m.role IN ('OWNER','GUARDIAN')
            ORDER BY f.name,f.id
            """, (r, index) -> new FamilyChoice(r.getString(1), r.getString(2)), actor);
    }

    private String resolveFamily(Long actor, String familyId) {
        var families = writableFamilies(actor);
        if (!familyId.isEmpty()) {
            if (families.stream().noneMatch(family -> family.id().equals(familyId))) {
                throw new RenException("请选择有监护权限的家庭");
            }
            return familyId;
        }
        if (families.isEmpty()) return resultId(monitor.createFamily(Map.of("name", "我的家庭", "guardianDeclaration", true)));
        if (families.size() == 1) return families.getFirst().id();
        throw new RenException("请为新档案选择家庭");
    }

    private static String resultId(Object response) {
        return ((Map<?, ?>) response).get("id").toString();
    }

    private static String clean(String value) {
        return value == null ? "" : value.trim();
    }
}
