package xiaozhi.modules.monitor;

import java.sql.Timestamp;
import java.time.*;
import java.time.temporal.ChronoUnit;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import xiaozhi.common.exception.RenException;

@Service
@RequiredArgsConstructor
public class MonitorPlanEvidence {
    private final JdbcTemplate db;
    private final MonitorCalendarReports calendar;
    private final MonitorSupportPlans plans;

    record Material(Map<String,Object> input, Map<String,Object> context, Map<String,Object> hashes,
                    Map<String,Map<String,Object>> anchors) {}

    static void requireAccess(Map<String,Object> child) {
        if (!"ACTIVE".equals(child.get("state")) || !MonitorService.flag(child.get("cloud_consent"))
                || !MonitorService.flag(child.get("share_evidence"))) {
            throw new RenException("当前授权不足以引用聊天原话生成方案。可查看已有摘要，或手动制定草稿。");
        }
    }
    Material collect(Map<String,Object> child, long actor, LocalDate day, String event, String report) {
        requireAccess(child);
        String id = child.get("id").toString(), stage = ChildAgeStages.current(child);
        Instant cutoff = Instant.now().minus(MonitorService.number(child.get("retention_days")), ChronoUnit.DAYS);
        if (day.isAfter(LocalDate.now(ChildAgeStages.ZONE)) || day.isBefore(cutoff.atZone(ChildAgeStages.ZONE).toLocalDate()))
            throw new RenException("所选日期超出可用资料范围");
        Map<String,Object> sessions = new LinkedHashMap<>(), hashes = new LinkedHashMap<>();
        Map<String,Map<String,Object>> anchors = new LinkedHashMap<>();
        Map<String,List<String>> periods = new HashMap<>();
        List<Object> summaries = new ArrayList<>();
        long oldest = Long.MAX_VALUE;
        for (String period : List.of("day","month")) {
            String date = period.equals("day") ? day.toString() : YearMonth.from(day).toString();
            var result = calendar.report(id,stage,period,date);
            if (!Boolean.TRUE.equals(result.get("canRead"))) throw new RenException("原话授权已变化");
            String label = date + (period.equals("day") ? " 日报" : " 月报");
            summaries.add(Map.of("name",label,"summary",result.get("summary"),"counts",result.get("counts")));
            for (Object value : (List<?>)result.get("segments")) {
                if (!(value instanceof Map<?,?> row)) continue;
                sessions.put(row.get("sessionId").toString(),row.get("sourceRevision"));
                periods.computeIfAbsent(row.get("eventId").toString(),k->new ArrayList<>()).add(label);
                long time = LocalDateTime.parse(row.get("day")+"T"+row.get("time")).atZone(ChildAgeStages.ZONE).toEpochSecond();
                oldest = Math.min(oldest,time);
            }
        }
        String from = """
            FROM ai_monitor_event e JOIN ai_monitor_session s ON s.id=e.session_id AND s.child_id=e.child_id
            LEFT JOIN ai_monitor_report r ON r.session_id=s.id AND r.child_id=s.child_id AND r.source_revision=s.revision
            WHERE e.child_id=? AND s.assent=1 AND e.excluded=0 AND e.source<>'WRONG_SPEAKER_EXCLUDED'
            AND e.created_at>=? AND e.created_at<? AND NOT EXISTS(
              SELECT 1 FROM ai_monitor_alert a JOIN ai_monitor_event x ON x.id=a.event_id
              WHERE x.session_id=s.id AND (a.category='SAFE_CONTACT' OR a.level='URGENT') AND (a.recipient_id<>? OR ?=0))
            """ + ChildAgeStages.where("s",stage);
        Timestamp until = Timestamp.from(day.plusDays(1).atStartOfDay(ChildAgeStages.ZONE).toInstant());
        Timestamp start = Timestamp.from(Collections.max(List.of(cutoff,day.minusDays(30).atStartOfDay(ChildAgeStages.ZONE).toInstant())));
        List<Object> scope=List.of(id,start,until,actor,actor==MonitorService.longNumber(child.get("safety_contact_id"))?1:0);
        var args=new ArrayList<>(scope);args.add(event);args.add(report);
        String columns="SELECT e.id,e.session_id,e.role,e.content,e.correction,e.created_at,s.revision,r.id AS report_id ";
        var rows=db.queryForList(columns+from+
            " ORDER BY CASE WHEN e.id=? THEN 0 WHEN r.id=? THEN 1 ELSE 2 END,e.created_at DESC,e.id DESC LIMIT 48",args.toArray());
        var reportArgs=new ArrayList<>(scope);reportArgs.add(report);
        var recent=db.queryForList("SELECT r.id,s.id AS session_id,s.revision,MIN(e.created_at) AS first_at,MAX(e.created_at) AS last_at "
            +from+" AND r.id IS NOT NULL AND e.role='CHILD' GROUP BY r.id,s.id,s.revision ORDER BY CASE WHEN r.id=? THEN 0 ELSE 1 END,last_at DESC,r.id LIMIT 8",reportArgs.toArray());
        Map<String,List<Map<?,?>>> observations=new LinkedHashMap<>();
        Set<String> cited=new LinkedHashSet<>();
        for(var item:recent){
            String reportId=item.get("id").toString();
            var saved=plans.one("SELECT body_json FROM ai_monitor_report WHERE id=?",reportId);
            if(saved==null)continue;
            sessions.put(item.get("session_id").toString(),item.get("revision"));
            oldest=Math.min(oldest,MonitorService.instant(item.get("first_at")).getEpochSecond());
            List<Map<?,?>> selected=new ArrayList<>();
            if(plans.decode(saved.get("body_json")).get("observations") instanceof List<?> items){
                for(Object value:items){
                    if(selected.size()>=3)break;
                    if(value instanceof Map<?,?> obs && obs.get("evidenceIds") instanceof List<?> ids
                            && !ids.isEmpty() && ids.size()<=8 && cited.size()+ids.size()<=64){
                        selected.add(obs);ids.forEach(key->cited.add(key.toString()));
                    }
                }
            }
            observations.put(reportId,selected);
        }
        if(!cited.isEmpty()){
            var citeArgs=new ArrayList<>(scope);citeArgs.addAll(cited);
            Set<Object> seen=new HashSet<>();rows.forEach(row->seen.add(row.get("id")));
            var extra=db.queryForList(columns+from+" AND e.role='CHILD' AND e.id IN ("+
                String.join(",",Collections.nCopies(cited.size(),"?"))+")",citeArgs.toArray());
            for(var row:extra)if(seen.add(row.get("id")))rows.add(row);
        }
        if ((!event.isEmpty() && rows.stream().noneMatch(r->event.equals(r.get("id")) && "CHILD".equals(r.get("role"))))
                || (!report.isEmpty() && rows.stream().noneMatch(r->report.equals(r.get("report_id")))))
            throw new RenException("所选引用已变化或超出当前可见范围，请重新选择");
        rows.sort(Comparator.comparing((Map<String,Object> r)->MonitorService.instant(r.get("created_at"))).thenComparing(r->r.get("id").toString()));
        Map<String,Map<String,Object>> originals = new LinkedHashMap<>();
        List<Object> dialogue = new ArrayList<>(), reports = new ArrayList<>();
        Map<String,String> aliases = new HashMap<>();
        for (var row : rows) {
            String key=row.get("id").toString(), session=row.get("session_id").toString();
            boolean childTurn="CHILD".equals(row.get("role"));
            String alias=(childTurn?"C":"A")+(dialogue.size()+1);
            String content=Objects.toString(row.get("correction"),row.get("content").toString());
            String time=MonitorService.instant(row.get("created_at")).atZone(ChildAgeStages.ZONE).toLocalDateTime().toString();
            oldest=Math.min(oldest,MonitorService.instant(row.get("created_at")).getEpochSecond());
            sessions.put(session,row.get("revision")); hashes.put(key,plans.sourceHash(content));
            dialogue.add(Map.of("id",alias,"role",row.get("role"),"time",time,"session",session,
                "text",content.substring(0,Math.min(content.length(),480)),"corrected",row.get("correction")!=null));
            if(childTurn) {
                var link=new LinkedHashMap<String,Object>();
                link.put("eventId",key); link.put("sessionId",session); link.put("time",time);
                link.put("corrected",row.get("correction")!=null); link.put("periods",periods.getOrDefault(key,List.of()));
                if(row.get("report_id")!=null) link.put("reportId",row.get("report_id"));
                anchors.put(alias,link); aliases.put(key,alias); originals.put(key,link);
            }
        }
        if(anchors.isEmpty()) throw new RenException("这段时间还没有可引用的孩子表达，请调整日期或手动制定草稿。");
        for(var entry:observations.entrySet()){
            var supported=new ArrayList<Object>();
            for(var obs:entry.getValue()){
                var ids=(List<?>)obs.get("evidenceIds");
                if(!ids.stream().allMatch(k->originals.containsKey(k) && entry.getKey().equals(originals.get(k).get("reportId"))))continue;
                supported.add(Map.of("observation",Objects.toString(obs.get("text"),""),"sources",ids.stream().map(aliases::get).toList()));
            }
            reports.add(Map.of("report",entry.getKey(),"observations",supported,"sourceStatus",
                supported.isEmpty()?"当前范围内没有可核对的观察引用":"观察已与原话核对"));
        }
        var input=new LinkedHashMap<String,Object>();
        input.put("calendar",summaries); input.put("reportedObservations",reports); input.put("dialogue",dialogue);
        if(!event.isBlank()) input.put("selectedEvidence",aliases.get(event));
        if(!report.isBlank()) input.put("selectedReport",report);
        var context=new LinkedHashMap<String,Object>();
        context.put("actor",Long.toString(actor)); context.put("sharing",child.get("sharing_version"));
        context.put("stage",stage); context.put("date",day.toString()); context.put("event",event); context.put("report",report);
        context.put("sessions",sessions); context.put("oldest",oldest);
        context.put("materials",List.of(Map.of("label","日报","count",((Map<?,?>)summaries.get(0)).get("name")),
            Map.of("label","月报","count",((Map<?,?>)summaries.get(1)).get("name")),
            Map.of("label","已生成的报告","count",reports.size()+" 份"),
            Map.of("label","聊天记录","count",anchors.size()+" 条孩子表达")));
        return new Material(input,context,hashes,anchors);
    }

    static boolean current(JdbcTemplate db, Object childId, Map<String,Object> context) {
        var children=db.queryForList("SELECT state,cloud_consent,share_evidence,sharing_version,retention_days,birth_date,family_id,safety_contact_id FROM ai_monitor_child WHERE id=?",childId);
        if(children.isEmpty())return false;
        var c=children.getFirst();
        if(!"ACTIVE".equals(c.get("state")) || !MonitorService.flag(c.get("cloud_consent")) || !MonitorService.flag(c.get("share_evidence"))
            || MonitorService.number(c.get("sharing_version"))!=MonitorService.number(context.get("sharing"))
            || !ChildAgeStages.current(c).equals(context.get("stage"))
            || Instant.now().minus(MonitorService.number(c.get("retention_days")),ChronoUnit.DAYS).getEpochSecond()>MonitorService.longNumber(context.get("oldest")))
            return false;
        Object actor=context.get("actor");
        if(db.queryForList("SELECT user_id FROM ai_monitor_member WHERE family_id=? AND user_id=? AND role IN ('OWNER','GUARDIAN')",c.get("family_id"),actor).isEmpty())return false;
        if(!(context.get("sessions") instanceof Map<?,?> sessions) || sessions.isEmpty())return false;
        var ids=new ArrayList<>(sessions.keySet());
        for(int i=0;i<ids.size();i+=200) {
            var part=ids.subList(i,Math.min(i+200,ids.size()));
            var args=new ArrayList<Object>();args.add(childId);args.addAll(part);args.add(actor);args.add(Objects.toString(c.get("safety_contact_id"),"").equals(actor)?1:0);
            var rows=db.queryForList("SELECT s.id,s.revision FROM ai_monitor_session s WHERE s.child_id=? AND s.assent=1 AND s.id IN ("+
                String.join(",",Collections.nCopies(part.size(),"?"))+") AND NOT EXISTS(SELECT 1 FROM ai_monitor_alert a JOIN ai_monitor_event e ON e.id=a.event_id WHERE e.session_id=s.id AND (a.category='SAFE_CONTACT' OR a.level='URGENT') AND (a.recipient_id<>? OR ?=0))",args.toArray());
            if(rows.size()!=part.size() || rows.stream().anyMatch(r->MonitorService.number(r.get("revision"))!=MonitorService.number(sessions.get(r.get("id")))))return false;
        }
        return true;
    }
}
