package xiaozhi.modules.monitor;

import java.sql.Timestamp;
import java.time.*;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.security.user.SecurityUser;

@Service
@RequiredArgsConstructor
public class MonitorCalendarReports {
    private final JdbcTemplate db;
    private final MonitorService monitor;
    private static final ZoneId ZONE=ChildAgeStages.ZONE;
    // Apply to the whole session, including pending counts and all drill-down pages.
    private static final String VISIBILITY="""
         AND NOT EXISTS (SELECT 1 FROM ai_monitor_alert a JOIN ai_monitor_event ar ON ar.id=a.event_id
             WHERE ar.session_id=s.id AND (a.category='SAFE_CONTACT' OR a.level='URGENT')
                 AND (a.recipient_id<>? OR ?=0))
        """;
    private static final String SOURCES="""
         FROM ai_monitor_calendar_segment g JOIN ai_monitor_session s ON s.id=g.session_id AND s.child_id=g.child_id
         JOIN ai_monitor_event e ON e.id=g.event_id AND e.session_id=s.id AND e.child_id=g.child_id
         LEFT JOIN ai_monitor_report r ON r.session_id=s.id AND r.child_id=g.child_id AND r.source_revision=s.revision
         WHERE g.child_id=? AND s.assent=1 AND s.calendar_revision=s.revision AND g.source_revision=s.revision
             AND e.excluded=0 AND e.role='CHILD' AND e.created_at>=?
        """;
    record Range(boolean monthly,LocalDate start,LocalDate end) {
        static Range of(String period,String value){
            try {
                if("month".equals(period)){var d=YearMonth.parse(value).atDay(1);return new Range(true,d,d.plusMonths(1));}
                if("day".equals(period)){var d=LocalDate.parse(value);return new Range(false,d,d.plusDays(1));}
            }catch(DateTimeParseException ignored){ }
            throw new RenException("请选择有效的报告日期或月份");
        }
    }
    record Scope(String child,String stage,long actor,boolean contact,boolean enabled,boolean read,Timestamp cutoff) {
        String guard(){return ChildAgeStages.where("s",stage)+VISIBILITY;}
        List<Object> args(){return new ArrayList<>(List.of(child,cutoff,actor,contact?1:0));}
    }
    private Scope scope(String child,String stage){
        var c=monitor.child(child,false);
        boolean writer=Set.of("OWNER","GUARDIAN").contains(monitor.member(c.get("family_id").toString(),false));
        long actor=SecurityUser.getUserId();
        boolean enabled="ACTIVE".equals(c.get("state"))&&MonitorService.flag(c.get("cloud_consent"));
        return new Scope(child,ChildAgeStages.resolve(c,stage),actor,writer&&MonitorService.longNumber(c.get("safety_contact_id"))==actor,
            enabled,enabled&&writer&&MonitorService.flag(c.get("share_evidence")),
            Timestamp.from(Instant.now().minus(MonitorService.number(c.get("retention_days")),ChronoUnit.DAYS)));
    }
    @Transactional(readOnly=true)
    public Map<String,Object> report(String child,String stage,String period,String date){
        var range=Range.of(period,date);
        var scope=scope(child,stage);
        List<Map<String,Object>> rows=List.of();int pending=0;
        if(scope.enabled()){
            var args=scope.args();args.add(java.sql.Date.valueOf(range.start()));
            String periodColumn=range.monthly()?"g.report_month":"g.report_day";
            rows=db.queryForList("SELECT g.session_id,g.event_id,g.report_day,g.occurred_at,g.grade,g.scene,g.source_revision,r.id AS report_id"
                +SOURCES+scope.guard()+" AND "+periodColumn+"=? ORDER BY g.occurred_at,g.session_id",args.toArray());
            var pendingArgs=scope.args();
            pendingArgs.add(Timestamp.from(range.start().atStartOfDay(ZONE).toInstant()));
            pendingArgs.add(Timestamp.from(range.end().atStartOfDay(ZONE).toInstant()));
            pending=Objects.requireNonNullElse(db.queryForObject("""
                SELECT COUNT(DISTINCT s.id) FROM ai_monitor_session s JOIN ai_monitor_event e ON e.session_id=s.id AND e.child_id=s.child_id
                WHERE s.child_id=? AND e.created_at>=? AND s.assent=1 AND s.calendar_revision<>s.revision
                  AND e.excluded=0 AND e.role='CHILD'
                """+scope.guard()+" AND e.created_at>=? AND e.created_at<?",Integer.class,pendingArgs.toArray()),0);
        }
        var result=summarize(rows,range,scope.read());
        result.put("enabled",scope.enabled());result.put("canRead",scope.read());result.put("pending",pending);
        result.put("today",LocalDate.now(ZONE).toString());result.put("retainedFrom",scope.cutoff().toInstant().atZone(ZONE).toLocalDate().toString());
        if(scope.read()&&result.get("highlight") instanceof Map<?,?> selected){
            var quote=monitor.one("SELECT LEFT(COALESCE(correction,content),120) AS excerpt, correction IS NOT NULL AS corrected FROM ai_monitor_event WHERE id=? AND child_id=? AND excluded=0 AND created_at>=?",
                selected.get("eventId"),child,scope.cutoff());
            if(quote!=null){result.put("excerpt",quote.get("excerpt"));result.put("corrected",MonitorService.flag(quote.get("corrected")));}
        }
        return result;
    }

    static Map<String,Object> summarize(List<Map<String,Object>> source,Range range,boolean canRead){
        var rows=new ArrayList<Map<String,Object>>();
        var counts=new LinkedHashMap<String,Integer>();
        for(var grade:MonitorCalendarClues.Grade.values())counts.put(grade.name(),0);
        Set<LocalDate> days=new HashSet<>();
        var concerns=new LinkedHashMap<String,Set<LocalDate>>();
        Map<String,Object> highlight=null;String relaxedScene=null;int best=-1;
        for(var s:source){
            var day=LocalDate.parse(s.get("report_day").toString());
            var grade=MonitorCalendarClues.Grade.valueOf(s.get("grade").toString());
            var scene=MonitorCalendarClues.Scene.valueOf(s.get("scene").toString());
            var at=MonitorService.instant(s.get("occurred_at")).atZone(ZONE).toLocalTime().truncatedTo(ChronoUnit.MINUTES);
            var row=new LinkedHashMap<String,Object>();
            row.put("day",day.toString());row.put("time",at.toString());row.put("grade",grade.name());row.put("topic",scene.topic);row.put("scene",scene.label);
            if(canRead){row.put("sessionId",s.get("session_id"));row.put("eventId",s.get("event_id"));row.put("reportId",s.get("report_id"));row.put("sourceRevision",s.get("source_revision"));}
            rows.add(row);days.add(day);counts.merge(grade.name(),1,Integer::sum);
            if(grade==MonitorCalendarClues.Grade.GREEN)relaxedScene=scene.label;
            if(grade==MonitorCalendarClues.Grade.ORANGE)concerns.computeIfAbsent(scene.label,k->new HashSet<>()).add(day);
            if(grade.ordinal()>=best){best=grade.ordinal();highlight=row;}
        }
        String summary;
        if(highlight==null)summary="这段时间还没有可回顾的对话。";
        else if(!concerns.isEmpty()&&range.monthly()){
            var repeated=concerns.entrySet().stream().max(Comparator.comparingInt(e->e.getValue().size())).orElseThrow();
            summary="有 "+repeated.getValue().size()+" 天在「"+repeated.getKey()+"」中表达了困扰。";
        }else if(!range.monthly()&&counts.get("RED")==0&&relaxedScene!=null&&!concerns.isEmpty()){
            String concern=highlight.get("scene").toString();
            summary=relaxedScene.equals(concern)?"聊到「"+concern+"」时，孩子既有轻松的分享，也提到困扰。"
                :"在「"+relaxedScene+"」里有轻松的分享，聊到「"+concern+"」时也提到困扰。";
        }else summary=switch(Objects.toString(highlight.get("grade"))){
            case "RED" -> "有 "+counts.get("RED")+" 段表达需要优先核实，可先回看当时的情境。";
            case "ORANGE" -> "聊到「"+highlight.get("scene")+"」时，孩子表达了困扰。";
            case "GREEN" -> "在「"+highlight.get("scene")+"」里，孩子分享了轻松的时刻。";
            default -> "记录里有孩子的表达，感受线索还不够。";
        };
        var out=new LinkedHashMap<String,Object>();
        out.put("period",range.monthly()?"month":"day");out.put("start",range.start().toString());out.put("summary",summary);
        out.put("total",rows.size());out.put("coveredDays",days.size());out.put("counts",counts);out.put("segments",rows);out.put("highlight",highlight);
        return out;
    }

    @Transactional
    public Object messages(String child,String stage,String session,String evidence,int page,int limit,boolean locate){
        var scope=scope(child,stage);
        if(!scope.read())throw new RenException("当前账号未获授权查看对话原文");
        var args=scope.args();args.add(session);args.add(evidence);
        if(monitor.one("SELECT g.event_id"+SOURCES+scope.guard()+" AND g.session_id=? AND g.event_id=?",args.toArray())==null)
            throw new RenException("对话依据已变化或超出当前可见范围，请刷新报告");
        return monitor.messages(child,session,page,limit,locate?evidence:null,scope.cutoff());
    }
}
