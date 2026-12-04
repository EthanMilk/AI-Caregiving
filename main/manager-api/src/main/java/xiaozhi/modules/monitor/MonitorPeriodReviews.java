package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;
import xiaozhi.common.exception.RenException;

/** Versioned period snapshots; model I/O runs outside locks, saves recheck every source. */
@Component
@RequiredArgsConstructor
public class MonitorPeriodReviews {
    private final JdbcTemplate db;
    private final MonitorSupportPlans plans;
    private final MonitorAnalysisClient analyzer;
    private final ObjectMapper json;
    private final PlatformTransactionManager transactions;
    @Value("${monitor.analysis.model-id:}") private String modelId="";

    @Transactional public Object queue(Map<String,Object> child,String plan,long actor){
        var c=plans.required(plans.one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE",child.get("id")));
        if(!"ACTIVE".equals(c.get("state"))||!MonitorService.flag(c.get("cloud_consent")))throw new RenException("请先启用陪伴观察");
        var p=plans.required(plans.one("SELECT * FROM ai_monitor_plan WHERE id=? AND child_id=?",plan,c.get("id")));
        if(p.get("published_at")==null)throw new RenException("计划发布后才能生成阶段回顾");
        if(plans.sourceRestricted(p,actor))throw new RenException("本次内容仅指定安全联系人可查看");
        if(sources(new LinkedHashMap<>(Map.of("child_id",c.get("id"),"plan_id",plan,"created_at",MonitorService.now()))).restricted()
            && MonitorService.longNumber(c.get("safety_contact_id"))!=actor)throw new RenException("这个阶段包含指定联系人事项，仅该联系人可生成回顾");
        var pending=plans.one("SELECT id FROM ai_monitor_review WHERE plan_id=? AND state IN ('PENDING','RUNNING') LIMIT 1",plan);
        if(pending!=null)return Map.of("id",pending.get("id"));
        String id=MonitorService.id();
        db.update("INSERT INTO ai_monitor_review(id,child_id,plan_id,requested_by) VALUES(?,?,?,?)",id,c.get("id"),plan,actor);
        return Map.of("id",id);
    }
    public Object list(Map<String,Object> c,long actor,String stage){
        var rows=db.queryForList("SELECT r.*,p.age_stage,p.goal FROM ai_monitor_review r JOIN ai_monitor_plan p ON p.id=r.plan_id WHERE r.child_id=?"+ChildAgeStages.where("p",stage)+" ORDER BY r.created_at DESC,r.id DESC LIMIT 30",c.get("id"));
        return prepareRows(rows,c,actor);
    }
    List<Map<String,Object>> prepareRows(List<Map<String,Object>> rows,Map<String,Object> c,long actor){
        for(var r:rows){
            Object raw=r.remove("body_json");
            if(r.get("restricted_to")!=null && MonitorService.longNumber(r.get("restricted_to"))!=actor){r.put("body",Map.of("restricted",true));continue;}
            if("DONE".equals(r.get("state"))){
                var sources=sources(r);
                if(sources.restricted()&&MonitorService.longNumber(c.get("safety_contact_id"))!=actor){r.put("body",Map.of("restricted",true));continue;}
                if(!Objects.equals(r.get("source_hash"),fingerprint(sources))){
                    r.put("state","STALE");
                    db.update("UPDATE ai_monitor_review SET state='STALE',body_json=NULL WHERE id=? AND state='DONE' AND source_hash=?",r.get("id"),r.get("source_hash"));
                }
                else {var body=plans.decode(raw);groundPeriod(body,sources.events());r.put("body",body);}
            }
        }
        return rows;
    }
    public Object suggestion(Map<String,Object> c,String review,long actor){
        var r=plans.required(plans.one("SELECT * FROM ai_monitor_review WHERE id=? AND child_id=? AND state='DONE'",review,c.get("id")));
        var s=sources(r);
        if((s.restricted()&&MonitorService.longNumber(c.get("safety_contact_id"))!=actor)||(r.get("restricted_to")!=null&&MonitorService.longNumber(r.get("restricted_to"))!=actor))throw new RenException("本次内容仅指定安全联系人可查看");
        if(!Objects.equals(r.get("source_hash"),fingerprint(s)))throw new RenException("回顾依据已变化，请先重新生成");
        ChildAgeStages.requireCurrent(s.plan(),ChildAgeStages.current(c));
        var body=plans.decode(r.get("body_json"));
        var spec=s.plan().get("spec_json")==null?MonitorPlanSpec.defaults(s.plan().get("goal").toString()):plans.decode(s.plan().get("spec_json"));
        if(body.get("childPractices") instanceof List<?> practices&&!practices.isEmpty()&&practices.getFirst() instanceof Map<?,?> practice)
            for(String key:List.of("title","invitation","steps","stopRule"))if(practice.get(key)!=null)spec.put(key,practice.get(key));
        if(body.get("parentActions") instanceof List<?> actions&&!actions.isEmpty()&&actions.getFirst() instanceof Map<?,?> action&&action.get("sampleWords")!=null)spec.put("parentSupport",action.get("sampleWords"));
        return Map.of("goal",s.plan().get("goal"),"style",s.plan().get("style"),"days",7,"spec",MonitorPlanSpec.parse(spec,s.plan().get("goal").toString()),"basedOnReviewId",review);
    }
    Object draftEvidence(Map<String,Object> c,String review,long actor){
        suggestion(c,review,actor); // Recheck authorization and all sources at the time of saving.
        var r=plans.required(plans.one("SELECT * FROM ai_monitor_review WHERE id=? AND child_id=?",review,c.get("id")));
        Map<String,Object> refs=new TreeMap<>();
        for(var e:sources(r).events())refs.put(e.get("id").toString(),plans.sourceHash(Objects.toString(e.get("correction"),Objects.toString(e.get("content"),""))));
        return refs;
    }
    record Sources(Map<String,Object> child,Map<String,Object> plan,List<Map<String,Object>> events,Map<String,Object> context, boolean restricted) { }
    Sources sources(Map<String,Object> r){
        var c=plans.required(plans.one("SELECT * FROM ai_monitor_child WHERE id=?",r.get("child_id")));
        var p=plans.required(plans.one("SELECT * FROM ai_monitor_plan WHERE id=? AND child_id=?",r.get("plan_id"),c.get("id")));
        // Retained, same-stage evidence only. A fixed upper bound means later chat does not rewrite an old review.
        var events=db.queryForList("""
            SELECT e.id,e.role,e.content,e.correction,e.created_at,e.session_id AS sessionId,
              IF(e.created_at<?, 'BEFORE_PLAN','AFTER_PLAN') AS phase
            FROM ai_monitor_event e JOIN ai_monitor_session s ON s.id=e.session_id
            WHERE e.child_id=? AND s.age_stage=? AND e.excluded=0 AND e.created_at<=?
              AND e.created_at>=GREATEST(DATE_SUB(?,INTERVAL 7 DAY),DATE_SUB(NOW(3),INTERVAL ? DAY))
            ORDER BY e.created_at DESC,e.id DESC LIMIT 120
            """,p.get("published_at"),c.get("id"),p.get("age_stage"),r.get("created_at"),p.get("published_at"),c.get("retention_days"));
        Collections.reverse(events);
        boolean restricted=plans.one("""
            SELECT a.id FROM ai_monitor_alert a JOIN ai_monitor_event e ON e.id=a.event_id
            JOIN ai_monitor_session s ON s.id=e.session_id
            WHERE a.child_id=? AND s.age_stage=? AND a.category='SAFE_CONTACT' AND (
              (e.created_at<=? AND e.created_at>=GREATEST(DATE_SUB(?,INTERVAL 7 DAY),DATE_SUB(NOW(3),INTERVAL ? DAY)))
              OR EXISTS(SELECT 1 FROM ai_monitor_feedback f WHERE f.child_id=a.child_id AND f.session_id=s.id AND f.created_at>=? AND f.created_at<=?)) LIMIT 1
            """,c.get("id"),p.get("age_stage"),r.get("created_at"),p.get("published_at"),c.get("retention_days"),p.get("published_at"),r.get("created_at"))!=null;
        Map<String,Object> context=new LinkedHashMap<>();
        context.put("plan",Map.of("goal",p.get("goal"),"publishedAt",p.get("published_at").toString(),"spec",plans.decode(p.get("spec_json"))));
        context.put("until",r.get("created_at").toString());
        context.put("availableMessages",db.queryForObject("SELECT COUNT(*) FROM ai_monitor_event e JOIN ai_monitor_session s ON s.id=e.session_id WHERE e.child_id=? AND s.age_stage=? AND e.excluded=0 AND e.created_at<=? AND e.created_at>=GREATEST(DATE_SUB(?,INTERVAL 7 DAY),DATE_SUB(NOW(3),INTERVAL ? DAY))",Integer.class,c.get("id"),p.get("age_stage"),r.get("created_at"),p.get("published_at"),c.get("retention_days")));
        context.put("guardianFeedback",db.queryForList("SELECT id,content,created_at FROM ai_monitor_feedback WHERE child_id=? AND age_stage=? AND created_at>=? AND created_at<=? ORDER BY created_at DESC LIMIT 20",c.get("id"),p.get("age_stage"),p.get("published_at"),r.get("created_at")));
        context.put("execution",db.queryForList("SELECT a.kind,a.step_index,a.created_at,d.state AS transport_state FROM ai_monitor_plan_activity a LEFT JOIN ai_monitor_delivery d ON d.event_id=a.event_id WHERE a.plan_id=? AND a.created_at<=? ORDER BY a.created_at DESC LIMIT 40",p.get("id"),r.get("created_at")));
        context.put("followups",db.queryForList("SELECT id,question,child_response,parent_observation,status,updated_at FROM ai_pet_followup WHERE child_id=? AND plan_id=? AND updated_at<=? ORDER BY updated_at DESC LIMIT 10",c.get("id"),p.get("id"),r.get("created_at")));
        var analyzed=MonitorAnalysisClient.evidenceWindow(events).messages();
        long before=analyzed.stream().filter(e->"CHILD".equals(e.get("role"))&&"BEFORE_PLAN".equals(e.get("phase"))).count();
        long after=analyzed.stream().filter(e->"CHILD".equals(e.get("role"))&&"AFTER_PLAN".equals(e.get("phase"))).count();
        context.put("comparison",Map.of("beforeChildMessages",before,"afterChildMessages",after,"canCompare",before>0&&after>0));
        return new Sources(c,p,events,context,restricted);
    }
    String fingerprint(Sources s){
        try{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(json.writeValueAsBytes(MonitorSupportPlans.canonical(Arrays.asList(s.events(),s.context(),s.child().get("sharing_version"),s.child().get("safety_contact_id"),s.restricted())))));}
        catch(Exception e){throw new IllegalStateException("SOURCE_HASH_FAILED");}
    }
    public void queueDue(){
        for(var row:db.queryForList("""
            SELECT p.id AS plan_id,c.* FROM ai_monitor_plan p JOIN ai_monitor_child c ON c.id=p.child_id
            WHERE c.state='ACTIVE' AND c.cloud_consent=1 AND p.status='PUBLISHED' AND p.review_day<=CURRENT_DATE
              AND NOT EXISTS(SELECT 1 FROM ai_monitor_review r WHERE r.plan_id=p.id)
            LIMIT 10
            """)){
            new TransactionTemplate(transactions).executeWithoutResult(tx->queue(row,row.get("plan_id").toString(),MonitorService.longNumber(row.get("safety_contact_id"))));
        }
    }
    public void processOne(){
        db.update("UPDATE ai_monitor_review SET state='PENDING',lease_token=NULL WHERE state='RUNNING' AND available_at<?",MonitorService.now());
        var r=plans.one("SELECT r.* FROM ai_monitor_review r JOIN ai_monitor_child c ON c.id=r.child_id WHERE r.state='PENDING' AND r.available_at<=? AND c.state='ACTIVE' AND c.cloud_consent=1 ORDER BY r.created_at LIMIT 1",MonitorService.now());
        if(r==null)return;
        String token=MonitorService.id();
        if(db.update("UPDATE ai_monitor_review SET state='RUNNING',lease_token=?,available_at=? WHERE id=? AND state='PENDING'",token,MonitorService.after(180),r.get("id"))!=1)return;
        try{
            Sources s=sources(r);
            if(s.restricted()&&MonitorService.longNumber(s.child().get("safety_contact_id"))!=MonitorService.longNumber(r.get("requested_by")))throw new IllegalStateException("CONTACT_SCOPE_CHANGED");
            String hash=fingerprint(s);
            var authorized=plans.one("SELECT id FROM ai_monitor_child WHERE id=? AND state='ACTIVE' AND cloud_consent=1 AND sharing_version=?",r.get("child_id"),s.child().get("sharing_version"));
            if(authorized==null){
                db.update("UPDATE ai_monitor_review SET state='STALE',lease_token=NULL,body_json=NULL WHERE id=? AND lease_token=?",r.get("id"),token);
                return;
            }
            Map<String,Object> body;
            if(s.events().stream().noneMatch(e->"CHILD".equals(e.get("role"))))throw new IllegalStateException("NO_CHILD_EVIDENCE");
            String configured=modelId.isBlank()?Objects.toString(plans.required(plans.one("SELECT llm_model_id FROM ai_agent WHERE id=?",s.child().get("agent_id"))).get("llm_model_id"),""):modelId;
            body=analyzer.analyzeScoped(configured,ChildAgeStages.label(s.plan().get("age_stage").toString()),s.events(),s.context());
            groundPeriod(body,s.events());
            if(body.get("coverage") instanceof Map<?,?> coverage){var actual=new LinkedHashMap<String,Object>();coverage.forEach((k,v)->actual.put(k.toString(),v));actual.put("availableMessages",s.context().get("availableMessages"));actual.put("partial",MonitorService.flag(coverage.get("partial"))||MonitorService.number(coverage.get("analyzedMessages"))<MonitorService.number(s.context().get("availableMessages")));body.put("coverage",actual);}
            body.put("period",Map.of("planPublishedAt",s.plan().get("published_at").toString(),"until",r.get("created_at").toString()));
            body.put("comparison",s.context().get("comparison"));
            body.put("execution",s.context().get("execution"));
            body.put("guardianFeedback",s.context().get("guardianFeedback"));
            body.put("followups",s.context().get("followups"));
            body.put("sources",s.events().stream().filter(e->"CHILD".equals(e.get("role"))).map(e->Map.of("id",e.get("id"),"sessionId",e.get("sessionId"))).toList());
            body.put("nextAction","建议仅供家长审阅；可复制计划为新草稿，修改后发布，当前计划不会自动改变。");
            new TransactionTemplate(transactions).executeWithoutResult(tx->{
                var current=plans.one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE",r.get("child_id"));
                if(current==null)return;
                var lease=plans.one("SELECT state,lease_token FROM ai_monitor_review WHERE id=? FOR UPDATE",r.get("id"));
                if(lease==null||!token.equals(lease.get("lease_token")))return;
                if(!"ACTIVE".equals(current.get("state"))||!MonitorService.flag(current.get("cloud_consent"))||!hash.equals(fingerprint(sources(r)))){
                    db.update("UPDATE ai_monitor_review SET state='STALE',lease_token=NULL,body_json=NULL WHERE id=?",r.get("id"));return;
                }
                db.update("UPDATE ai_monitor_review SET state='DONE',source_hash=?,body_json=?,restricted_to=?,completed_at=?,lease_token=NULL,error_code=NULL WHERE id=?",hash,plans.encode(body),s.restricted()?current.get("safety_contact_id"):null,MonitorService.now(),r.get("id"));
            });
        }catch(Exception e){
            String code="NO_CHILD_EVIDENCE".equals(e.getMessage())?"NO_CHILD_EVIDENCE":"REVIEW_RETRY_REQUIRED";
            db.update("UPDATE ai_monitor_review SET attempts=attempts+1,state=IF(attempts>=3,'ERROR','PENDING'),error_code=?,lease_token=NULL,available_at=? WHERE id=? AND lease_token=?",code,MonitorService.after(60),r.get("id"),token);
        }
    }
    static void groundPeriod(Map<String,Object> body,List<Map<String,Object>> events){
        if(!(body.get("observations") instanceof List<?> observations))return;
        Map<Object,Object> phases=new HashMap<>();for(var e:events)if("CHILD".equals(e.get("role")))phases.put(e.get("id"),e.get("phase"));
        List<Map<String,Object>> checked=new ArrayList<>();
        for(Object raw:observations){
            if(!(raw instanceof Map<?,?> item))continue;
            Map<String,Object> observation=new LinkedHashMap<>();item.forEach((k,v)->observation.put(k.toString(),v));
            Set<Object> cited=new HashSet<>();if(item.get("evidenceIds") instanceof List<?> refs)for(Object id:refs)if(phases.get(id)!=null)cited.add(phases.get(id));
            String interpretation=Objects.toString(item.get("interpretation"),"");
            if(java.util.regex.Pattern.compile("矛盾心理|内心冲突|回避倾向|(?:具备|具有|有|缺乏|缺少)[^。！？；\\r\\n]*(?:能力|人格|性格)").matcher(interpretation).find()){
                observation.put("interpretation","可以先结合这次表达了解本人希望获得的支持，在愿意时尝试一个小步骤。");
                observation.put("uncertainty","这些引用不足以确定稳定的心理状态、能力或性格；参与意愿和一次尝试不能作为定型依据。");
                interpretation=observation.get("interpretation").toString();
            }
            if((!cited.contains("BEFORE_PLAN")||!cited.contains("AFTER_PLAN"))&&interpretation.matches(".*(?:改善|好转|更愿意|逐渐|越来越|减少|增加|变得|变化|提升|进步).*")){
                observation.put("interpretation","可以先核对这次表达的情境与需要；现有引用不足以比较前后变化。");
                observation.put("uncertainty","没有前后两个阶段的明确表达依据，无法判断变化，也无法确认陪伴方案的效果。");
            }
            checked.add(observation);
        }
        body.put("observations",checked);
    }
}
