package xiaozhi.modules.monitor;

import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.security.user.SecurityUser;

/** Presentation queries over existing records; no fixture, migration or synthetic observations. */
@Service
@RequiredArgsConstructor
public class MonitorWorkspace {
    private final JdbcTemplate db;
    private final MonitorService monitor;
    private final MonitorSupportPlans plans;
    private final MonitorPeriodReviews reviews;
    private final MonitorAttention attention;

    private static final String INBOX_STATE = """
        (CASE
          WHEN n.source_type='SAFETY' THEN CASE
            WHEN a.status='ACKNOWLEDGED' THEN 'HANDLED'
            WHEN a.status='READ' OR n.state<>'UNREAD' THEN 'READ' ELSE 'UNREAD' END
          WHEN n.source_type='ATTENTION' THEN CASE
            WHEN t.status='RESOLVED' THEN 'HANDLED'
            WHEN n.state='UNREAD' THEN 'UNREAD' ELSE 'READ' END
          ELSE n.state END)
        """.strip();

    record Query(String select,String from,String order,String idColumn,String timeColumn,List<Object> args) {}
    private long count(String from,List<Object> args) {
        return Objects.requireNonNullElse(db.queryForObject("SELECT COUNT(*)"+from,Long.class,args.toArray()),0L);
    }
    private Map<String,Object> access(String id) {
        var c=new LinkedHashMap<>(monitor.child(id,false));
        c.put("role",monitor.member(c.get("family_id").toString(),false));
        return c;
    }
    private static boolean writer(Map<String,Object> c) { return Set.of("OWNER","GUARDIAN").contains(c.get("role")); }
    private static boolean contact(Map<String,Object> c,long actor) { return writer(c)&&MonitorService.longNumber(c.get("safety_contact_id"))==actor; }
    private static String stage(Map<String,Object> c,String value) { return "all".equals(value)?null:ChildAgeStages.resolve(c,value); }
    private static void chosen(String value,Set<String> choices,String name) {
        if(value!=null&&!value.isBlank()&&!choices.contains(value))throw new RenException(name+"筛选项无效");
    }

    Query query(Map<String,Object> c,long actor,String kind,String stage,String state,String type,String planId) {
        List<Object> args=new ArrayList<>(List.of(c.get("id")));
        String own,select,order,id,time;
        switch(kind) {
            case "plans" -> {
                chosen(state,Set.of("current","DRAFT","PUBLISHED","PAUSED","ARCHIVED"),"方案");
                select="p.*";id="p.id";time="p.created_at";order="p.created_at DESC,p.id DESC";
                own=" FROM ai_monitor_plan p WHERE p.child_id=?"+ChildAgeStages.where("p",stage);
                if("current".equals(state)){own+=" AND p.id=? AND p.status='PUBLISHED' AND (p.expires_at IS NULL OR p.expires_at>CURRENT_TIMESTAMP)";args.add(Objects.toString(c.get("active_plan_id"),""));}
                else if(state!=null&&!state.isBlank()){own+=" AND p.status=?";args.add(state);}
            }
            case "reviews" -> {
                chosen(state,Set.of("PENDING","RUNNING","DONE","ERROR","STALE"),"回顾");
                select="r.*,p.age_stage,p.goal";id="r.id";time="r.created_at";order="r.created_at DESC,r.id DESC";
                own=" FROM ai_monitor_review r JOIN ai_monitor_plan p ON p.id=r.plan_id AND p.child_id=r.child_id WHERE r.child_id=?"+ChildAgeStages.where("p",stage);
                if(planId!=null&&!planId.isBlank()){own+=" AND r.plan_id=?";args.add(planId);}
                if(state!=null&&!state.isBlank()){own+=" AND r.state=?";args.add(state);}
            }
            case "feedback" -> {
                select="f.id,f.actor_id,f.content,f.created_at,f.session_id,r.id AS report_id";id="f.id";time="f.created_at";order="f.created_at DESC,f.id DESC";
                own="""
                    FROM ai_monitor_feedback f LEFT JOIN ai_monitor_session s ON s.id=f.session_id AND s.child_id=f.child_id
                    LEFT JOIN ai_monitor_report r ON r.session_id=s.id AND r.source_revision=s.revision
                    WHERE f.child_id=? AND NOT EXISTS (
                      SELECT 1 FROM ai_monitor_alert a JOIN ai_monitor_event e ON e.id=a.event_id
                      WHERE e.session_id=f.session_id AND a.category='SAFE_CONTACT' AND a.recipient_id<>?)
                    """;
                own=" "+own+ChildAgeStages.where("f",stage);args.add(actor);
            }
            case "alerts" -> {
                chosen(state,Set.of("pending","handled"),"安全事项");
                select="a.id,a.level,a.category,a.status,a.note,a.created_at,a.read_at,a.acknowledged_at,s.age_stage,n.id AS notification_id,n.state AS notification_state";
                id="a.id";time="a.created_at";order="(a.status<>'ACKNOWLEDGED') DESC,(a.level='URGENT') DESC,a.created_at DESC,a.id DESC";
                own=" "+"""
                    FROM ai_monitor_alert a JOIN ai_monitor_event e ON e.id=a.event_id JOIN ai_monitor_session s ON s.id=e.session_id
                    LEFT JOIN ai_monitor_notification n ON n.child_id=a.child_id AND n.recipient_id=a.recipient_id
                        AND n.source_type='SAFETY' AND n.source_id=a.id
                    WHERE a.child_id=? AND a.recipient_id=?
                    """+ChildAgeStages.where("s",stage);args.add(actor);
                if(!contact(c,actor))own+=" AND 1=0";
                if("pending".equals(state))own+=" AND a.status<>'ACKNOWLEDGED'";
                if("handled".equals(state))own+=" AND a.status='ACKNOWLEDGED'";
            }
            case "activity" -> {
                if(planId==null||planId.isBlank())throw new RenException("请先选择方案");
                var p=monitor.one("SELECT * FROM ai_monitor_plan WHERE id=? AND child_id=?",planId,c.get("id"));
                if(p==null||plans.sourceRestricted(p,actor))throw new RenException("方案不存在或无权访问");
                if(stage!=null&&!stage.equals(p.get("age_stage")))throw new RenException("方案不属于当前年龄段");
                select="a.id,a.kind,a.step_index,a.created_at,d.state AS delivery_state";
                id="a.id";time="a.created_at";order="a.created_at DESC,a.id DESC";
                own=" FROM ai_monitor_plan_activity a LEFT JOIN ai_monitor_delivery d ON d.event_id=a.event_id WHERE a.child_id=? AND a.plan_id=?";args.add(planId);
            }
            case "attention" -> {
                chosen(state,Set.of("pending","OPEN","OBSERVING","RESOLVED"),"成长关注");
                select="atn.*,n.id AS notification_id,n.state AS notification_state";id="atn.id";time="atn.last_seen_at";
                order="(atn.status<>'RESOLVED') DESC,atn.last_seen_at DESC,atn.id DESC";
                own=" FROM ("+MonitorAttention.summary(ChildAgeStages.where("a",stage))+") atn"+"""
                     LEFT JOIN ai_monitor_notification n ON n.child_id=? AND n.recipient_id=?
                        AND n.source_type='ATTENTION' AND n.source_id=atn.id WHERE 1=1
                    """;
                args.add(actor);args.add(c.get("id"));args.add(actor);
                if(!contact(c,actor))own+=" AND 1=0";
                if("pending".equals(state))own+=" AND atn.status<>'RESOLVED'";
                else if(state!=null&&!state.isBlank()){own+=" AND atn.status=?";args.add(state);}
            }
            case "inbox" -> {
                chosen(state,Set.of("UNREAD","READ","HANDLED"),"消息");
                chosen(type,Set.of("REPORT","REVIEW","SAFETY","ATTENTION"),"消息类型");
                select="n.id,n.source_type,n.source_id,n.level,"+INBOX_STATE+" AS state,"+"""
                    n.created_at,n.read_at,n.handled_at,n.note,v.plan_id,
                    COALESCE(s.age_stage,p.age_stage,sa.age_stage,t.age_stage) AS source_age_stage,
                    COALESCE(a.category,t.category) AS source_category,
                    CASE WHEN n.source_type='REPORT' THEN JSON_UNQUOTE(JSON_EXTRACT(r.body_json,'$.observations[0].title')) ELSE NULL END AS source_title
                    """;
                id="n.id";time="n.created_at";order="(n.level='URGENT' AND "+INBOX_STATE+"<>'HANDLED') DESC,("+INBOX_STATE+"='UNREAD') DESC,n.created_at DESC,n.id DESC";
                own="""
                    FROM ai_monitor_notification n JOIN ai_monitor_child c ON c.id=n.child_id
                    LEFT JOIN ai_monitor_report r ON n.source_type='REPORT' AND r.id=n.source_id AND r.child_id=n.child_id
                    LEFT JOIN ai_monitor_session s ON s.id=r.session_id AND s.child_id=n.child_id
                    LEFT JOIN ai_monitor_review v ON n.source_type='REVIEW' AND v.id=n.source_id AND v.child_id=n.child_id
                    LEFT JOIN ai_monitor_plan p ON p.id=v.plan_id AND p.child_id=n.child_id
                    LEFT JOIN ai_monitor_alert a ON n.source_type='SAFETY' AND a.id=n.source_id AND a.child_id=n.child_id
                    LEFT JOIN ai_monitor_event e ON e.id=a.event_id
                    LEFT JOIN ai_monitor_session sa ON sa.id=e.session_id AND sa.child_id=n.child_id
                    LEFT JOIN ai_monitor_attention t ON n.source_type='ATTENTION' AND t.id=n.source_id AND t.child_id=n.child_id
                    WHERE n.child_id=? AND n.recipient_id=? AND c.state='ACTIVE' AND c.cloud_consent=1
                    AND (
                      (n.source_type='REPORT' AND r.id IS NOT NULL AND r.source_revision=s.revision AND NOT EXISTS (
                        SELECT 1 FROM ai_monitor_alert restricted JOIN ai_monitor_event re ON re.id=restricted.event_id
                        WHERE re.session_id=s.id AND restricted.category='SAFE_CONTACT' AND restricted.recipient_id<>n.recipient_id))
                      OR (n.source_type='REVIEW' AND v.state='DONE' AND (v.restricted_to IS NULL OR v.restricted_to=n.recipient_id))
                      OR (n.source_type='SAFETY' AND a.id IS NOT NULL AND a.recipient_id=n.recipient_id AND c.safety_contact_id=n.recipient_id)
                      OR (n.source_type='ATTENTION' AND t.recipient_id=n.recipient_id AND c.safety_contact_id=n.recipient_id AND EXISTS (
                        SELECT 1 FROM ai_monitor_attention_signal sig JOIN ai_monitor_event ev ON ev.id=sig.event_id AND ev.excluded=0 AND ev.correction IS NULL
                        WHERE sig.attention_id=t.id AND NOT EXISTS (
                          SELECT 1 FROM ai_monitor_alert ra JOIN ai_monitor_event rev ON rev.id=ra.event_id
                          WHERE rev.session_id=ev.session_id AND ra.category='SAFE_CONTACT' AND ra.recipient_id<>n.recipient_id)
                        GROUP BY sig.attention_id HAVING COUNT(*)>=2 OR MAX(sig.explicit_signal)=1))
                    )
                    """;
                own=" "+own;args.add(actor);
                if(!writer(c))own+=" AND 1=0";
                if(stage!=null){own+=" AND COALESCE(s.age_stage,p.age_stage,sa.age_stage,t.age_stage)=?";args.add(stage);}
                if(state!=null&&!state.isBlank()){own+=" AND "+INBOX_STATE+"=?";args.add(state);}
                if(type!=null&&!type.isBlank()){own+=" AND n.source_type=?";args.add(type);}
            }
            default -> throw new RenException("未知的观察资料类型");
        }
        return new Query(select,own,order,id,time,args);
    }

    public Map<String,Object> page(String child,String kind,String ageStage,int days,int page,int limit,String state,String type,String planId,String anchor) {
        return page(child,kind,ageStage,days,page,limit,state,type,planId,anchor,"priority");
    }
    public Map<String,Object> page(String child,String kind,String ageStage,int days,int page,int limit,String state,String type,String planId,String anchor,String order) {
        var c=access(child);
        chosen(order,Set.of("priority","recent"),"消息排序");
        return page(c,SecurityUser.getUserId(),kind,stage(c,ageStage),days,page,limit,state,type,planId,anchor,"recent".equals(order));
    }
    Map<String,Object> page(Map<String,Object> c,long actor,String kind,String stage,int days,int page,int limit,String state,String type,String planId,String anchor) {
        return page(c,actor,kind,stage,days,page,limit,state,type,planId,anchor,false);
    }
    private Map<String,Object> page(Map<String,Object> c,long actor,String kind,String stage,int days,int page,int limit,String state,String type,String planId,String anchor,boolean recent) {
        var q=query(c,actor,kind,stage,state,type,planId);
        var args=new ArrayList<>(q.args());
        String from=q.from()+MonitorWindow.where(q.timeColumn(),anchor==null||anchor.isBlank()?days:0,args);
        if(anchor!=null&&!anchor.isBlank()){from+=" AND "+q.idColumn()+"=?";args.add(anchor);}
        long total=count(from,args);
        page=MonitorService.pageNumber(page,limit,total);
        args.add(limit);args.add((long)(page-1)*limit);
        String order=recent&&"inbox".equals(kind)?"n.created_at DESC,n.id DESC":q.order();
        var rows=db.queryForList("SELECT "+q.select()+from+" ORDER BY "+order+" LIMIT ? OFFSET ?",args.toArray());
        if("plans".equals(kind))rows=plans.prepareRows(rows,actor);
        if("reviews".equals(kind))rows=reviews.prepareRows(rows,c,actor);
        Map<String,Object> out=new LinkedHashMap<>(Map.of("list",rows,"total",total,"page",page,"limit",limit));
        if("inbox".equals(kind)){
            var unread=query(c,actor,"inbox",null,"UNREAD",null,null);
            long allUnread=count(unread.from(),unread.args());
            out.put("unread",allUnread);
            if(recent){
                var scopedUnread=stage==null?unread:query(c,actor,"inbox",stage,"UNREAD",null,null);
                out.put("scope_unread",stage==null?allUnread:count(scopedUnread.from(),scopedUnread.args()));
            }
        }
        if(Set.of("alerts","attention").contains(kind)){
            var pending=query(c,actor,kind,stage,"pending",null,null);
            out.put("pending",count(pending.from(),pending.args()));
        }
        return out;
    }
    @SuppressWarnings("unchecked")
    private static List<Map<String,Object>> rows(Map<String,Object> page) { return (List<Map<String,Object>>)page.get("list"); }

    @SuppressWarnings("unchecked")
    public Object overview(String child,String ageStage,int days) {
        var c=access(child);long actor=SecurityUser.getUserId();
        String stage=stage(c,ageStage);
        var reports=(Map<String,Object>)monitor.reports(child,1,3,null,ageStage,days);
        var recent=rows(reports);
        var latest=recent.isEmpty()?null:recent.getFirst();
        Object quote=null;
        if(latest!=null&&writer(c)&&MonitorService.flag(c.get("share_evidence"))&&latest.get("body") instanceof Map<?,?> body&&!MonitorService.flag(body.get("restricted"))){
            Object evidence=null;
            if(body.get("observations") instanceof List<?> observations&&observations.size()==1&&observations.getFirst() instanceof Map<?,?> observation
                &&observation.get("evidenceIds") instanceof List<?> ids&&!ids.isEmpty())evidence=ids.getFirst();
            if(evidence instanceof String id){
                var messages=(Map<String,Object>)monitor.messages(child,latest.get("session_id").toString(),1,1,id);
                for(var message:rows(messages))if(id.equals(message.get("id"))&&"CHILD".equals(message.get("role"))&&!MonitorService.flag(message.get("excluded")))quote=message;
            }
        }
        Map<String,Object> out=new LinkedHashMap<>();
        out.put("report",latest);out.put("quote",quote);out.put("current_plan",null);
        if(stage==null||stage.equals(ChildAgeStages.current(c))){
            var current=rows(page(c,actor,"plans",stage,0,1,1,"current",null,null,null));
            if(!current.isEmpty()){
                var p=current.getFirst();
                if("PUBLISHED".equals(p.get("status"))&&(p.get("expires_at")==null||MonitorService.instant(p.get("expires_at")).isAfter(java.time.Instant.now())))out.put("current_plan",p);
            }
        }
        var safety=query(c,actor,"alerts",null,"pending",null,null);
        out.put("pending_safety",count(safety.from(),safety.args()));
        out.put("pending_attention",contact(c,actor)?attention.pending(child,actor,null):0);
        for(String type:List.of("REPORT","REVIEW")){
            var q=query(c,actor,"inbox",null,"UNREAD",type,null);
            out.put(type.equals("REPORT")?"unread_reports":"unread_reviews",count(q.from(),q.args()));
        }
        var unread=query(c,actor,"inbox",null,"UNREAD",null,null);out.put("unread",count(unread.from(),unread.args()));
        List<Map<String,Object>> timeline=new ArrayList<>();
        for(var r:recent)if(r.get("body") instanceof Map<?,?> b&&!MonitorService.flag(b.get("restricted")))timeline.add(event("REPORT",r));
        for(var f:rows(page(c,actor,"feedback",stage,days,1,3,null,null,null,null)))timeline.add(event("FEEDBACK",f));
        for(var p:rows(page(c,actor,"plans",stage,days,1,3,null,null,null,null)))if(!MonitorService.flag(p.get("restricted")))timeline.add(event("PLAN",p));
        timeline.sort(Comparator.<Map<String,Object>,java.time.Instant>comparing(e->MonitorService.instant(e.get("created_at"))).reversed().thenComparing(e->e.get("id").toString()));
        out.put("timeline",timeline.stream().limit(3).toList());out.put("days",days);out.put("timezone","Asia/Shanghai");
        return out;
    }
    private Map<String,Object> event(String kind,Map<String,Object> row){return Map.of("kind",kind,"id",row.get("id"),"created_at",row.get("created_at"));}
}
