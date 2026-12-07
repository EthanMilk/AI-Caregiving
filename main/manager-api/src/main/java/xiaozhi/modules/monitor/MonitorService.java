package xiaozhi.modules.monitor;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Timestamp;
import java.time.*;
import java.util.*;
import java.util.regex.Pattern;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.security.user.SecurityUser;

@Service
@RequiredArgsConstructor
public class MonitorService {
    @org.springframework.beans.factory.annotation.Autowired
    private org.springframework.beans.factory.ObjectProvider<xiaozhi.modules.device.service.CameraPreviewService> cameraPreviews;
    @org.springframework.beans.factory.annotation.Autowired
    private xiaozhi.modules.device.service.ChildPrimaryDeviceService primaryDevices;
    @org.springframework.beans.factory.annotation.Autowired
    private AdultTestWindow adultTestWindow = AdultTestWindow.disabled();
    @org.springframework.beans.factory.annotation.Autowired
    private xiaozhi.modules.pet.PetService pets;
    @org.springframework.beans.factory.annotation.Autowired
    private MonitorAttention attention;
    @org.springframework.beans.factory.annotation.Autowired
    private MonitorSupportPlans supportPlans;
    @org.springframework.beans.factory.annotation.Autowired
    private MonitorPeriodReviews periodReviews;
    private final JdbcTemplate db;
    private final ObjectMapper json;
    private static final ZoneId ZONE = ZoneId.of("Asia/Shanghai");
    private static final Pattern ID = Pattern.compile("[a-fA-F0-9]{32}");
    private static final Set<String> WRITE_ROLES = Set.of("OWNER", "GUARDIAN");
    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger(MonitorService.class);

    static String id() { return UUID.randomUUID().toString().replace("-", ""); }
    static Timestamp now() { return Timestamp.from(Instant.now()); }
    static Timestamp after(int seconds) { return Timestamp.from(Instant.now().plusSeconds(seconds)); }
    static Instant instant(Object value) {
        if (value instanceof Timestamp t) return t.toInstant();
        if (value instanceof LocalDateTime t) return t.atZone(ZONE).toInstant();
        throw new IllegalArgumentException("Unsupported database timestamp");
    }
    static int number(Object value) { return value == null ? 0 : Integer.parseInt(value.toString()); }
    static long longNumber(Object value) { return value == null ? 0 : Long.parseLong(value.toString()); }
    static boolean flag(Object value) { return Boolean.TRUE.equals(value) || "true".equals(value) || "1".equals(String.valueOf(value)); }
    static String text(Map<String, ?> data, String key, int max) {
        Object value = data.get(key);
        if (!(value instanceof String s) || s.isBlank() || s.strip().length() > max) throw new RenException("字段 " + key + " 不能为空且长度不得超过 " + max);
        return s.strip();
    }
    private Long user() {
        Long user = SecurityUser.getUserId();
        if (user == null) throw new RenException("请先登录");
        return user;
    }
    Map<String, Object> one(String sql, Object... args) {
        List<Map<String, Object>> rows = db.queryForList(sql, args);
        return rows.isEmpty() ? null : rows.get(0);
    }
    private Map<String, Object> require(Map<String, Object> row) {
        if (row == null) throw new RenException("记录不存在或无权访问");
        return row;
    }
    String member(String familyId, boolean write) {
        Map<String, Object> row = require(one("SELECT role FROM ai_monitor_member WHERE family_id=? AND user_id=?", familyId, user()));
        String role = row.get("role").toString();
        if (write && !WRITE_ROLES.contains(role)) throw new RenException("仅监护成员可操作");
        return role;
    }
    private void owner(String familyId) {
        if (!"OWNER".equals(member(familyId, true))) throw new RenException("仅家庭创建者可管理成员");
    }
    Map<String, Object> child(String childId, boolean write) {
        Map<String, Object> row = require(one("SELECT * FROM ai_monitor_child WHERE id=? AND state<>'DELETED'", childId));
        member(row.get("family_id").toString(), write);
        return row;
    }
    void audit(String familyId, Long actor, String action, String object) {
        db.update("INSERT INTO ai_monitor_audit(id,family_id,actor_id,action,object_id) VALUES(?,?,?,?,?)", id(), familyId, actor, action, object);
    }
    String encode(Object data) {
        try { return json.writeValueAsString(data); } catch (Exception e) { throw new RenException("数据格式无效"); }
    }
    Object decode(Object data) {
        try { return json.readValue(data.toString(), new TypeReference<Object>() { }); } catch (Exception e) { throw new RenException("数据格式无效"); }
    }
    private int age(Map<String, Object> row) {
        return MonitorPolicy.age(LocalDate.parse(row.get("birth_date").toString().substring(0, 10)), LocalDate.now(ZONE));
    }
    public Object view(Object value) {
        if (value instanceof Map<?, ?> map) {
            Map<String, Object> result = new LinkedHashMap<>();
            map.forEach((key, v) -> {
                String[] parts = key.toString().split("_");
                StringBuilder name = new StringBuilder(parts[0]);
                for (int i = 1; i < parts.length; i++) if (!parts[i].isEmpty()) name.append(Character.toUpperCase(parts[i].charAt(0))).append(parts[i].substring(1));
                result.put(name.toString(), view(v));
            });
            return result;
        }
        if (value instanceof List<?> list) return list.stream().map(this::view).toList();
        if (value instanceof Timestamp t) return t.toInstant().atZone(ZONE).toOffsetDateTime().toString();
        if (value instanceof LocalDateTime t) return t.atZone(ZONE).toOffsetDateTime().toString();
        if (value instanceof java.sql.Date d) return d.toString();
        if (value instanceof Long n && (n > 9007199254740991L || n < -9007199254740991L)) return n.toString();
        return value;
    }

    public Object families() {
        return db.queryForList("SELECT f.*,m.role FROM ai_monitor_family f JOIN ai_monitor_member m ON m.family_id=f.id WHERE m.user_id=? ORDER BY f.created_at DESC", user());
    }
    @Transactional
    public Object createFamily(Map<String, Object> body) {
        if (!flag(body.get("guardianDeclaration"))) throw new RenException("请确认监护关系声明");
        String familyId = id();
        db.update("INSERT INTO ai_monitor_family(id,name,owner_id) VALUES(?,?,?)", familyId, text(body, "name", 80), user());
        db.update("INSERT INTO ai_monitor_member(family_id,user_id,role) VALUES(?,?,'OWNER')", familyId, user());
        audit(familyId, user(), "FAMILY_CREATED", familyId);
        return Map.of("id", familyId);
    }
    public Object family(String familyId) {
        String role = member(familyId, false);
        Map<String, Object> result = new LinkedHashMap<>(require(one("SELECT * FROM ai_monitor_family WHERE id=?", familyId)));
        result.put("role", role);
        result.put("members", db.queryForList("SELECT m.user_id,m.role,u.username FROM ai_monitor_member m LEFT JOIN sys_user u ON u.id=m.user_id WHERE m.family_id=? ORDER BY m.joined_at", familyId));
        List<Map<String, Object>> children = db.queryForList("SELECT c.*,a.agent_name FROM ai_monitor_child c LEFT JOIN ai_agent a ON a.id=BINARY c.agent_id WHERE c.family_id=? AND c.state<>'DELETED' ORDER BY c.created_at", familyId);
        for (Map<String, Object> c : children) {
            try { c.put("age_band", MonitorPolicy.band(age(c))); } catch (RenException e) { c.put("age_band", "已超出支持年龄，请暂停使用"); }
        }
        result.put("children", children);
        return result;
    }
    private String hash(String token) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(token.getBytes(StandardCharsets.UTF_8))); }
        catch (Exception e) { throw new IllegalStateException(e); }
    }
    @Transactional
    public Object invite(String familyId, Map<String, Object> body) {
        owner(familyId);
        String role = text(body, "role", 16);
        if (!Set.of("GUARDIAN", "VIEWER").contains(role)) throw new RenException("成员角色无效");
        String token = id() + id();
        db.update("INSERT INTO ai_monitor_invite(token_hash,family_id,role,expires_at) VALUES(?,?,?,?)", hash(token), familyId, role, after(86400));
        audit(familyId, user(), "INVITE_CREATED", familyId);
        return Map.of("code", token, "expiresInHours", 24);
    }
    @Transactional
    public Object acceptInvite(Map<String, Object> body) {
        String token = text(body, "code", 64);
        Map<String, Object> invitation = require(one("SELECT * FROM ai_monitor_invite WHERE token_hash=? AND used_by IS NULL AND expires_at>? FOR UPDATE", hash(token), now()));
        if ("GUARDIAN".equals(invitation.get("role")) && !flag(body.get("guardianDeclaration"))) throw new RenException("监护成员须确认监护关系声明");
        String familyId = invitation.get("family_id").toString();
        if (one("SELECT role FROM ai_monitor_member WHERE family_id=? AND user_id=?", familyId, user()) == null)
            db.update("INSERT INTO ai_monitor_member(family_id,user_id,role) VALUES(?,?,?)", familyId, user(), invitation.get("role"));
        db.update("UPDATE ai_monitor_invite SET used_by=? WHERE token_hash=?", user(), hash(token));
        audit(familyId, user(), "INVITE_ACCEPTED", familyId);
        return Map.of("id", familyId);
    }
    @Transactional
    public void removeMember(String familyId, long target) {
        owner(familyId);
        if (target == user()) throw new RenException("不能移除家庭创建者");
        db.update("UPDATE ai_monitor_child SET state='PAUSED',policy_version=policy_version+1,safety_contact_id=NULL WHERE family_id=? AND safety_contact_id=?", familyId, target);
        db.update("DELETE FROM ai_monitor_member WHERE family_id=? AND user_id=? AND role<>'OWNER'", familyId, target);
        audit(familyId, user(), "MEMBER_REMOVED", Long.toString(target));
    }
    @Transactional
    public Object createChild(String familyId, Map<String, Object> body) {
        member(familyId, true);
        LocalDate birth;
        try { birth = LocalDate.parse(text(body, "birthDate", 10)); } catch (Exception e) { throw new RenException("请提供有效出生日期"); }
        MonitorPolicy.age(birth, LocalDate.now(ZONE));
        String childId = id();
        db.update("INSERT INTO ai_monitor_child(id,family_id,nickname,birth_date,safety_contact_id) VALUES(?,?,?,?,?)", childId, familyId, text(body, "nickname", 24), birth, user());
        audit(familyId, user(), "CHILD_CREATED", childId);
        return Map.of("id", childId);
    }
    @Transactional
    public void bind(String childId, Map<String, Object> body) {
        Map<String, Object> c = child(childId, true);
        String agentId = text(body, "agentId", 32);
        require(one("SELECT id FROM ai_agent WHERE id=? AND user_id=? FOR UPDATE", agentId, user()));
        c = require(one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE", childId));
        if (c.get("agent_id") != null) throw new RenException("孩子已绑定专用智能体；第一版不支持在孩子之间交换智能体");
        if (!flag(body.get("dedicatedDevice"))) throw new RenException("请确认该智能体下的设备专供此孩子使用");
        if (isProtectedAgent(agentId)) throw new RenException("该智能体已有儿童档案，请使用独立智能体");
        if(primaryDevices!=null)primaryDevices.attachChild(user(),childId,agentId);
        // Binding changes identity, never the independently granted capabilities.
        db.update("UPDATE ai_monitor_child SET agent_id=?,policy_version=policy_version+1,updated_at=? WHERE id=?", agentId, now(), childId);
        audit(c.get("family_id").toString(), user(), "AGENT_BOUND", childId);
    }
    @Transactional
    public void consent(String childId, Map<String, Object> body) {
        Map<String, Object> c = child(childId, true);
        c = require(one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE", childId));
        boolean enable = flag(body.get("enabled"));
        boolean wakeStart = enable && (body.containsKey("wakeStart") ? flag(body.get("wakeStart")) : wakeStartEnabled(childId));
        if(enable && c.get("agent_id")==null)throw new RenException("启用前须绑定专用智能体");
        Map<String,Object> previous=consentScope(c);
        boolean growthAttention=enable && (body.containsKey("growthAttention") ? flag(body.get("growthAttention")) : flag(previous.get("growthAttention")));
        int childAge=enable?age(c):0;
        boolean legacy=flag(body.get("guardianConsent"))&&flag(body.get("cloudConsent"))&&flag(body.get("childNotice"))&&(childAge>5||flag(body.get("coUse")));
        boolean confirmation=flag(body.get("confirmed"))||legacy;
        boolean needsConfirmation=enable && requiresConsentConfirmation(c,previous,body,childAge);
        if(needsConfirmation && !confirmation)
            throw new RenException("请先确认本次启用或扩大的处理范围");
        int days = number(body.getOrDefault("retentionDays", 30));
        if (!Set.of(7, 30, 90).contains(days)) throw new RenException("保留期限可选 7、30 或 90 天");
        long contact = longNumber(body.getOrDefault("safetyContactId", user()));
        if (enable) {
            require(one("SELECT user_id FROM ai_monitor_member WHERE family_id=? AND user_id=? AND role IN ('OWNER','GUARDIAN')", c.get("family_id"), contact));
        }
        if(!needsConfirmation && enable=="ACTIVE".equals(c.get("state")) && flag(c.get("cloud_consent"))==enable
            && flag(c.get("share_evidence"))==flag(body.get("shareEvidence")) && number(c.get("retention_days"))==days
            && longNumber(c.get("safety_contact_id"))==contact && wakeStart==flag(previous.get("wakeStart"))
            && growthAttention==flag(previous.get("growthAttention")))return;
        db.update("UPDATE ai_monitor_child SET state=?,cloud_consent=?,share_evidence=?,retention_days=?,safety_contact_id=?,policy_version=policy_version+1,sharing_version=sharing_version+1,updated_at=? WHERE id=?",
            enable ? "ACTIVE" : "PAUSED", enable ? 1 : 0, flag(body.get("shareEvidence")) ? 1 : 0, days, contact, now(), childId);
        db.update("UPDATE ai_monitor_session SET assent=0 WHERE child_id=?", childId);
        db.update("INSERT INTO ai_monitor_consent(id,child_id,actor_id,action,scope_json,policy_version) VALUES(?,?,?,?,?,?)", id(), childId, user(), enable ? "GRANTED" : "WITHDRAWN",
            encode(Map.of("cloud", enable, "shareEvidence", flag(body.get("shareEvidence")), "retentionDays", days, "childNotice", enable && (confirmation||flag(previous.get("childNotice"))), "coUse", enable && (flag(previous.get("coUse"))||(confirmation&&childAge<=5)), "wakeStart", wakeStart,"growthAttention",growthAttention,"confirmation",confirmation?"EXPLICIT":"EXISTING_SCOPE")), MonitorPolicy.VERSION);
        audit(c.get("family_id").toString(), user(), enable ? "CONSENT_GRANTED" : "CONSENT_WITHDRAWN", childId);
    }
    Map<String,Object> consentScope(Map<String,Object> child) {
        var grant=one("SELECT action,scope_json FROM ai_monitor_consent WHERE child_id=? ORDER BY created_at DESC,id DESC LIMIT 1",child.get("id"));
        if(grant==null||!"GRANTED".equals(grant.get("action")))return Map.of();
        Object value=decode(grant.get("scope_json"));
        if(!(value instanceof Map<?,?> scope))return Map.of();
        Map<String,Object> out=new LinkedHashMap<>();scope.forEach((k,v)->out.put(k.toString(),v));return out;
    }
    static boolean requiresConsentConfirmation(Map<String,Object> child,Map<String,Object> scope,Map<String,Object> requested,int age) {
        return !"ACTIVE".equals(child.get("state"))||!flag(child.get("cloud_consent"))||!flag(scope.get("cloud"))||!flag(scope.get("childNotice"))
            ||(age<=5&&!flag(scope.get("coUse")))
            ||(flag(requested.get("shareEvidence"))&&!flag(child.get("share_evidence")))
            ||(flag(requested.get("growthAttention"))&&!flag(scope.get("growthAttention")))
            ||number(requested.getOrDefault("retentionDays",30))>number(child.get("retention_days"))
            ||!Objects.equals(String.valueOf(requested.get("safetyContactId")),String.valueOf(child.get("safety_contact_id")));
    }
    public Object ageStages(String childId,String stage) {return new ChildAgeStages(db).describe(child(childId,false),stage);}
    @Transactional public Object saveAgeStage(String childId,String stage,Map<String,Object> body) {
        var c=child(childId,true);
        Object raw=body.get("note");if(!(raw instanceof String note))throw new RenException("请填写阶段备注");
        var result=new ChildAgeStages(db).saveNote(childId,stage,note,number(body.get("revision")));
        audit(c.get("family_id").toString(),user(),"AGE_STAGE_UPDATED",childId);return result;
    }
    private boolean wakeStartEnabled(String childId) {
        Map<String,Object> latest=one("SELECT action,scope_json FROM ai_monitor_consent WHERE child_id=? ORDER BY created_at DESC,id DESC LIMIT 1",childId);
        if(latest==null || !"GRANTED".equals(latest.get("action"))) return false;
        Object scope=decode(latest.get("scope_json"));
        return scope instanceof Map<?,?> m && flag(m.get("wakeStart")) && flag(m.get("cloud")) && flag(m.get("childNotice"));
    }
    public Object detail(String childId) {
        return detail(childId, true);
    }
    public void checkDeviceDiagnosticsAccess(String childId, String mac) {
        Map<String,Object> c = child(childId, false);
        if (c.get("agent_id") == null || one("SELECT id FROM ai_device WHERE agent_id=BINARY ? AND mac_address=?",c.get("agent_id"),mac)==null) throw new RenException("设备不存在或无权访问");
    }
    public Object detail(String childId, boolean includeHistory) { return detail(childId,includeHistory,null); }
    public Object detail(String childId, boolean includeHistory, String ageStage) {
        Map<String, Object> c = new LinkedHashMap<>(child(childId, false));
        c.put("role", member(c.get("family_id").toString(), false));
        String selected=ChildAgeStages.resolve(c,ageStage), own=ChildAgeStages.where("",selected), session=ChildAgeStages.where("s",selected);
        if(ageStage!=null)c.putAll(new ChildAgeStages(db).describe(c,ageStage));
        c.put("consent_scope",consentScope(c));
        boolean receivesAttention=attention!=null && WRITE_ROLES.contains(c.get("role"))
            && longNumber(c.get("safety_contact_id"))==user();
        try { c.put("age_band", MonitorPolicy.band(age(c))); } catch (RenException e) { c.put("age_band", "已超出支持年龄"); }
        c.put("devices", c.get("agent_id") == null ? List.of() : db.queryForList("SELECT d.id,d.mac_address FROM ai_device d JOIN ai_child_primary_device p ON BINARY p.agent_id=BINARY d.agent_id AND p.device_mac=d.mac_address WHERE d.agent_id=?", c.get("agent_id")));
        c.put("stats", Map.of("sessionCount", count("SELECT COUNT(*) FROM ai_monitor_session WHERE child_id=? AND revision>0"+own,childId),
            "reportCount", count("SELECT COUNT(*)" + REPORT_FROM+session,childId),
            "pendingAlertCount", count("SELECT COUNT(*) FROM ai_monitor_alert a JOIN ai_monitor_event e ON e.id=a.event_id JOIN ai_monitor_session s ON s.id=e.session_id WHERE a.child_id=? AND a.recipient_id=? AND a.status<>'ACKNOWLEDGED'"+session,childId,user()),
            "pendingAttentionCount", receivesAttention ? attention.pending(childId,user(),selected) : 0,
            "appliedVersion", count("SELECT COALESCE(MAX(applied_version),0) FROM ai_monitor_session WHERE child_id=?",childId)));
        c.put("sessions", includeHistory ? db.queryForList("SELECT " + SESSION_COLUMNS + " FROM ai_monitor_session WHERE child_id=?"+own+" ORDER BY created_at DESC,id DESC LIMIT 40", childId) : List.of());
        List<Map<String, Object>> reports = includeHistory ? db.queryForList("SELECT r.*" + REPORT_FROM+session + " ORDER BY r.created_at DESC,r.id DESC LIMIT 40", childId) : new ArrayList<>();
        prepareReports(reports);
        c.put("reports", reports);
        c.put("plans", supportPlans == null ? db.queryForList("SELECT * FROM ai_monitor_plan WHERE child_id=?"+own+" ORDER BY (id=?) DESC,created_at DESC,id DESC LIMIT 30", childId,c.get("active_plan_id")) : supportPlans.plans(childId,selected,user()));
        c.put("attention",receivesAttention ? attention.list(childId,user(),selected) : List.of());
        c.put("alerts", db.queryForList("SELECT a.id,a.level,a.category,a.status,a.note,a.created_at,a.read_at,a.acknowledged_at FROM ai_monitor_alert a JOIN ai_monitor_event e ON e.id=a.event_id JOIN ai_monitor_session s ON s.id=e.session_id WHERE a.child_id=? AND a.recipient_id=?"+session+" ORDER BY a.created_at DESC LIMIT 50", childId, user()));
        c.put("feedback", db.queryForList("""
            SELECT f.id,f.actor_id,f.content,f.created_at,f.session_id,r.id AS report_id
            FROM ai_monitor_feedback f
            LEFT JOIN ai_monitor_session s ON s.id=f.session_id AND s.child_id=f.child_id
            LEFT JOIN ai_monitor_report r ON r.session_id=s.id AND r.source_revision=s.revision
            WHERE f.child_id=? AND NOT EXISTS (
              SELECT 1 FROM ai_monitor_alert a JOIN ai_monitor_event e ON e.id=a.event_id
              WHERE e.session_id=f.session_id AND a.category='SAFE_CONTACT' AND a.recipient_id<>?
            )
            """+ChildAgeStages.where("f",selected)+" ORDER BY f.created_at DESC,f.id DESC LIMIT 30", childId,user()));
        c.put("consents", db.queryForList("SELECT action,policy_version,created_at FROM ai_monitor_consent WHERE child_id=? ORDER BY created_at DESC LIMIT 10", childId));
        return c;
    }
    private static final String REPORT_FROM = " FROM ai_monitor_report r JOIN ai_monitor_session s ON s.id=r.session_id WHERE r.child_id=? AND r.source_revision=s.revision";
    private static final String SESSION_COLUMNS = "age_stage,id,external_id,assent,applied_version,revision,report_revision,job_state,error_code,created_at,updated_at";
    private long count(String sql, Object... args) { return Objects.requireNonNullElse(db.queryForObject(sql,Long.class,args),0L); }
    static int pageNumber(int requested, int limit, long total) {
        if (requested < 1 || limit < 1 || limit > 40) throw new RenException("页码须大于 0，每页条数须为 1—40");
        return (int)Math.min(requested,Math.max(1,(total+limit-1)/limit));
    }
    void prepareReports(List<Map<String,Object>> reports) {
        reports.forEach(r -> {
            Object body = decode(r.remove("body_json"));
            if (restrictedSession(r.get("session_id").toString(), user()))
                body = Map.of("restricted", true, "observations", List.of(), "parentSuggestions", List.of("本次有需指定安全联系人核实的支持事项。"), "childActivities", List.of(), "limitations", List.of("根据安全联系人范围，本账号不展示本次细节。"));
            else if (body instanceof Map<?,?> detail && number(detail.get("schemaVersion")) == MonitorReportDetail.VERSION) {
                List<Map<String,Object>> events=db.queryForList("SELECT * FROM (SELECT id,role,content,correction,created_at FROM ai_monitor_event WHERE session_id=? AND excluded=0 ORDER BY created_at DESC,id DESC LIMIT 120) recent ORDER BY created_at,id",r.get("session_id"));
                Map<String,Object> safeDetail=new LinkedHashMap<>(); detail.forEach((k,v)->safeDetail.put(k.toString(),v));
                safeDetail.remove("calendarClues");
                MonitorAnalysisClient.ground(safeDetail,MonitorAnalysisClient.evidenceWindow(events).messages());
                body=safeDetail;
            }
            r.put("body", body);
        });
    }
    public Object reports(String childId,int page,int limit,String anchor){return reports(childId,page,limit,anchor,null,0);}
    public Object reports(String childId,int page,int limit,String anchor,String ageStage){return reports(childId,page,limit,anchor,ageStage,0);}
    public Object reports(String childId,int page,int limit,String anchor,String ageStage,int days){
        var c=child(childId,false);
        List<Object> args=new ArrayList<>(List.of(childId));
        String from=REPORT_FROM+ChildAgeStages.where("s",ChildAgeStages.resolve(c,ageStage))+MonitorWindow.where("r.created_at",days,args);
        long total=count("SELECT COUNT(*)"+from,args.toArray());
        page=pageNumber(page,limit,total);
        if(anchor!=null&&!anchor.isBlank()){
            var exact=new ArrayList<>(args);exact.add(anchor);
            Map<String,Object> current=one("SELECT r.id,r.created_at"+from+" AND r.id=?",exact.toArray());
            if(current!=null){
                var aheadArgs=new ArrayList<>(args);aheadArgs.add(current.get("created_at"));aheadArgs.add(current.get("created_at"));aheadArgs.add(anchor);
                long ahead=count("SELECT COUNT(*)"+from+" AND (r.created_at>? OR (r.created_at=? AND r.id>?))",aheadArgs.toArray());
                page=pageNumber((int)(ahead/limit+1),limit,total);
            }
        }
        var values=new ArrayList<>(args);values.add(limit);values.add((long)(page-1)*limit);
        List<Map<String,Object>> list=db.queryForList("SELECT r.*,s.job_state"+from+" ORDER BY r.created_at DESC,r.id DESC LIMIT ? OFFSET ?",values.toArray());
        prepareReports(list);return Map.of("list",list,"total",total,"page",page,"limit",limit);
    }
    public Object sessions(String childId,int page,int limit){return sessions(childId,page,limit,null,"all",0);}
    public Object sessions(String childId,int page,int limit,String ageStage){return sessions(childId,page,limit,ageStage,"all",0);}
    public Object sessions(String childId,int page,int limit,String ageStage,String filter){return sessions(childId,page,limit,ageStage,filter,0);}
    private static final String SESSION_WORK=" AND revision>0 AND job_state IN ('IDLE','PENDING','RUNNING','ERROR')";
    public Object sessions(String childId,int page,int limit,String ageStage,String filter,int days){
        var c=child(childId,false);
        if(!Set.of("all","work","content").contains(filter))throw new RenException("会话筛选项无效");
        List<Object> args=new ArrayList<>(List.of(childId));
        String from=" FROM ai_monitor_session WHERE child_id=?"+ChildAgeStages.where("",ChildAgeStages.resolve(c,ageStage))+MonitorWindow.where("created_at",days,args);
        long all=count("SELECT COUNT(*)"+from,args.toArray()),work=count("SELECT COUNT(*)"+from+SESSION_WORK,args.toArray());
        String selection="work".equals(filter)?SESSION_WORK:"content".equals(filter)?" AND revision>0":"";
        long total="work".equals(filter)?work:"content".equals(filter)?count("SELECT COUNT(*)"+from+selection,args.toArray()):all;
        page=pageNumber(page,limit,total);
        var values=new ArrayList<>(args);values.add(limit);values.add((long)(page-1)*limit);
        String report=",(SELECT r.id FROM ai_monitor_report r WHERE r.session_id=ai_monitor_session.id AND r.source_revision=ai_monitor_session.revision ORDER BY r.created_at DESC,r.id DESC LIMIT 1) AS report_id";
        var list=db.queryForList("SELECT "+SESSION_COLUMNS+report+from+selection+" ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",values.toArray());
        return Map.of("list",list,"total",total,"allTotal",all,"workTotal",work,"page",page,"limit",limit);
    }
    private Map<String,Object> messageAccess(String childId, String sessionId) {
        Map<String, Object> c = child(childId, true);
        if (!flag(c.get("share_evidence"))) throw new RenException("未授权展示对话原文；可在隐私设置调整并向孩子说明");
        require(one("SELECT id FROM ai_monitor_session WHERE id=? AND child_id=?", sessionId, childId));
        if (restrictedSession(sessionId, user())) throw new RenException("本次内容仅指定安全联系人可查看");
        return c;
    }
    public Object messages(String childId, String sessionId, int page, int limit, String anchor) {
        return messages(childId,sessionId,page,limit,anchor,null);
    }
    Object messages(String childId,String sessionId,int page,int limit,String anchor,Timestamp retainedFrom) {
        Map<String,Object> c=messageAccess(childId,sessionId);
        pageNumber(page,limit,0); // Validate before constructing limits or offsets.
        String from=" FROM ai_monitor_event WHERE child_id=? AND session_id=? AND source<>'WRONG_SPEAKER_EXCLUDED'";
        List<Object> args=new ArrayList<>(List.of(childId,sessionId));
        if(retainedFrom!=null){from+=" AND excluded=0 AND created_at>=?";args.add(retainedFrom);}
        long total=count("SELECT COUNT(*)"+from,args.toArray());
        page=pageNumber(page,limit,total);
        if(anchor!=null && !anchor.isBlank()) {
            if(anchor.length()>64) throw new RenException("消息标识过长");
            var exact=new ArrayList<>(args);exact.add(anchor);
            Map<String,Object> target=require(one("SELECT id,created_at"+from+" AND id=?",exact.toArray()));
            var ahead=new ArrayList<>(args);ahead.add(target.get("created_at"));ahead.add(target.get("created_at"));ahead.add(anchor);
            long before=count("SELECT COUNT(*)"+from+" AND (created_at<? OR (created_at=? AND id<?))",ahead.toArray());
            page=pageNumber((int)(before/limit+1),limit,total);
        }
        args.add(limit);args.add((long)(page-1)*limit);
        List<Map<String,Object>> list=db.queryForList("SELECT id,role,content,correction,excluded,source,created_at"+from+" ORDER BY created_at,id LIMIT ? OFFSET ?",args.toArray());
        audit(c.get("family_id").toString(),user(),"CHAT_VIEWED",sessionId);
        return Map.of("list",list,"total",total,"page",page,"limit",limit);
    }
    public Object evidence(String childId, String sessionId) {
        Map<String,Object> c=messageAccess(childId,sessionId);
        audit(c.get("family_id").toString(), user(), "EVIDENCE_VIEWED", sessionId);
        return db.queryForList("SELECT id,role,content,correction,excluded,source,created_at FROM ai_monitor_event WHERE child_id=? AND session_id=? AND source<>'WRONG_SPEAKER_EXCLUDED' ORDER BY created_at,id LIMIT 200", childId, sessionId);
    }
    @Transactional
    public void correct(String childId, String eventId, Map<String, Object> body) {
        Map<String, Object> c = child(childId, true);
        if (!flag(c.get("share_evidence"))) throw new RenException("当前未授权访问对话原文");
        Map<String, Object> event = require(one("SELECT * FROM ai_monitor_event WHERE id=? AND child_id=?", eventId, childId));
        if (restrictedSession(event.get("session_id").toString(), user())) throw new RenException("本次内容仅指定安全联系人可查看");
        String correction = flag(body.get("excluded")) ? null : text(body, "correction", 2000);
        db.update("UPDATE ai_monitor_event SET correction=?,excluded=? WHERE id=?", correction, flag(body.get("excluded")) ? 1 : 0, eventId);
        dirty(event.get("session_id").toString(), 0);
        // A corrected quote invalidates the old report rather than retaining a misleading version.
        db.update("DELETE FROM ai_monitor_report WHERE session_id=?", event.get("session_id"));
        audit(c.get("family_id").toString(), user(), "EVIDENCE_CORRECTED", eventId);
    }
    @Transactional
    public Object plan(String childId, Map<String, Object> body) {
        Map<String, Object> c = child(childId, true);
        if(supportPlans!=null){
            c=require(one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE",childId));
            Map<String,Object> safeBody=new LinkedHashMap<>(body);safeBody.remove("_reviewEvidence");
            if(body.get("basedOnReviewId") instanceof String review&&!review.isBlank()){
                if(periodReviews==null)throw new RenException("阶段回顾服务暂不可用");
                safeBody.put("_reviewEvidence",periodReviews.draftEvidence(c,review,user()));
            }
            return supportPlans.draft(c,safeBody,user());
        }
        String goal = text(body, "goal", 40), style = text(body, "style", 24);
        int days = number(body.getOrDefault("days", 7));
        if (!MonitorPolicy.GOALS.containsKey(goal) || !MonitorPolicy.STYLES.containsKey(style) || days < 1 || days > 14) throw new RenException("请选择适龄目标、风格及 1—14 天期限");
        String planId = id();
        db.update("INSERT INTO ai_monitor_plan(id,child_id,goal,style,days,author_id,age_stage) VALUES(?,?,?,?,?,?,?)", planId, childId, goal, style, days, user(),ChildAgeStages.current(c));
        audit(c.get("family_id").toString(), user(), "PLAN_DRAFTED", planId);
        return Map.of("id", planId);
    }
    @Transactional
    public void publish(String childId, String planId) {
        publish(childId,planId,null);
    }
    @Transactional
    public void publish(String childId, String planId, Integer expectedRevision) {
        Map<String, Object> c = child(childId, true);
        c = require(one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE", childId));
        if (!"ACTIVE".equals(c.get("state"))) throw new RenException("请先启用陪伴观察");
        Map<String, Object> p = require(one("SELECT * FROM ai_monitor_plan WHERE id=? AND child_id=?", planId, childId));
        if(expectedRevision!=null && number(p.get("revision"))!=expectedRevision)throw new RenException("计划内容已更新，请重新审阅后再发布");
        ChildAgeStages.requireCurrent(p,ChildAgeStages.current(c));
        if(supportPlans!=null)supportPlans.validatePublish(c,p,user());
        if(planId.equals(c.get("active_plan_id"))&&"PUBLISHED".equals(p.get("status"))&&p.get("expires_at")!=null&&instant(p.get("expires_at")).isAfter(Instant.now()))return;
        int version = number(c.get("policy_version")) + 1;
        db.update("UPDATE ai_monitor_plan SET status='ARCHIVED' WHERE child_id=? AND status='PUBLISHED'", childId);
        db.update("UPDATE ai_monitor_plan SET status='PUBLISHED',version=?,published_at=?,expires_at=? WHERE id=?", version, now(), after(number(p.get("days")) * 86400), planId);
        db.update("UPDATE ai_monitor_child SET active_plan_id=?,policy_version=?,updated_at=? WHERE id=?", planId, version, now(), childId);
        if(supportPlans!=null)supportPlans.published(planId);
        audit(c.get("family_id").toString(), user(), "PLAN_PUBLISHED", planId);
    }
    @Transactional
    public void pausePlan(String childId) {
        Map<String, Object> c = child(childId, true);
        c = require(one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE", childId));
        db.update("UPDATE ai_monitor_plan SET status='PAUSED' WHERE child_id=? AND status='PUBLISHED'", childId);
        db.update("UPDATE ai_monitor_child SET active_plan_id=NULL,policy_version=policy_version+1 WHERE id=?", childId);
        audit(c.get("family_id").toString(), user(), "PLAN_PAUSED", childId);
    }
    @Transactional
    public void feedback(String childId, Map<String, Object> body) {
        Map<String, Object> c = child(childId, true);
        String reportId = body.get("reportId") instanceof String s && !s.isBlank() ? s : null;
        String stage=ChildAgeStages.resolve(c,body.get("ageStage") instanceof String selected ? selected : "current");
        if (stage == null) stage=ChildAgeStages.current(c);
        String sessionId=null;
        if (reportId != null) {
            var source=require(one("SELECT s.id,s.age_stage"+REPORT_FROM+" AND r.id=?",childId,reportId));
            sessionId=source.get("id").toString();
            if (restrictedSession(sessionId,user())) throw new RenException("本次内容仅指定安全联系人可查看");
            stage=source.get("age_stage").toString();
        }
        db.update("INSERT INTO ai_monitor_feedback(id,child_id,session_id,actor_id,content,age_stage) VALUES(?,?,?,?,?,?)", id(), childId, sessionId, user(), text(body, "content", 1000),stage);
        audit(c.get("family_id").toString(), user(), "FEEDBACK_ADDED", childId);
    }
    @Transactional
    public void alert(String childId, String alertId, Map<String, Object> body) {
        child(childId, true);
        require(one("SELECT id FROM ai_monitor_alert WHERE id=? AND child_id=? AND recipient_id=?", alertId, childId, user()));
        if (flag(body.get("acknowledged")))
            db.update("UPDATE ai_monitor_alert SET status='ACKNOWLEDGED',read_at=COALESCE(read_at,?),acknowledged_at=?,acknowledged_by=?,note=? WHERE id=?", now(), now(), user(), text(body, "note", 500), alertId);
        else db.update("UPDATE ai_monitor_alert SET status=IF(status='UNREAD','READ',status),read_at=COALESCE(read_at,?) WHERE id=?", now(), alertId);
    }
    @Transactional
    public void handleAttention(String childId, String attentionId, Map<String,Object> body) {
        var child=child(childId,true);
        attention.update(childId,attentionId,user(),text(body,"status",16),text(body,"expectedStatus",16));
        audit(child.get("family_id").toString(),user(),"ATTENTION_STATUS_UPDATED",attentionId);
    }
    @Transactional
    public void requestReport(String childId, String sessionId) {
        Map<String, Object> c = child(childId, true);
        if (!"ACTIVE".equals(c.get("state"))) throw new RenException("观察已暂停，不再向模型发送数据");
        Map<String,Object> session=require(one("SELECT id,job_state FROM ai_monitor_session WHERE id=? AND child_id=? AND revision>0 FOR UPDATE", sessionId, childId));
        if (restrictedSession(sessionId,user())) throw new RenException("本次内容仅指定安全联系人可重新分析");
        if ("RUNNING".equals(session.get("job_state"))) return;
        // Preserve the last valid report and its linked feedback until regeneration succeeds.
        db.update("UPDATE ai_monitor_session SET job_state='PENDING',report_revision=0,attempts=0,error_code=NULL,available_at=? WHERE id=?", now(), sessionId);
        audit(c.get("family_id").toString(),user(),"REPORT_REQUESTED",sessionId);
    }
    @Transactional
    public void erase(String childId, boolean deleteProfile) {
        Map<String, Object> c = child(childId, true);
        c = require(one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE", childId));
        db.update("DELETE FROM ai_monitor_session WHERE child_id=?", childId);
        db.update("DELETE FROM ai_monitor_feedback WHERE child_id=?", childId);
        if(deleteProfile){
            db.update("DELETE FROM ai_pet_reminder WHERE child_id=?",childId);
            db.update("DELETE FROM ai_pet_growth_memory WHERE child_id=?",childId);
            db.update("DELETE FROM ai_pet_followup WHERE child_id=?",childId);
            db.update("DELETE FROM ai_pet_reminder_delivery WHERE child_id=?",childId);
        }else{
            // Observation plans and their follow-ups belong to this erasure.
            // Independently confirmed companion facts/reminders have their own
            // visible erase control and are never silently re-created here.
            db.update("DELETE FROM ai_pet_followup WHERE child_id=? AND plan_id IS NOT NULL",childId);
        }
        db.update("DELETE FROM ai_monitor_attention WHERE child_id=?", childId);
        db.update("DELETE FROM ai_monitor_plan WHERE child_id=?", childId);
        db.update("DELETE FROM ai_monitor_notification WHERE child_id=?",childId);
        db.update("UPDATE ai_monitor_child SET active_plan_id=NULL,state='PAUSED',cloud_consent=0,policy_version=policy_version+1,updated_at=? WHERE id=?", now(), childId);
        if (deleteProfile) {
            // These sources reference the child tombstone directly, so deleting
            // the learning profile alone does not cascade to them.
            for(String table:List.of("ai_edu_book_assignment","ai_edu_reading_material","ai_edu_word_lesson"))
                db.update("DELETE FROM "+table+" WHERE child_id=?",childId);
            db.update("DELETE FROM ai_edu_offline_pack WHERE child_id=?",childId);
            db.update("DELETE FROM ai_edu_offline_view WHERE child_id=?",childId);
            db.update("DELETE FROM ai_child_age_stage WHERE child_id=?",childId);
            if(pets!=null)pets.eraseInternal(childId);
            db.update("DELETE FROM ai_edu_profile WHERE child_id=?", childId);
            db.update("DELETE FROM ai_monitor_consent WHERE child_id=?", childId);
            db.update("UPDATE ai_monitor_child SET nickname='已删除档案',birth_date='1970-01-01',state='DELETED',safety_contact_id=NULL WHERE id=?", childId);
        }
        audit(c.get("family_id").toString(), user(), deleteProfile ? "PROFILE_DELETED" : "DATA_ERASED", childId);
    }

    public boolean isProtectedAgent(String agentId) {
        return agentId != null && one("SELECT id FROM ai_monitor_child WHERE agent_id=?", agentId) != null;
    }
    public void blockLegacy(String agentId) {
        if (isProtectedAgent(agentId)) throw new RenException("儿童专用智能体的记录请在 AI 监测中按授权查看");
    }
    private Map<String, Object> byDevice(String mac) {
        if(primaryDevices!=null)primaryDevices.requireActive(mac);
        return one("SELECT c.*,d.board AS device_board,d.app_version AS device_app_version FROM ai_monitor_child c JOIN ai_device d ON d.agent_id=BINARY c.agent_id WHERE d.mac_address=? LIMIT 1", mac);
    }
    public Object runtime(String mac) {
        Map<String, Object> c = byDevice(mac);
        if(c==null) return Map.of("protected",false);
        Map<String,Object> result=new LinkedHashMap<>(Map.of("protected",true,"state",c.get("state"),"childId",c.get("id"),"version",c.get("policy_version")));
        adultTestWindow.expiresAt(c,mac).ifPresent(end->result.put("adultTestWindowUntil",end.toString()));
        return result;
    }
    void dirty(String sessionId, int delay) {
        db.update("UPDATE ai_monitor_session SET revision=revision+1,job_state=IF(job_state='RUNNING','RUNNING','PENDING'),attempts=0,error_code=NULL,available_at=?,updated_at=? WHERE id=?", after(delay), now(), sessionId);
    }
    private Map<String, Object> forced(Map<String, Object> c, String message) {
        return Map.of("protected", true, "childId", c.get("id"), "version", c.get("policy_version"), "forcedReply", message, "record", false);
    }
    private Map<String, Object> quietNotice(Map<String, Object> c, String message) {
        Map<String,Object> result = new LinkedHashMap<>(forced(c, ""));
        result.put("silent", true);
        if (!message.isBlank()) result.put("displayNotice", message);
        return result;
    }
    static Map<String,Object> quietWake(Map<String,Object> c) {
        return Map.of("protected",true,"childId",c.get("id"),"version",c.get("policy_version"),
            "record",false,"silent",true,"forcedReply","","wakeListening",true);
    }
    private Map<String,Object> awaitingAssent(Map<String,Object> c,String message){
        var result=quietNotice(c,message);
        // This marker is not observation permission and creates no evidence.
        result.put("observationAwaitingAssent",true);
        return result;
    }
    public static boolean identityChanged(String content){return MonitorCommands.identityChange(content);}
    public static boolean stoppingOrPausing(String content){return MonitorCommands.stop(content)||MonitorCommands.pause(content)||MonitorCommands.interrupt(content);}
    public static boolean confirmsIdentity(String content){return !MonitorCommands.quoted(content)&&MonitorCommands.normalize(content).equals("我是本人");}
    public static boolean identityPending(JdbcTemplate db,String child,String mac){
        // A negative notice version invalidates this device's old notice after
        // an explicit speaker change. Assent remains the ordinary boolean 0.
        return !db.queryForList("SELECT id FROM ai_monitor_session WHERE child_id=? AND device_mac=? AND notice_version=-1 LIMIT 1",child,mac).isEmpty();
    }
    public static void requireIdentity(JdbcTemplate db,Map<String,Object> child,String mac,String external){
        String stage=ChildAgeStages.current(child);
        if(ChildAgeStages.UNKNOWN.equals(stage))throw new RenException("当前年龄资料不可用");
        String childId=child.get("id").toString();
        db.update("UPDATE ai_monitor_session SET assent=0 WHERE child_id=? AND device_mac=?",childId,mac);
        int changed=db.update("UPDATE ai_monitor_session SET notice_version=-1,notice_at=NULL,updated_at=? WHERE child_id=? AND device_mac=? AND external_id=?",now(),childId,mac,external);
        if(changed==0)db.update("INSERT INTO ai_monitor_session(id,child_id,device_mac,external_id,age_stage,notice_version) VALUES(?,?,?,?,?,-1)",id(),childId,mac,external,stage);
    }
    public static void confirmIdentity(JdbcTemplate db,String child,String mac){
        // Identity confirmation never starts observation or deletes evidence.
        db.update("UPDATE ai_monitor_session SET assent=0,notice_version=0,notice_at=NULL,updated_at=? WHERE child_id=? AND device_mac=? AND notice_version=-1",now(),child,mac);
    }
    private Map<String,Object> identityRequired(Map<String,Object> child){
        var result=new LinkedHashMap<>(forced(child,"个人内容已暂停。请本人回来使用时说“我是本人”。"));
        result.put("identityConfirmationRequired",true);result.put("controlReply",true);return result;
    }
    private String sharingNotice(Map<String,Object> c,int age) {
        return "我是 AI 陪伴宠物。聊天会记录，家长能看摘要"+(flag(c.get("share_evidence"))?"和原文":"")
            +"；严重安全信号会生成站内提醒，需要联系人打开查看。"
            +(flag(consentScope(c).get("growthAttention"))?"反复提到的困难也可能生成关注提醒。":"")
            +"可以说暂停记录或先不聊。"+(age<=5?"请和家长一起使用。":"");
    }
    static boolean canResume(Map<String,Object> previous, int version, Instant at) {
        if(previous==null || !flag(previous.get("assent")) || number(previous.get("notice_version"))!=version) return false;
        try {
            return instant(previous.get("updated_at")).plusSeconds(120).isAfter(at);
        } catch(RuntimeException error) { return false; }
    }

    private boolean hasStartedConversation(Map<String,Object> session) {
        return flag(session.get("assent")) || one("""
            SELECT id FROM ai_monitor_audit WHERE object_id=?
            AND action IN ('CHILD_ASSENT','WAKE_START','REST_RESUME_CHILD_ASSENT','REST_RESUME_GUARDIAN_POLICY') LIMIT 1
            """, session.get("id")) != null;
    }
    @Transactional
    public Object turn(Map<String, Object> body) {
        return withApprovedTurnHistory(prepareTurn(body));
    }

    @Transactional
    public Map<String,Object> prepareTurn(Map<String, Object> body) {
        if (S31OwnerAttribution.applies(body.get("mac"))) return adultOwnerTurn(body);
        return prepareHouseholdTurn(body);
    }

    private Map<String,Object> adultOwnerTurn(Map<String,Object> body) {
        Map<String,Object> quiet = Map.of("protected",true,"record",false,"silent",true,"forcedReply","");
        if ("WAKE".equals(body.get("source"))) return quiet;
        var authorization = S31OwnerAttribution.verify(db,body);
        if (authorization == null) return quiet;
        var child = byDevice(text(body,"mac",64));
        if (child == null) return quiet;
        String content = MonitorCommands.afterInterruption(text(body,"content",2000));
        boolean owner = authorization.voiceprint();
        boolean urgent = owner && Set.of("URGENT","SAFE_CONTACT").contains(MonitorPolicy.risk(content));
        var control = SpeechIntents.sessionControl(content);
        var result = new LinkedHashMap<String,Object>();
        result.put("protected",true);
        result.put("record",false);
        result.put(owner ? "adultOwnerTurn" : "anonymousVoiceTurn",true);
        result.put("voiceModeVersion",authorization.version());
        // These two fields select the current content rules. No child event or child history is opened.
        result.put("childId",child.get("id"));
        result.put("version",child.get("policy_version"));
        result.put("eventId",body.get("eventId"));
        result.put("inputText",content);
        if (urgent) {
            result.put("forcedReply",MonitorPolicy.safetyReply());
        } else if (!"ACTIVE".equals(child.get("state")) || !flag(child.get("cloud_consent"))) {
            result.put("forcedReply","陪伴目前已暂停，请检查已有授权。");
        } else if (control != null || MonitorCommands.interrupt(content)) {
            result.put("controlReply",true);
            result.put("forcedReply","");
            if (control != null) result.put("controlIntent",control.name());
            if (control != SpeechIntents.SessionControl.STANDBY) result.put("silent",true);
            if (control == SpeechIntents.SessionControl.END_CHAT) result.put("closeAfterReply",true);
        } else {
            var deviceAction = owner ? MonitorCommands.device(content,body.get("controlContext")) : null;
            if (deviceAction != null) {
                result.put("controlReply",true);
                result.put("forcedReply","");
                result.put("deviceAction",deviceAction);
            } else {
                result.put("ephemeralChat",true);
                result.put("prompt",MonitorPolicy.prompt(age(child),null,null) +
                        MonitorPolicy.facts(body.get("assistantName") instanceof String name ? name : null));
            }
        }
        return owner ? applyOwnerPractice(body,result) : result;
    }
    private Map<String,Object> applyOwnerPractice(Map<String,Object> body,Map<String,Object> result) {
        if(supportPlans!=null && Boolean.TRUE.equals(result.get("ephemeralChat")) && Boolean.TRUE.equals(body.get("devicePlanCapable"))){
            var c=byDevice(text(body,"mac",64));
            if(c!=null)supportPlans.ownerPractice(c,body,Objects.toString(result.get("inputText"),""),result);
        }
        return result;
    }

    private Map<String,Object> prepareHouseholdTurn(Map<String, Object> body) {
        String mac = text(body, "mac", 64), external = text(body, "sessionId", 80), eventId = text(body, "eventId", 64), content = text(body, "content", 2000);
        if (!ID.matcher(eventId).matches()) throw new RenException("消息标识无效");
        content=MonitorCommands.afterInterruption(content);
        Map<String, Object> c = byDevice(mac);
        if (c == null) return Map.of("protected", false);
        String deviceBoard=String.valueOf(c.get("device_board")), deviceVersion=String.valueOf(c.get("device_app_version"));
        long lockStart = System.nanoTime();
        c = require(one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE", c.get("id")));
        LOG.info("MONITOR_TURN_LOCK eventId={} lockReadMs={}", eventId, (System.nanoTime()-lockStart)/1_000_000);
        String childId = c.get("id").toString();
        String risk = MonitorPolicy.risk(content);
        boolean urgent = Set.of("URGENT","SAFE_CONTACT").contains(risk);
        boolean wake = "WAKE".equals(body.get("source")) && !urgent;
        var sessionControl = SpeechIntents.sessionControl(content);
        if (sessionControl == SpeechIntents.SessionControl.STANDBY) {
            Map<String,Object> standby = new LinkedHashMap<>(forced(c, ""));
            standby.put("controlIntent", sessionControl.name());
            standby.put("controlReply", true);
            return standby;
        }
        if (sessionControl == SpeechIntents.SessionControl.END_CHAT) {
            db.update("UPDATE ai_monitor_session SET assent=0 WHERE child_id=? AND device_mac=?", childId, mac);
            String goodbye = MonitorCommands.normalize(content).contains("关机") || MonitorCommands.normalize(content).equals("关闭")
                ? "进入待机。想继续时可以再唤醒我；完全断电请使用电源开关。" : "先待机。想聊时再叫我。";
            Map<String,Object> stopped = new LinkedHashMap<>(forced(c, goodbye));
            stopped.put("controlIntent", sessionControl.name());
            stopped.put("closeAfterReply", true);
            stopped.put("controlReply", true);
            return stopped;
        }
        if(MonitorCommands.interrupt(content)) {
            Map<String,Object> interrupted=new LinkedHashMap<>(forced(c,""));
            interrupted.put("controlReply",true);interrupted.put("silent",true);
            return interrupted;
        }
        Map<String,Object> deviceAction = MonitorCommands.device(content,body.get("controlContext"));
        // Older SparkBot 2.5.3 changes a stored value while PA/backlight share
        // GPIO 46. Only the authenticated voice service's live MCP capability
        // enables the board-specific display dimmer; old firmware stays blocked.
        if(deviceAction!=null && deviceAction.get("kind").toString().startsWith("BRIGHTNESS") && "esp-sparkbot".equals(deviceBoard) && "2.5.3".equals(deviceVersion)
            && !"display-v1".equals(body.get("brightnessControl")))
            deviceAction=Map.of("kind","INFO","reply","这台设备当前固件还不能稳定调节屏幕亮度，暂时保留原亮度。音量和拍照仍可使用。");
        if (deviceAction != null && !"CAMERA".equals(deviceAction.get("kind")) && !Set.of("URGENT","SAFE_CONTACT").contains(risk)) {
            if("CAMERA_STOP".equals(deviceAction.get("kind"))&&cameraPreviews!=null)
                cameraPreviews.getObject().stopDevice(text(body,"mac",64));
            Map<String,Object> control = new LinkedHashMap<>(forced(c,""));
            control.put("deviceAction",deviceAction);
            control.put("controlReply",true);
            return control;
        }
        if(identityChanged(content)&&Set.of("ACTIVE","PAUSED","EDUCATION_ONLY").contains(c.get("state"))){
            if(ChildAgeStages.UNKNOWN.equals(ChildAgeStages.current(c)))
                return forced(c,urgent?MonitorPolicy.safetyReply():"当前年龄资料不可用，请监护人检查设置。");
            var identity=identityRequired(c);
            try{requireIdentity(db,c,mac,external);}
            catch(RuntimeException error){
                if(!urgent)throw error;
                identity.put("closeAfterReply",true);identity.put("identityPersistenceUnconfirmed",true);
            }
            if(urgent)identity.put("forcedReply",MonitorPolicy.safetyReply());
            return identity;
        }
        if (wake && (!"ACTIVE".equals(c.get("state")) || !flag(c.get("cloud_consent")))) return quietWake(c);
        if (!"ACTIVE".equals(c.get("state")) || !flag(c.get("cloud_consent")))
            return forced(c, Set.of("URGENT", "SAFE_CONTACT").contains(risk) ? MonitorPolicy.safetyReply() : "陪伴观察目前已暂停。请和监护人一起检查设置，需要帮助时也可以找身边信任的大人。");
        int childAge;
        try { childAge = age(c); } catch (RenException e) { return wake ? quietWake(c) : forced(c, urgent ? MonitorPolicy.safetyReply() : "当前档案已超出支持年龄，请由监护人检查设置。"); }
        if (MonitorCommands.pause(content)) {
            db.update("UPDATE ai_monitor_child SET state='PAUSED',policy_version=policy_version+1 WHERE id=?", childId);
            db.update("UPDATE ai_monitor_session SET assent=0 WHERE child_id=?", childId);
            audit(c.get("family_id").toString(), null, "CHILD_PAUSED", childId);
            return forced(c, "已经暂停记录和陪伴观察。另行开启的学习和陪伴仍按各自设置使用；恢复观察需要和监护人一起确认。");
        }
        if(identityPending(db,childId,mac)){
            if (wake) return quietWake(c);
            if(Set.of("URGENT","SAFE_CONTACT").contains(risk))return forced(c,MonitorPolicy.safetyReply());
            if(confirmsIdentity(content)){
                confirmIdentity(db,childId,mac);var confirmed=quietNotice(c,"");
                confirmed.put("identityConfirmed",true);return confirmed;
            }
            return identityRequired(c);
        }
        Map<String, Object> s = one("SELECT * FROM ai_monitor_session WHERE child_id=? AND external_id=?", childId, external);
        if(s==null) {
            Map<String,Object> previous=one("SELECT * FROM ai_monitor_session WHERE child_id=? AND device_mac=? ORDER BY updated_at DESC,id DESC LIMIT 1",childId,mac);
            if(canResume(previous,number(c.get("policy_version")),Instant.now())) {
                // Keep the current consent and evidence across a brief transport reconnect.
                db.update("UPDATE ai_monitor_session SET external_id=?,updated_at=? WHERE id=?",external,now(),previous.get("id"));
                s=previous;
                audit(c.get("family_id").toString(),null,"SESSION_RESUMED",s.get("id").toString());
            }
        }
        if (s == null) {
            String sessionId = id();
            db.update("INSERT INTO ai_monitor_session(id,child_id,device_mac,external_id,age_stage) VALUES(?,?,?,?,?)", sessionId, childId, mac, external,ChildAgeStages.current(c));
            s = require(one("SELECT * FROM ai_monitor_session WHERE id=?", sessionId));
        }
        if (!mac.equals(s.get("device_mac"))) throw new RenException("会话设备不匹配");
        String sessionId = s.get("id").toString();
        if (!flag(s.get("assent")) && wake && wakeStartEnabled(childId)) {
            // A guardian-selected wake-start mode is distinct from verbal child
            // assent. Audit that source explicitly.
            if (hasStartedConversation(s)) db.update("UPDATE ai_monitor_session SET assent=1,notice_at=?,notice_version=?,updated_at=? WHERE id=?",now(),c.get("policy_version"),now(),sessionId);
            else { db.update("UPDATE ai_monitor_session SET assent=1,notice_at=?,notice_version=?,created_at=?,updated_at=? WHERE id=?",now(),c.get("policy_version"),now(),now(),sessionId); s.put("created_at",now()); }
            s.put("assent",1);s.put("notice_version",c.get("policy_version"));
            audit(c.get("family_id").toString(),null,"WAKE_START",sessionId);
            db.update("UPDATE ai_monitor_session SET sharing_notice_version=? WHERE id=?",c.get("sharing_version"),sessionId);
            // This is the existing guardian-selected mode, not evidence that
            // the child heard a notice. Open listening without a new preamble.
            return quietWake(c);
        }
        if (wake) return quietWake(c);
        if (!flag(s.get("assent"))) {
            String remainder=MonitorCommands.assentRemainder(content);
            if(MonitorCommands.declineAssent(content)) {
                Map<String,Object> declined=new LinkedHashMap<>(forced(c,"先不聊。想聊时再叫我。"));
                declined.put("closeAfterReply",true);declined.put("controlReply",true);return declined;
            }
            if (s.get("notice_at") != null && number(s.get("notice_version")) == number(c.get("policy_version")) && remainder!=null) {
                if (hasStartedConversation(s)) db.update("UPDATE ai_monitor_session SET assent=1,updated_at=? WHERE id=?", now(), sessionId);
                else { db.update("UPDATE ai_monitor_session SET assent=1,created_at=?,updated_at=? WHERE id=?", now(), now(), sessionId); s.put("created_at",now()); }
                s.put("assent",1);
                audit(c.get("family_id").toString(), null, "CHILD_ASSENT", sessionId);
                if(remainder.isBlank()) {
                    Map<String,Object> started=new LinkedHashMap<>(forced(c,""));
                    started.put("silent",true);started.put("controlReply",true);return started;
                }
                content=remainder;
                deviceAction=MonitorCommands.device(content,body.get("controlContext"));
                if(deviceAction!=null && deviceAction.get("kind").toString().startsWith("BRIGHTNESS") && "esp-sparkbot".equals(deviceBoard) && "2.5.3".equals(deviceVersion) && !"display-v1".equals(body.get("brightnessControl")))
                    deviceAction=Map.of("kind","INFO","reply","这台设备当前固件还不能稳定调节屏幕亮度，暂时保留原亮度。音量和拍照仍可使用。");
                risk=MonitorPolicy.risk(content);
            } else {
            if(Set.of("URGENT","SAFE_CONTACT").contains(risk)) return forced(c,MonitorPolicy.safetyReply());
            if(s.get("notice_at") != null && number(s.get("notice_version")) == number(c.get("policy_version")))
                return deviceAction != null ? quietNotice(c,"拍照需要先开始陪伴。") : awaitingAssent(c,"");
            db.update("UPDATE ai_monitor_session SET notice_at=?,notice_version=? WHERE id=?",now(),c.get("policy_version"),sessionId);
            db.update("UPDATE ai_monitor_session SET sharing_notice_version=? WHERE id=?",c.get("sharing_version"),sessionId);
            String notice="观察记录尚未开始，仍待你同意。同意开启观察后，家长能看摘要"+(flag(c.get("share_evidence"))?"和原文":"")
                +"；严重安全信号会生成站内提醒，需要联系人打开查看。"
                +(flag(consentScope(c).get("growthAttention"))?"反复提到的困难也可能生成关注提醒。":"")
                +"普通陪伴按家长另行授权使用，不会因此进入观察记录。若想开启观察记录，可以说开始陪伴；随时可以说先不聊。"
                +(childAge<=5?"请和家长一起使用。":"");
            return deviceAction==null ? awaitingAssent(c,notice) : quietNotice(c,notice);
            }
        }
        if(!Set.of("URGENT","SAFE_CONTACT").contains(risk)&&number(s.get("sharing_notice_version"))!=number(c.get("sharing_version"))) {
            db.update("UPDATE ai_monitor_session SET sharing_notice_version=? WHERE id=?",c.get("sharing_version"),sessionId);
            return quietNotice(c,sharingNotice(c,childAge));
        }
        if(deviceAction != null && !Set.of("URGENT","SAFE_CONTACT").contains(risk)) {
            Map<String,Object> control = new LinkedHashMap<>(forced(c,""));
            control.put("deviceAction",deviceAction);control.put("controlReply",true);
            return control;
        }
        Map<String, Object> old = one("SELECT child_id,session_id,content FROM ai_monitor_event WHERE id=?", eventId);
        if (old != null && (!childId.equals(old.get("child_id")) || !sessionId.equals(old.get("session_id")) || !content.equals(old.get("content")))) throw new RenException("重复消息标识不匹配");
        if (old == null) {
            db.update("INSERT INTO ai_monitor_event(id,child_id,session_id,role,content,policy_version) VALUES(?,?,?,'CHILD',?,?)", eventId, childId, sessionId, content, c.get("policy_version"));
            dirty(sessionId, 60);
            if (Set.of("URGENT", "SAFE_CONTACT", "REVIEW").contains(risk))
                db.update("INSERT INTO ai_monitor_alert(id,child_id,event_id,recipient_id,level,category) VALUES(?,?,?,?,?,?)", id(), childId, eventId, c.get("safety_contact_id"), "REVIEW".equals(risk) ? "REVIEW" : "URGENT", risk);
            else if (attention != null) {
                var signal=MonitorAttention.classify(content,risk);
                if (signal != null && flag(consentScope(c).get("growthAttention")))
                    attention.record(c,s.get("age_stage").toString(),eventId,signal);
            }
        }
        Map<String, Object> p = c.get("active_plan_id") == null ? null : one("SELECT goal,style,spec_json FROM ai_monitor_plan WHERE id=? AND child_id=? AND status='PUBLISHED' AND expires_at>? AND age_stage=?", c.get("active_plan_id"), childId, now(),ChildAgeStages.current(c));
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("protected", true); result.put("record", true); result.put("childId", childId);
        result.put("sessionId", sessionId); result.put("eventId", eventId); result.put("version", c.get("policy_version"));
        result.put("inputText",content);
        result.put("prompt", MonitorPolicy.prompt(childAge, p == null || p.get("spec_json")!=null ? null : p.get("goal").toString(), p == null ? null : p.get("style").toString()) + MonitorPolicy.facts(body.get("assistantName") instanceof String name ? name : null));
        if (Set.of("URGENT", "SAFE_CONTACT").contains(risk)) result.put("forcedReply", MonitorPolicy.safetyReply());
        if(supportPlans!=null)supportPlans.turnFromDevice(c,s,eventId,content,old!=null,result,body);
        return result;
    }

    Map<String,Object> withApprovedTurnHistory(Map<String,Object> result) {
        if (!Boolean.TRUE.equals(result.get("record"))) return result;
        // Observation records remain available to reports, including declined
        // turns. Model context restores only complete, explicitly approved pairs.
        // Recheck the live scope after the capture transaction has committed.
        List<Map<String,Object>> recent=db.queryForList("""
            SELECT c.id AS userId,c.content AS userContent,r.id AS assistantId,r.content AS assistantContent
            FROM ai_monitor_event c JOIN ai_monitor_event r
              ON r.id=CONCAT('r_',c.id) AND r.child_id=c.child_id
              AND r.session_id=c.session_id AND r.policy_version=c.policy_version
            WHERE c.child_id=? AND c.session_id=? AND c.policy_version=? AND c.id<>?
              AND c.role='CHILD' AND r.role='ASSISTANT' AND r.source='REVIEW_APPROVED'
              AND c.excluded=0 AND r.excluded=0
              AND NULLIF(TRIM(c.correction),'') IS NULL AND NULLIF(TRIM(r.correction),'') IS NULL
              AND EXISTS (
                SELECT 1 FROM ai_monitor_session live
                JOIN ai_monitor_child profile ON profile.id=live.child_id
                WHERE live.id=c.session_id AND live.child_id=c.child_id AND live.assent=1
                  AND profile.state='ACTIVE' AND profile.cloud_consent=1 AND profile.policy_version=c.policy_version
              )
            ORDER BY c.created_at DESC,c.id DESC LIMIT 12
            """,result.get("childId"),result.get("sessionId"),result.get("version"),result.get("eventId"));
        result.put("history",approvedModelHistory(recent));
        result.put("historyReviewApprovedOnly",true);
        return result;
    }
    public Object authorizeDevice(Map<String,Object> body) {
        String mac=text(body,"mac",64), external=text(body,"sessionId",80);
        Map<String,Object> c=byDevice(mac);
        Object childId=body.get("childId");
        if(c==null) return Map.of("protected",false,"allowed",childId==null);
        if(body.containsKey("childId")&&!Objects.equals(c.get("id"),childId))return Map.of("protected",true,"allowed",false);
        boolean allowed="CAMERA".equals(body.get("kind")) && "ACTIVE".equals(c.get("state")) && flag(c.get("cloud_consent"))
            && number(body.get("version"))==number(c.get("policy_version"));
        Map<String,Object> s=one("SELECT assent FROM ai_monitor_session WHERE child_id=? AND device_mac=? AND external_id=?",c.get("id"),mac,external);
        try {
            age(c);
            allowed=allowed && s!=null && flag(s.get("assent"));
        }
        catch(RuntimeException e){allowed=false;}
        return Map.of("protected",true,"allowed",allowed);
    }
    @Transactional
    public void reply(Map<String, Object> body) {
        if (S31OwnerAttribution.applies(body.get("mac"))) return;
        householdReply(body);
    }
    private void householdReply(Map<String,Object> body) {
        String source=reviewReplySource(body);
        String mac = text(body, "mac", 64), eventId = text(body, "eventId", 64);
        if (!ID.matcher(eventId).matches()) throw new RenException("消息标识无效");
        Map<String, Object> c = byDevice(mac);
        if (c == null || !"ACTIVE".equals(c.get("state"))) return;
        c = require(one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE", c.get("id")));
        if (!"ACTIVE".equals(c.get("state"))) return;
        Map<String, Object> event = require(one("SELECT e.* FROM ai_monitor_event e JOIN ai_monitor_session s ON s.id=e.session_id WHERE e.id=? AND e.child_id=? AND s.device_mac=?", eventId, c.get("id"), mac));
        int version = number(body.get("version"));
        if (version != number(event.get("policy_version"))) throw new RenException("策略版本不匹配");
        String replyId = "r_" + eventId;
        if (replyId.length() > 64) throw new RenException("消息标识过长");
        if (one("SELECT id FROM ai_monitor_event WHERE id=?", replyId) == null) {
            db.update("INSERT INTO ai_monitor_event(id,child_id,session_id,role,content,policy_version,source) VALUES(?,?,?,'ASSISTANT',?,?,?)", replyId, c.get("id"), event.get("session_id"), text(body, "content", 2000), version,source);
            dirty(event.get("session_id").toString(), 60);
        }
        db.update("UPDATE ai_monitor_session SET applied_version=? WHERE id=?", version, event.get("session_id"));
    }
    static String reviewReplySource(Map<String,Object> body) {
        if(!body.containsKey("reviewDecision"))return "GENERATED_REPLY";
        return switch(body.get("reviewDecision") instanceof String decision?decision:"") {
            case "ALLOW" -> "REVIEW_APPROVED";
            case "BLOCK" -> "SAFETY_BLOCK_REPLY";
            case "CLARIFY" -> "SAFETY_CLARIFY_REPLY";
            case "UNAVAILABLE" -> "SAFETY_UNAVAILABLE_REPLY";
            case "HELP" -> "SAFETY_HELP_REPLY";
            default -> throw new RenException("审核决策无效");
        };
    }
    static List<Map<String,String>> approvedModelHistory(List<Map<String,Object>> newestPairs) {
        List<Map<String,String>> history=new ArrayList<>();
        // The query binds both sides to the current child/session/version and
        // excludes orphan, rejected, legacy and corrected records before LIMIT.
        for(int i=Math.min(12,newestPairs.size())-1;i>=0;i--) {
            var pair=newestPairs.get(i);
            if(!(pair.get("userId") instanceof String userId)||!ID.matcher(userId).matches()
                ||!("r_"+userId).equals(pair.get("assistantId"))
                ||!(pair.get("userContent") instanceof String user)||user.isBlank()
                ||!(pair.get("assistantContent") instanceof String assistant)||assistant.isBlank())continue;
            history.add(Map.of("role","user","content",user.substring(0,Math.min(1200,user.length()))));
            history.add(Map.of("role","assistant","content",assistant.substring(0,Math.min(1200,assistant.length()))));
        }
        return List.copyOf(history);
    }
    @Transactional public Object delivery(Map<String,Object> body) {
        if (S31OwnerAttribution.applies(body.get("mac"))) return Map.of("acknowledged",true);
        return householdDelivery(body);
    }
    private Object householdDelivery(Map<String,Object> body) {
        Map<String,Object> c=require(byDevice(text(body,"mac",64)));
        c=require(one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE",c.get("id")));
        supportPlans.receipt(c,body);return Map.of("acknowledged",true);
    }
    public Object auditLog(String familyId) {
        owner(familyId);
        return db.queryForList("SELECT actor_id,action,object_id,created_at FROM ai_monitor_audit WHERE family_id=? ORDER BY created_at DESC LIMIT 100", familyId);
    }
    private boolean restrictedSession(String sessionId, long actor) {
        return one("SELECT a.id FROM ai_monitor_alert a JOIN ai_monitor_event e ON e.id=a.event_id WHERE e.session_id=? AND a.category='SAFE_CONTACT' AND a.recipient_id<>? LIMIT 1", sessionId, actor) != null;
    }
}
