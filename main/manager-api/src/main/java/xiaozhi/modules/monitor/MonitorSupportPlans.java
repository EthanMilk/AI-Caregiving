package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.*;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;

@Component
@RequiredArgsConstructor
public class MonitorSupportPlans {
    private final JdbcTemplate db;
    private final ObjectMapper json;
    Map<String,Object> one(String sql,Object... args){var rows=db.queryForList(sql,args);return rows.isEmpty()?null:rows.getFirst();}
    Map<String,Object> required(Map<String,Object> row){if(row==null)throw new RenException("记录不存在或无权访问");return row;}
    static Object canonical(Object value){
        if(value instanceof Map<?,?> m){Map<String,Object> out=new TreeMap<>();m.forEach((k,v)->out.put(k.toString(),canonical(v)));return out;}
        if(value instanceof List<?> l)return l.stream().map(MonitorSupportPlans::canonical).toList();
        if(value instanceof java.time.temporal.TemporalAccessor || value instanceof java.util.Date)return value.toString();
        return value;
    }
    String encode(Object value){try{return json.writeValueAsString(canonical(value));}catch(Exception e){throw new RenException("数据格式无效");}}
    @SuppressWarnings("unchecked") Map<String,Object> decode(Object raw){try{return raw==null?new LinkedHashMap<>():json.readValue(raw.toString(),LinkedHashMap.class);}catch(Exception e){throw new RenException("数据格式无效");}}
    boolean restricted(String session,long actor){return one("SELECT a.id FROM ai_monitor_alert a JOIN ai_monitor_event e ON e.id=a.event_id WHERE e.session_id=? AND a.category='SAFE_CONTACT' AND a.recipient_id<>? LIMIT 1",session,actor)!=null;}

    public Object suggestion(Map<String,Object> c,String report,long actor){
        var r=required(one("SELECT r.*,s.revision FROM ai_monitor_report r JOIN ai_monitor_session s ON s.id=r.session_id WHERE r.id=? AND r.child_id=? AND r.source_revision=s.revision",report,c.get("id")));
        if(restricted(r.get("session_id").toString(),actor))throw new RenException("本次内容仅指定安全联系人可查看");
        var body=decode(r.get("body_json"));
        var events=db.queryForList("SELECT id,role,content,correction,created_at FROM ai_monitor_event WHERE session_id=? AND excluded=0 ORDER BY created_at,id",r.get("session_id"));
        MonitorAnalysisClient.ground(body,MonitorAnalysisClient.evidenceWindow(events).messages());
        String goal="EXPRESSION";
        if(body.get("observations") instanceof List<?> obs && !obs.isEmpty() && obs.getFirst() instanceof Map<?,?> first)
            goal=switch(Objects.toString(first.get("domain"),"")){case "PEERS"->"FRIENDSHIP";case "COPING"->"RESILIENCE";default->"EXPRESSION";};
        Map<String,Object> spec=MonitorPlanSpec.defaults(goal);
        if(body.get("childPractices") instanceof List<?> practices && !practices.isEmpty() && practices.getFirst() instanceof Map<?,?> p){
            for(String key:List.of("title","invitation","steps","stopRule"))if(p.containsKey(key))spec.put(key,p.get(key));
        }
        if(body.get("parentActions") instanceof List<?> actions && !actions.isEmpty() && actions.getFirst() instanceof Map<?,?> a && a.get("sampleWords") instanceof String words)
            spec.put("parentSupport",words);
        return Map.of("goal",goal,"style","GENTLE","days",7,"spec",MonitorPlanSpec.parse(spec,goal),"sourceReportId",report,
            "reviewDay",LocalDate.now(ChildAgeStages.ZONE).plusDays(7).toString());
    }

    @Transactional public Object draft(Map<String,Object> c,Map<String,Object> b,long actor){
        c=required(one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE",c.get("id")));
        if(b.containsKey("basePolicyVersion")&&MonitorService.number(b.get("basePolicyVersion"))!=MonitorService.number(c.get("policy_version")))throw new RenException("授权或陪伴计划已变化，请刷新后再保存");
        String goal=MonitorService.text(b,"goal",40),style=MonitorService.text(b,"style",24);
        int days=MonitorService.number(b.getOrDefault("days",7));
        if(!MonitorPolicy.GOALS.containsKey(goal)||!MonitorPolicy.STYLES.containsKey(style)||days<1||days>14)throw new RenException("请选择目标、风格及1—14天期限");
        Map<String,Object> spec=MonitorPlanSpec.parse(b.get("spec"),goal);
        LocalDate review=MonitorPlanSpec.reviewDay(b.get("reviewDay"),days);
        String plan=b.get("planId") instanceof String s&&!s.isBlank()?s:null;
        Object session=null,revision=null,snapshot=null,inheritedContext=null;
        if(b.get("sourceReportId") instanceof String report&&!report.isBlank()){
            var r=required(one("SELECT r.session_id,r.source_revision,s.age_stage FROM ai_monitor_report r JOIN ai_monitor_session s ON s.id=r.session_id WHERE r.id=? AND r.child_id=? AND r.source_revision=s.revision",report,c.get("id")));
            if(restricted(r.get("session_id").toString(),actor))throw new RenException("本次内容仅指定安全联系人可查看");
            ChildAgeStages.requireCurrent(r,ChildAgeStages.current(c));session=r.get("session_id");revision=r.get("source_revision");
            snapshot=encode(sourceSnapshot(session));
        }else if(b.get("basedOnPlanId") instanceof String origin&&!origin.isBlank()){
            var prior=required(one("SELECT * FROM ai_monitor_plan WHERE id=? AND child_id=?",origin,c.get("id")));
            ChildAgeStages.requireCurrent(prior,ChildAgeStages.current(c));
            validatePublish(c,prior,actor);session=prior.get("source_session_id");revision=prior.get("source_revision");snapshot=prior.get("source_evidence_json");
            inheritedContext=prior.get("ai_context");
        }else if(b.get("_reviewEvidence") instanceof Map<?,?> evidence){
            snapshot=encode(evidence);
        }
        if(plan==null){
            plan=b.get("creationId") instanceof String key?key:MonitorService.id();
            if(!plan.matches("[a-f0-9]{32}"))throw new RenException("保存标识无效");
            var previous=one("SELECT * FROM ai_monitor_plan WHERE id=?",plan);
            if(previous!=null){
                if(!Objects.equals(previous.get("child_id"),c.get("id"))||MonitorService.longNumber(previous.get("author_id"))!=actor||!"DRAFT".equals(previous.get("status"))
                    ||!Objects.equals(previous.get("goal"),goal)||!Objects.equals(previous.get("style"),style)||MonitorService.number(previous.get("days"))!=days
                    ||!decode(previous.get("spec_json")).equals(spec))throw new RenException("这次保存已处理或内容已变化，请刷新后核对");
                return Map.of("id",plan);
            }
            db.update("INSERT INTO ai_monitor_plan(id,child_id,goal,style,days,author_id,age_stage,spec_json,source_session_id,source_revision,source_evidence_json,source_review_id,review_day) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                plan,c.get("id"),goal,style,days,actor,ChildAgeStages.current(c),encode(spec),session,revision,snapshot,b.get("basedOnReviewId"),review);
            if(inheritedContext!=null)db.update("UPDATE ai_monitor_plan SET ai_context=? WHERE id=?",inheritedContext,plan);
        }else{
            var prior=required(one("SELECT * FROM ai_monitor_plan WHERE id=? AND child_id=? FOR UPDATE",plan,c.get("id")));
            ChildAgeStages.requireCurrent(prior,ChildAgeStages.current(c));
            if(!"DRAFT".equals(prior.get("status")))throw new RenException("已发布计划请复制为新草稿后调整");
            if(sourceRestricted(prior,actor))throw new RenException("本次内容仅指定安全联系人可查看");
            if(db.update("UPDATE ai_monitor_plan SET goal=?,style=?,days=?,spec_json=?,review_day=?,revision=revision+1 WHERE id=? AND revision=?",goal,style,days,encode(spec),review,plan,MonitorService.number(b.get("revision")))!=1)throw new RenException("计划已更新，请刷新后再保存");
        }
        db.update("INSERT INTO ai_monitor_audit(id,family_id,actor_id,action,object_id) VALUES(?,?,?,?,?)",MonitorService.id(),c.get("family_id"),actor,"SUPPORT_PLAN_DRAFTED",plan);
        return Map.of("id",plan);
    }
    public void validatePublish(Map<String,Object> c,Map<String,Object> p,long actor){
        if(sourceRestricted(p,actor))throw new RenException("本次内容仅指定安全联系人可查看");
        if(p.get("source_session_id")!=null){
            String session=p.get("source_session_id").toString();
            if(restricted(session,actor))throw new RenException("本次内容仅指定安全联系人可查看");
        }
        if(!sourceCurrent(p))throw new RenException("来源对话已更新或清除，请根据最新报告重新制定计划");
        var executable=MonitorPlanSpec.parse(p.get("spec_json")==null?null:decode(p.get("spec_json")),p.get("goal").toString());
        if(p.get("ai_context")!=null)MonitorPlanSpec.requireDeviceSpeech(executable);
    }
    public void published(String plan){
        db.update("INSERT INTO ai_monitor_plan_progress(plan_id,child_id) SELECT id,child_id FROM ai_monitor_plan WHERE id=? ON DUPLICATE KEY UPDATE state='READY',step_index=0,invited_at=NULL,invitation_event_id=NULL,session_id=NULL,updated_at=CURRENT_TIMESTAMP(3)",plan);
    }
    Map<String,Object> sourceSnapshot(Object session){
        Map<String,Object> snapshot=new TreeMap<>();
        for(var e:db.queryForList("SELECT id,content,correction FROM ai_monitor_event WHERE session_id=? AND excluded=0 ORDER BY created_at DESC,id DESC LIMIT 120",session))
            snapshot.put(e.get("id").toString(),sourceHash(Objects.toString(e.get("correction"),Objects.toString(e.get("content"),""))));
        return snapshot;
    }
    String sourceHash(String text){try{return HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256").digest(text.getBytes(java.nio.charset.StandardCharsets.UTF_8)));}catch(Exception e){throw new IllegalStateException(e);}}
    boolean sourceCurrent(Map<String,Object> p){
        if(p.get("ai_context")!=null && !MonitorPlanEvidence.current(db,p.get("child_id"),decode(p.get("ai_context"))))return false;
        if(p.get("source_session_id")==null&&p.get("source_evidence_json")==null)return true;
        if(p.get("source_session_id")!=null&&one("SELECT id FROM ai_monitor_session WHERE id=? AND child_id=?",p.get("source_session_id"),p.get("child_id"))==null)return false;
        var snapshot=decode(p.get("source_evidence_json"));
        if(snapshot.isEmpty())return false;
        List<Object> args=new ArrayList<>();args.add(p.get("child_id"));args.addAll(snapshot.keySet());
        String markers=String.join(",",Collections.nCopies(snapshot.size(),"?"));
        var current=db.queryForList("SELECT id,content,correction FROM ai_monitor_event WHERE child_id=? AND excluded=0 AND id IN ("+markers+")",args.toArray());
        if(current.size()!=snapshot.size())return false;
        for(var e:current)if(!snapshot.get(e.get("id").toString()).equals(sourceHash(Objects.toString(e.get("correction"),Objects.toString(e.get("content"),"")))))return false;
        return true;
    }
    boolean sourceRestricted(Map<String,Object> p,long actor){
        if(p.get("ai_context")!=null){
            var scope=one("SELECT m.role,c.share_evidence,c.safety_contact_id FROM ai_monitor_child c JOIN ai_monitor_member m ON m.family_id=c.family_id AND m.user_id=? WHERE c.id=?",actor,p.get("child_id"));
            if(scope==null || !Set.of("OWNER","GUARDIAN").contains(scope.get("role")) || !MonitorService.flag(scope.get("share_evidence")))return true;
            if(MonitorService.longNumber(scope.get("safety_contact_id"))!=actor){
                var context=decode(p.get("ai_context"));
                if(context.get("sessions") instanceof Map<?,?> sessions && !sessions.isEmpty()){
                    var ids=new ArrayList<>(sessions.keySet());
                    for(int i=0;i<ids.size();i+=200){
                        var part=ids.subList(i,Math.min(i+200,ids.size()));
                        if(one("SELECT a.id FROM ai_monitor_alert a JOIN ai_monitor_event e ON e.id=a.event_id WHERE e.session_id IN ("+
                            String.join(",",Collections.nCopies(part.size(),"?"))+") AND (a.category='SAFE_CONTACT' OR a.level='URGENT') LIMIT 1",part.toArray())!=null)return true;
                    }
                }
            }
        }
        if(p.get("source_session_id")!=null&&restricted(p.get("source_session_id").toString(),actor))return true;
        var ids=decode(p.get("source_evidence_json")).keySet();if(ids.isEmpty())return false;
        List<Object> args=new ArrayList<>();args.add(p.get("child_id"));args.addAll(ids);args.add(actor);
        String markers=String.join(",",Collections.nCopies(ids.size(),"?"));
        return one("SELECT a.id FROM ai_monitor_alert a JOIN ai_monitor_event harmed ON harmed.id=a.event_id JOIN ai_monitor_event source ON source.session_id=harmed.session_id WHERE source.child_id=? AND source.id IN ("+markers+") AND a.category='SAFE_CONTACT' AND a.recipient_id<>? LIMIT 1",args.toArray())!=null;
    }
    public List<Map<String,Object>> plans(Object child,String stage,long actor){
        var rows=db.queryForList("SELECT * FROM ai_monitor_plan WHERE child_id=?"+ChildAgeStages.where("",stage)+" ORDER BY created_at DESC,id DESC LIMIT 50",child);
        return prepareRows(rows,actor);
    }
    List<Map<String,Object>> prepareRows(List<Map<String,Object>> rows,long actor){
        for(var p:rows){
            boolean supportsReceipts=p.containsKey("ai_context");
            boolean generated=p.get("ai_context")!=null;
            boolean hidden=sourceRestricted(p,actor) || generated&&!sourceCurrent(p);
            p.remove("ai_context");p.put("generated",generated);
            p.put("restricted",hidden);
            p.remove("source_evidence_json");
            if(hidden){p.remove("spec_json");p.put("spec",Map.of());continue;}
            p.put("spec",p.get("spec_json")==null?MonitorPlanSpec.defaults(p.get("goal").toString()):decode(p.remove("spec_json")));
            var progress=one("SELECT state,step_index,invited_at,updated_at FROM ai_monitor_plan_progress WHERE plan_id=?",p.get("id"));
            p.put("progress",progress==null?Map.of():progress);
            if(supportsReceipts && "PUBLISHED".equals(p.get("status")))p.put("deviceReceived",one("""
                SELECT r.received_at FROM ai_monitor_plan_receipt r JOIN ai_child_primary_device b ON b.device_mac=r.device_mac
                JOIN ai_monitor_child c ON BINARY c.agent_id=BINARY b.agent_id WHERE r.plan_id=? AND r.version=? AND c.id=? LIMIT 1
                """,p.get("id"),p.get("version"),p.get("child_id"))!=null);
            if(Boolean.TRUE.equals(p.get("deviceReceived")))p.put("ownerPractice",one("SELECT state,step_index,updated_at FROM ai_monitor_owner_practice WHERE plan_id=? AND version=? ORDER BY updated_at DESC LIMIT 1",p.get("id"),p.get("version")));
            p.put("activity",db.queryForList("SELECT a.id,a.kind,a.step_index,a.created_at,d.state AS delivery_state FROM ai_monitor_plan_activity a LEFT JOIN ai_monitor_delivery d ON d.event_id=a.event_id WHERE a.plan_id=? ORDER BY a.created_at DESC,a.id DESC LIMIT 30",p.get("id")));
        }
        return rows;
    }
    void activity(Map<String,Object> c,Map<String,Object> p,String event,String kind,int step){
        db.update("INSERT IGNORE INTO ai_monitor_plan_activity(id,child_id,plan_id,event_id,kind,step_index) VALUES(?,?,?,?,?,?)",MonitorService.id(),c.get("id"),p.get("id"),event,kind,step);
    }
    void state(Object plan,String state,int step,String session){db.update("UPDATE ai_monitor_plan_progress SET state=?,step_index=?,session_id=?,updated_at=CURRENT_TIMESTAMP(3) WHERE plan_id=?",state,step,session,plan);}

    /** Called under the child's turn lock. Only this state machine may invite or advance a concrete practice. */
    public void turnFromDevice(Map<String,Object> c,Map<String,Object> s,String event,String text,boolean duplicate,Map<String,Object> result,Map<String,Object> body){
        result.put("devicePlanCapable",Boolean.TRUE.equals(body.get("devicePlanCapable")));
        turn(c,s,event,text,duplicate,result);
    }
    public void turn(Map<String,Object> c,Map<String,Object> s,String event,String text,boolean duplicate,Map<String,Object> result){
        boolean devicePlan=Boolean.TRUE.equals(result.remove("devicePlanCapable"));
        if(c.get("active_plan_id")==null||duplicate||Set.of("URGENT","SAFE_CONTACT","REVIEW").contains(MonitorPolicy.risk(text)))return;
        var p=one("SELECT * FROM ai_monitor_plan WHERE id=? AND child_id=? AND status='PUBLISHED' AND expires_at>? AND age_stage=?",c.get("active_plan_id"),c.get("id"),MonitorService.now(),ChildAgeStages.current(c));
        if(p==null || p.get("spec_json")==null)return; // Legacy plans retain their bounded prompt behavior.
        if(devicePlan || p.get("ai_context")!=null){
            if(!devicePlan || one("SELECT plan_id FROM ai_monitor_plan_receipt WHERE plan_id=? AND version=? AND device_mac=?",
                p.get("id"),p.get("version"),s.get("device_mac"))==null)return;
        }
        result.put("prompt",result.get("prompt")+"\n本份可选方案的陪伴方式是"+MonitorPolicy.STYLES.get(p.get("style"))+"。不要自行增加练习、考核或再次邀请；练习流程由系统按孩子意愿安排。");
        if(!sourceCurrent(p)){
            db.update("UPDATE ai_monitor_plan SET status='PAUSED' WHERE id=?",p.get("id"));
            db.update("UPDATE ai_monitor_child SET active_plan_id=NULL,policy_version=policy_version+1 WHERE id=?",c.get("id"));return;
        }
        // A new parent-published plan must preserve the child's choice for this conversation.
        if(one("SELECT a.id FROM ai_monitor_plan_activity a JOIN ai_monitor_event e ON e.id=a.event_id WHERE a.child_id=? AND e.session_id=? AND a.kind='CHILD_DECLINED' LIMIT 1",c.get("id"),s.get("id"))!=null){
            result.put("prompt",result.get("prompt")+"\n孩子已在本次聊天拒绝练习，继续回应实际表达，不安排练习或再次邀请。");
            if(MonitorPlanSpec.requests(text))result.put("forcedReply","这次先按你的选择不安排练习。可以聊别的，休息后再决定。");
            return;
        }
        var spec=decode(p.get("spec_json"));
        var progress=one("SELECT * FROM ai_monitor_plan_progress WHERE plan_id=? FOR UPDATE",p.get("id"));
        if(progress==null){published(p.get("id").toString());progress=required(one("SELECT * FROM ai_monitor_plan_progress WHERE plan_id=? FOR UPDATE",p.get("id")));}
        String status=progress.get("state").toString(),session=s.get("id").toString();
        int step=MonitorService.number(progress.get("step_index"));
        @SuppressWarnings("unchecked") List<String> steps=(List<String>)spec.get("steps");
        if("COMPLETED".equals(status)){if(MonitorPlanSpec.requests(text))result.put("forcedReply","这份练习已经记录了你的自述。是否在生活中有帮助，可以和家长一起回顾；也可以继续聊别的话题。");return;}
        if(MonitorPlanSpec.declines(text)&&Set.of("ACTIVE","INVITED").contains(status)){
            state(p.get("id"),"DECLINED",step,session);activity(c,p,event,"CHILD_DECLINED",step);
            result.put("forcedReply","我们先停下这份练习，这次聊天不会再邀请。你可以聊自己想聊的，也可以休息。");return;
        }
        boolean sameSession=session.equals(progress.get("session_id"));
        boolean invitationFresh=progress.get("invited_at")!=null && MonitorService.instant(progress.get("invited_at")).plusSeconds(600).isAfter(java.time.Instant.now());
        var invitation=one("SELECT id FROM ai_monitor_event WHERE id=CONCAT('r_',?) AND child_id=? AND session_id=? AND source IN ('GENERATED_REPLY','REVIEW_APPROVED') AND LOCATE(?,content)>0",progress.get("invitation_event_id"),c.get("id"),session,spec.get("invitation"));
        if("INVITED".equals(status)&&sameSession&&invitationFresh&&invitation!=null&&MonitorPlanSpec.accepts(text)){
            state(p.get("id"),"ACTIVE",step,session);activity(c,p,event,"CHILD_ACCEPTED",step);
            deviceLine(result,p,devicePlan,Math.min(step,steps.size()-1),steps.get(Math.min(step,steps.size()-1)));
            result.put("forcedReply",steps.get(Math.min(step,steps.size()-1))+spec.get("stopRule")+"试过后可以说这步完成了，也可以说跳过这一步。");return;
        }
        if("ACTIVE".equals(status)&&MonitorPlanSpec.nextRequested(text)){
            result.put("forcedReply","这一步试过了，还是想跳过？可以说这步完成了，或者跳过这一步，也可以停下。");return;
        }
        if("ACTIVE".equals(status)&&MonitorPlanSpec.advances(text)){
            activity(c,p,event,text.startsWith("跳过")?"CHILD_SKIPPED_STEP":"CHILD_REPORTED_STEP",step);int next=step+1;
            state(p.get("id"),next>=steps.size()?"COMPLETED":"ACTIVE",next,session);
            if(next<steps.size())deviceLine(result,p,devicePlan,next,steps.get(next));
            result.put("forcedReply",next>=steps.size()?"这份练习的流程先到这里，已记录你选择尝试或跳过的回应。现实中有没有帮助，可以之后一起回顾，不需要现在得出结论。":steps.get(next)+"也可以随时停止。试过后可以说这步完成了，也可以说跳过这一步。");return;
        }
        boolean explicit=MonitorPlanSpec.requests(text);
        if("INVITED".equals(status)&&!explicit){
            state(p.get("id"),"PAUSED",step,session);activity(c,p,event,"CHILD_CHANGED_TOPIC",step);return;
        }
        if("ACTIVE".equals(status)){
            if(explicit)deviceLine(result,p,devicePlan,Math.min(step,steps.size()-1),steps.get(Math.min(step,steps.size()-1)));
            if(explicit)result.put("forcedReply","上次停在这一步："+steps.get(Math.min(step,steps.size()-1))+"愿意时可以继续，也可以停下。");
            else result.put("prompt",result.get("prompt")+"\n已有一份孩子同意的可选练习，当前步骤仅作为背景，不要主动重复邀请或要求完成："+encode(Map.of("step",steps.get(Math.min(step,steps.size()-1)),"stopRule",spec.get("stopRule"))));
            return;
        }
        boolean due=progress.get("invited_at")==null || MonitorService.instant(progress.get("invited_at")).atZone(ChildAgeStages.ZONE).toLocalDate().plusDays(MonitorService.number(spec.get("frequencyDays"))).compareTo(LocalDate.now(ChildAgeStages.ZONE))<=0;
        if((explicit || (!sameSession&&due&&MonitorPlanSpec.relevant(p.get("goal").toString(),text))) && !(sameSession&&"DECLINED".equals(status))){
            state(p.get("id"),"INVITED",step,session);
            db.update("UPDATE ai_monitor_plan_progress SET invited_at=?,invitation_event_id=? WHERE plan_id=?",MonitorService.now(),event,p.get("id"));
            activity(c,p,event,"INVITATION_GENERATED",step);
            deviceLine(result,p,devicePlan,-1,spec.get("invitation").toString());
            if(explicit)result.put("forcedReply",spec.get("invitation")+"不愿意也没关系。");
            else {
                result.put("practiceInvitation",spec.get("invitation"));
                result.put("prompt",result.get("prompt")+"\n本轮先回应孩子实际表达，不另提问题或邀请。回复末尾由系统追加一个可选练习邀请。");
            }
        }
    }
    private void deviceLine(Map<String,Object> result,Map<String,Object> plan,boolean capable,int index,String line){
        if(capable)result.put("deviceLine",Map.of("planId",plan.get("id"),"version",plan.get("version"),"index",index,"line",line));
    }
    /** The verified adult's rehearsal never creates a child event or counts toward child progress. */
    void ownerPractice(Map<String,Object> child,Map<String,Object> body,String text,Map<String,Object> result){
        if(!Boolean.TRUE.equals(body.get("devicePlanCapable")) || child.get("active_plan_id")==null)return;
        String mac=MonitorService.text(body,"mac",64),session=MonitorService.text(body,"sessionId",80),event=MonitorService.text(body,"eventId",64);
        var p=one("""
            SELECT p.* FROM ai_monitor_plan p JOIN ai_monitor_plan_receipt r ON r.plan_id=p.id AND r.version=p.version
            WHERE p.id=? AND p.child_id=? AND p.status='PUBLISHED' AND p.expires_at>CURRENT_TIMESTAMP AND r.device_mac=? FOR UPDATE
            """,child.get("active_plan_id"),child.get("id"),mac);
        if(p==null || !ChildAgeStages.current(child).equals(p.get("age_stage")) || !sourceCurrent(p))return;
        var previous=one("SELECT * FROM ai_monitor_owner_practice WHERE plan_id=? AND version=? AND device_mac=?",p.get("id"),p.get("version"),mac);
        boolean same=previous!=null && session.equals(previous.get("session_key"));
        if(same && event.equals(previous.get("last_event"))){result.put("silent",true);result.put("forcedReply","");return;}
        String state=same?previous.get("state").toString():"READY";
        int index=same?MonitorService.number(previous.get("step_index")):0;
        var spec=decode(p.get("spec_json"));
        var steps=(List<?>)spec.get("steps");
        String reply;
        if(Set.of("INVITED","ACTIVE").contains(state) && MonitorPlanSpec.declines(text)) {
            state="DECLINED";reply="好，我们停在这里。";
        } else if("INVITED".equals(state) && MonitorPlanSpec.accepts(text)){
            state="ACTIVE";reply=steps.get(index).toString();deviceLine(result,p,true,index,reply);
        } else if("ACTIVE".equals(state) && MonitorPlanSpec.advances(text)){
            index++;
            if(index>=steps.size()){state="COMPLETED";reply="这次陪伴演练到这里。";}
            else{reply=steps.get(index).toString();deviceLine(result,p,true,index,reply);}
        } else if(MonitorPlanSpec.requests(text)){
            if("DECLINED".equals(state))reply="这次已经选择停下，我们可以聊别的。";
            else if("COMPLETED".equals(state))reply="这次演练已经结束。";
            else if("ACTIVE".equals(state)){reply=steps.get(index).toString();deviceLine(result,p,true,index,reply);}
            else{state="INVITED";reply=spec.get("invitation").toString();deviceLine(result,p,true,-1,reply);}
        } else {
            if("INVITED".equals(state))db.update("UPDATE ai_monitor_owner_practice SET state='PAUSED' WHERE plan_id=? AND version=? AND device_mac=?",p.get("id"),p.get("version"),mac);
            return;
        }
        result.put("forcedReply",reply);
        db.update("""
            INSERT INTO ai_monitor_owner_practice(plan_id,version,device_mac,session_key,last_event,state,step_index)
            VALUES(?,?,?,?,?,?,?) ON DUPLICATE KEY UPDATE session_key=VALUES(session_key),last_event=VALUES(last_event),
              state=VALUES(state),step_index=VALUES(step_index),updated_at=CURRENT_TIMESTAMP(3)
            """,p.get("id"),p.get("version"),mac,session,event,state,index);
    }
    @Transactional public void receipt(Map<String,Object> c,Map<String,Object> b){
        String event=MonitorService.text(b,"eventId",64),sentence=MonitorService.text(b,"sentenceId",64),state=MonitorService.text(b,"state",24),mac=MonitorService.text(b,"mac",64);
        if(!Set.of("GENERATED","TRANSPORT_COMPLETED","DEVICE_READY","INTERRUPTED").contains(state))throw new RenException("播放状态无效");
        required(one("SELECT e.id FROM ai_monitor_event e JOIN ai_monitor_session s ON s.id=e.session_id WHERE e.id=? AND e.child_id=? AND s.device_mac=? AND e.policy_version=? AND s.external_id=? AND s.assent=1",event,c.get("id"),mac,MonitorService.number(b.get("version")),MonitorService.text(b,"sessionId",80)));
        if(!"ACTIVE".equals(c.get("state"))||!MonitorService.flag(c.get("cloud_consent"))||MonitorService.number(c.get("policy_version"))!=MonitorService.number(b.get("version")))return;
        db.update("INSERT INTO ai_monitor_delivery(event_id,child_id,sentence_id,state) VALUES(?,?,?,?) ON DUPLICATE KEY UPDATE state=IF(sentence_id=VALUES(sentence_id) AND (state='GENERATED' OR VALUES(state)='INTERRUPTED' OR (state='TRANSPORT_COMPLETED' AND VALUES(state)='DEVICE_READY')),VALUES(state),state),updated_at=CURRENT_TIMESTAMP(3)",event,c.get("id"),sentence,state);
    }
}
