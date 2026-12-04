package xiaozhi.modules.monitor;

import java.sql.Timestamp;
import java.time.*;
import java.util.*;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.common.exception.RenException;

/** A view selection never changes the child's birth date or device policy. */
public final class ChildAgeStages {
    public static final String UNKNOWN = "UNCLASSIFIED";
    public static final ZoneId ZONE = ZoneId.of("Asia/Shanghai");
    private static final Map<String,String> LABELS = new LinkedHashMap<>();
    static {
        LABELS.put("3-5", "3—5 岁"); LABELS.put("6-9", "6—9 岁");
        LABELS.put("10-13", "10—13 岁"); LABELS.put("14-17", "14—17 岁");
        LABELS.put("18-20", "18—20 岁（学习）"); LABELS.put(UNKNOWN, "资料待归类");
    }
    private final JdbcTemplate db;
    public ChildAgeStages(JdbcTemplate db) { this.db = db; }
    public static String keyAt(Object birthDate, Object at) {
        try {
            LocalDate birth = LocalDate.parse(birthDate.toString().substring(0,10));
            LocalDate date = at instanceof Timestamp t ? t.toInstant().atZone(ZONE).toLocalDate()
                : at instanceof Instant t ? t.atZone(ZONE).toLocalDate()
                : LocalDate.parse(at.toString().substring(0,10));
            int age = Period.between(birth,date).getYears();
            return age < 3 || age > 20 ? UNKNOWN : age <= 5 ? "3-5" : age <= 9 ? "6-9" : age <= 13 ? "10-13" : age <= 17 ? "14-17" : "18-20";
        } catch (RuntimeException error) { return UNKNOWN; }
    }
    public static String current(Map<String,Object> child) { return keyAt(child.get("birth_date"),LocalDate.now(ZONE)); }
    public String current(String childId) {
        var rows=db.queryForList("SELECT birth_date FROM ai_monitor_child WHERE id=? AND state<>'DELETED'",childId);
        return rows.isEmpty() ? UNKNOWN : current(rows.getFirst());
    }
    public static String validate(String stage) {
        if (!LABELS.containsKey(stage)) throw new RenException("年龄段无效，请重新选择");
        return stage;
    }
    public static String resolve(Map<String,Object> child,String requested) {
        if (requested == null || requested.isBlank()) return null;
        return "current".equals(requested) ? current(child) : validate(requested);
    }
    public static String label(String stage) { return LABELS.getOrDefault(stage, LABELS.get(UNKNOWN)); }
    public static String where(String alias,String stage) {
        // Only server-owned enum values enter SQL. Child/family authorization is separate.
        return stage == null ? "" : " AND " + (alias.isEmpty() ? "" : alias + ".") + "age_stage='" + validate(stage) + "'";
    }
    public static void requireCurrent(Map<String,Object> row, String current) {
        Object stage=row.get("age_stage");
        if(stage!=null && !current.equals(stage)) throw new RenException("这是其他年龄段的历史资料，请在当前年龄段制定新计划");
    }
    public Map<String,Object> describe(Map<String,Object> child,String requested) {
        String active=current(child), selected=resolve(child,requested);
        if(selected==null)selected=active;
        List<Map<String,Object>> notes=db.queryForList("SELECT stage_key,note,revision,updated_at FROM ai_child_age_stage WHERE child_id=?",child.get("id"));
        List<Map<String,Object>> stages=new ArrayList<>();
        for(var entry:LABELS.entrySet()) {
            String key=entry.getKey();
            var saved=notes.stream().filter(n->key.equals(n.get("stage_key"))).findFirst().orElse(Map.of());
            Map<String,Object> item=new LinkedHashMap<>();item.put("key",key);item.put("label",entry.getValue());
            item.put("current",key.equals(active));item.put("note",Objects.toString(saved.get("note"),""));
            item.put("revision",saved.getOrDefault("revision",0));item.put("updated_at",saved.get("updated_at"));
            stages.add(item);
        }
        return Map.of("age_stages",stages,"current_age_stage",active,"selected_age_stage",selected,"historical",!selected.equals(active));
    }
    public Object saveNote(String childId,String stage,String note,int expectedRevision) {
        validate(stage);
        if(note==null || note.length()>1000 || expectedRevision<0) throw new RenException("阶段备注最多1000字，请刷新后重试");
        int changed;
        if(expectedRevision==0) {
            try { changed=db.update("INSERT INTO ai_child_age_stage(child_id,stage_key,note) VALUES(?,?,?)",childId,stage,note.strip()); }
            catch(DuplicateKeyException error) { throw new RenException("阶段资料已被更新，请刷新后再保存"); }
        } else changed=db.update("UPDATE ai_child_age_stage SET note=?,revision=revision+1,updated_at=CURRENT_TIMESTAMP(3) WHERE child_id=? AND stage_key=? AND revision=?",note.strip(),childId,stage,expectedRevision);
        if(changed!=1) throw new RenException("阶段资料已被更新，请刷新后再保存");
        return Map.of("saved",true,"revision",expectedRevision+1);
    }
}
