package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Timestamp;
import java.time.*;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.monitor.ChildAgeStages;

/** Daily tasks are durable and bounded. Scoring never mistakes reading or task creation for mastery. */
@Component @RequiredArgsConstructor
public class EducationLearningFlow {
    static final ZoneId ZONE=ZoneId.of("Asia/Shanghai");
    private final JdbcTemplate db;
    private final ObjectMapper json;
    private final EducationCatalog catalog;
    @Autowired(required=false) private WordLearning words;
    Clock clock=Clock.system(ZONE);
    static String digest(String text) {
        try{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));}
        catch(Exception e){throw new IllegalStateException(e);}
    }
    Map<String,Object> one(String sql,Object... args){var rows=db.queryForList(sql,args);return rows.isEmpty()?null:rows.getFirst();}
    JsonNode parse(Object raw){try{return json.readTree(raw.toString());}catch(Exception e){throw new RenException("学习资料版本无法读取");}}
    String stage(String child){return new ChildAgeStages(db).current(child);}
    Timestamp now(){return Timestamp.from(clock.instant());}
    LocalDate today(){return LocalDate.now(clock.withZone(ZONE));}
    Map<String,Object> lockedProfile(String child) {
        EducationService.required(one("SELECT id FROM ai_monitor_child WHERE id=? AND state<>'DELETED' FOR UPDATE",child));
        var p=EducationService.required(one("SELECT * FROM ai_edu_profile WHERE child_id=? FOR UPDATE",child));
        if(!EducationService.flag(p.get("enabled"))||!EducationService.flag(p.get("cloud_consent")))throw new RenException("请先开启学习设置");
        return p;
    }
    JsonNode snapshot(Map<String,Object> run){return run.get("lesson_snapshot")==null?catalog.lesson(run.get("lesson_id").toString()):parse(run.get("lesson_snapshot"));}
    JsonNode plannedLesson(Map<String,Object> plan,String id) {
        if(plan!=null&&plan.get("lesson_snapshots")!=null){var value=parse(plan.get("lesson_snapshots")).path(id);if(value.isObject())return value;}
        return catalog.lesson(id);
    }
    Map<String,Object> activePlan(String child,Map<String,Object> p,String stage) {
        return p.get("active_plan_id")==null?null:one("SELECT * FROM ai_edu_plan WHERE id=? AND child_id=? AND age_stage=? AND status='PUBLISHED' AND CURRENT_TIMESTAMP<TIMESTAMPADD(DAY,days,published_at)",p.get("active_plan_id"),child,stage);
    }
    String reviewLesson(String child,Map<String,Object> review) {
        if("LESSON".equals(review.get("item_type")))return review.get("item_key").toString();
        if(words==null)throw new RenException("字词练习服务暂不可用");
        Map<String,Object> target=review.get("target_json")==null?Map.of("query",review.get("item_key"),"goal","meaning"):json.convertValue(parse(review.get("target_json")),Map.class);
        return ((Map<?,?>)words.create(child,target)).get("lessonId").toString();
    }
    boolean addTask(String child,String stage,int grade,Map<String,Object> plan,String purpose,JsonNode lesson,Map<String,Object> review,int position) {
        String planId=plan==null?null:plan.get("id").toString();
        String key=digest(purpose+"|"+lesson.path("id").asText()+"|"+Objects.toString(planId,"")+"|"+(plan==null?"":plan.get("published_at")));
        // Reuse only this plan/day/key's never-started cache. Historical keys and every attempted task stay intact.
        int minutes=Math.max(3,Math.min(20,lesson.path("minutes").asInt(6)));
        int restored=db.update("""
            UPDATE ai_edu_daily_task SET grade=?,review_id=?,review_revision=?,lesson_snapshot=?,minutes=?,position_index=?,status='READY',updated_at=?
            WHERE child_id=? AND age_stage=? AND study_day=? AND task_key=? AND status='SUPERSEDED' AND run_id IS NULL
            """,grade,review==null?null:review.get("id"),review==null?null:review.get("schedule_revision"),lesson.toString(),minutes,position,now(),child,stage,java.sql.Date.valueOf(today()),key);
        if(restored>0)return true;
        return db.update("""
            INSERT IGNORE INTO ai_edu_daily_task(id,child_id,age_stage,grade,study_day,task_key,plan_id,purpose,lesson_id,review_id,review_revision,lesson_snapshot,minutes,position_index)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,EducationService.id(),child,stage,grade,java.sql.Date.valueOf(today()),key,planId,purpose,lesson.path("id").asText(),review==null?null:review.get("id"),review==null?null:review.get("schedule_revision"),lesson.toString(),minutes,position)>0;
    }
    /** Called after family authorization. The child lock serializes web, voice and repeated daily builds. */
    @Transactional public Map<String,Object> today(String child) {
        var p=lockedProfile(child);String stage=stage(child);int grade=EducationService.number(p.get("grade"));
        var plan=activePlan(child,p,stage);
        boolean unavailable=p.get("active_plan_id")!=null&&plan==null;
        var day=java.sql.Date.valueOf(today());
        db.update("UPDATE ai_edu_daily_task SET status='SUPERSEDED',updated_at=? WHERE child_id=? AND age_stage=? AND status IN ('READY','ACTIVE') AND (grade<>? OR NOT(plan_id <=> ?) OR status='READY' AND study_day<?)",now(),child,stage,grade,plan==null?null:plan.get("id"),day);
        db.update("UPDATE ai_edu_daily_task SET study_day=?,updated_at=? WHERE child_id=? AND age_stage=? AND status='ACTIVE' AND study_day<? AND grade=? AND plan_id <=> ?",day,now(),child,stage,day,grade,plan==null?null:plan.get("id"));
        var tasks=rows(child,stage,day);
        // Once a day has tasks, polling cannot add an unbounded backlog. Explicit rebuild keeps completed evidence.
        if(!unavailable) {
            int budget=plan==null?10:EducationService.number(plan.get("minutes")),used=tasks.stream().mapToInt(t->EducationService.number(t.get("minutes"))).sum(),position=tasks.size();
            int reviews=(plan==null?2:EducationService.number(plan.get("daily_review_limit")))-(int)tasks.stream().filter(t->"REVIEW".equals(t.get("purpose"))).count();
            int newLimit=(plan==null?1:EducationService.number(plan.get("daily_new_limit")))-(int)tasks.stream().filter(t->"NEW".equals(t.get("purpose"))).count();
            if(plan==null||EducationService.flag(plan.get("include_reviews"))) {
                for(var review:db.queryForList("SELECT v.* FROM ai_edu_review v WHERE v.child_id=? AND v.age_stage=? AND v.due_at<=? AND NOT EXISTS(SELECT 1 FROM ai_edu_daily_task t WHERE t.review_id=v.id AND t.status IN ('ACTIVE','WAITING') AND t.review_revision=v.schedule_revision) ORDER BY v.due_at,v.id LIMIT 50",child,stage,now())) {
                    if(reviews<=0)break;
                    try {
                        String id=reviewLesson(child,review);var original=catalog.lesson(id);catalog.suitable(id,grade);
                        var lesson=EducationReviewVariants.select(original,review);
                        int minutes=Math.max(3,lesson.path("minutes").asInt(6));
                        if(used>0&&used+minutes>budget)continue;
                        if(addTask(child,stage,grade,plan,"REVIEW",lesson,review,position)){position++;used+=minutes;reviews--;}
                    } catch(RenException unavailableLesson) { /* Old-grade or withdrawn materials remain visible for guardian repair. */ }
                }
            }
            var ids=new ArrayList<String>();
            if(plan!=null)for(var id:parse(plan.get("lesson_ids")))ids.add(id.asText());
            else for(var item:catalog.lessons(grade))if(item.get("id").toString().startsWith(grade==0?"preschool-":"graded-")||item.get("id").toString().startsWith("unit-"))ids.add(item.get("id").toString());
            for(String id:ids) {
                if(newLimit<=0)break;
                String completedSql="SELECT 1 FROM ai_edu_run WHERE child_id=? AND age_stage=? AND grade=? AND lesson_id=? AND status='COMPLETED' AND purpose<>'REVIEW'";
                boolean completed=plan==null?one(completedSql+" LIMIT 1",child,stage,grade,id)!=null:
                    one(completedSql+" AND plan_id=? AND created_at>=? LIMIT 1",child,stage,grade,id,plan.get("id"),plan.get("published_at"))!=null;
                if(completed)continue;
                var lesson=plannedLesson(plan,id);int minutes=Math.max(3,lesson.path("minutes").asInt(6));
                if(used>0&&used+minutes>budget)continue;
                if(addTask(child,stage,grade,plan,"NEW",lesson,null,position)){position++;used+=minutes;newLimit--;}
            }
            tasks=rows(child,stage,day);
        }
        var result=new LinkedHashMap<String,Object>();result.put("day",today().toString());result.put("tasks",tasks);
        result.put("targetMinutes",plan==null?10:plan.get("minutes"));result.put("planUnavailable",unavailable);
        result.put("completed",tasks.stream().filter(t->"DONE".equals(t.get("status"))).count());
        result.put("notice",unavailable?"计划已暂停或到期，请检查计划后继续。":tasks.isEmpty()?"今天没有待学任务，可以选择课程或字词练习。":"按预计时长安排，已完成作答与掌握情况分别记录。");
        return result;
    }
    List<Map<String,Object>> rows(String child,String stage,java.sql.Date day) {
        var rows=db.queryForList("SELECT id,purpose,lesson_id,lesson_snapshot,minutes,status,outcome,run_id,position_index FROM ai_edu_daily_task WHERE child_id=? AND age_stage=? AND study_day=? AND status<>'SUPERSEDED' ORDER BY position_index,created_at,id",child,stage,day);
        for(var row:rows){row.put("title",parse(row.remove("lesson_snapshot")).path("title").asText());}
        return rows;
    }
    @Transactional public Map<String,Object> task(String child,String requested,boolean reviewOnly) {
        today(child);String stage=stage(child);
        String extra=requested==null?"": " AND id=?";
        String query="SELECT * FROM ai_edu_daily_task WHERE child_id=? AND age_stage=? AND study_day=? AND status IN ('READY','ACTIVE')"+(reviewOnly?" AND purpose='REVIEW'":"")+extra+" ORDER BY CASE status WHEN 'ACTIVE' THEN 0 ELSE 1 END,position_index,id LIMIT 1 FOR UPDATE";
        var task=requested==null?one(query,child,stage,java.sql.Date.valueOf(today())):one(query,child,stage,java.sql.Date.valueOf(today()),requested);
        return task;
    }
    @Transactional public void rebuild(String child) {
        lockedProfile(child);
        db.update("UPDATE ai_edu_daily_task SET status='SUPERSEDED',updated_at=? WHERE child_id=? AND age_stage=? AND study_day=? AND status='READY'",now(),child,stage(child),java.sql.Date.valueOf(today()));
        // Keep superseded rows. addTask may reactivate only a matching never-started stable key.

    }
    @Transactional public void attach(Map<String,Object> task,String run) {
        db.update("UPDATE ai_edu_daily_task SET run_id=?,status='ACTIVE',updated_at=? WHERE id=? AND child_id=?",run,now(),task.get("id"),task.get("child_id"));
        db.update("UPDATE ai_edu_run SET purpose=?,task_id=?,review_id=?,plan_id=?,lesson_snapshot=?,lesson_version=? WHERE id=? AND child_id=?",task.get("purpose"),task.get("id"),task.get("review_id"),task.get("plan_id"),task.get("lesson_snapshot"),digest(task.get("lesson_snapshot").toString()),run,task.get("child_id"));
    }
    /** One assessment per completed run. A correction reuses its original interval instead of multiplying again. */
    @Transactional public void reconcile(String runId) {
        var candidate=one("SELECT child_id FROM ai_edu_run WHERE id=?",runId);if(candidate==null)return;
        String child=candidate.get("child_id").toString();
        EducationService.required(one("SELECT id FROM ai_monitor_child WHERE id=? FOR UPDATE",child));
        var authorization=one("SELECT enabled,cloud_consent FROM ai_edu_profile WHERE child_id=?",child);
        if(authorization==null||!EducationService.flag(authorization.get("enabled"))||!EducationService.flag(authorization.get("cloud_consent")))return;
        var run=one("SELECT * FROM ai_edu_run WHERE id=? FOR UPDATE",runId);
        if(run==null||!"COMPLETED".equals(run.get("status")))return;
        var answers=db.queryForList("SELECT id,revision,ai_status,ai_score,human_score FROM ai_edu_answer WHERE run_id=? ORDER BY step_index",runId);
        int score=100;boolean waiting=answers.size()!=snapshot(run).path("steps").size();
        for(var answer:answers) {
            Object value=answer.get("human_score");
            if(value==null&&"DONE".equals(answer.get("ai_status")))value=answer.get("ai_score");
            if(value==null)waiting=true;else score=Math.min(score,EducationService.number(value));
        }
        String result=waiting?"WAITING":score>=80?"MASTERED":"NEEDS_PRACTICE";
        db.update("UPDATE ai_edu_daily_task SET status=?,outcome=?,updated_at=? WHERE run_id=? AND child_id=?",waiting?"WAITING":"DONE",result,now(),runId,child);
        if(!"REVIEW".equals(run.get("purpose"))||run.get("review_id")==null)return;
        var review=one("SELECT * FROM ai_edu_review WHERE id=? AND child_id=? FOR UPDATE",run.get("review_id"),child);if(review==null)return;
        String evidence=digest(answers.toString());
        var attempt=one("SELECT * FROM ai_edu_review_attempt WHERE run_id=? FOR UPDATE",runId);
        if(attempt!=null&&evidence.equals(attempt.get("evidence_version")))return;
        int base=attempt==null?EducationService.number(review.get("interval_days")):EducationService.number(attempt.get("base_interval"));
        if(attempt==null)db.update("INSERT INTO ai_edu_review_attempt(run_id,child_id,review_id,base_interval,completed_at) VALUES(?,?,?,?,?)",runId,child,review.get("id"),base,run.get("completed_at")==null?now():run.get("completed_at"));
        var task=run.get("task_id")==null?null:one("SELECT review_revision FROM ai_edu_daily_task WHERE id=?",run.get("task_id"));
        boolean ownsSchedule=runId.equals(review.get("last_run_id"))||task!=null&&EducationService.number(task.get("review_revision"))==EducationService.number(review.get("schedule_revision"));
        db.update("UPDATE ai_edu_review_attempt SET evidence_version=?,score=?,result=?,updated_at=? WHERE run_id=?",evidence,waiting?null:score,result,now(),runId);
        if(!ownsSchedule)return; // A later guardian decision or review run owns the schedule.
        if(waiting) {
            if(runId.equals(review.get("last_run_id")))db.update("UPDATE ai_edu_review SET status='DUE',due_at=LEAST(due_at,?),updated_at=? WHERE id=?",now(),now(),review.get("id"));
            return;
        }
        var p=one("SELECT retention_days FROM ai_edu_profile WHERE child_id=?",child);if(p==null)return;
        int maximum=Math.min(30,Math.max(1,EducationService.number(p.get("retention_days"))-1));
        int interval=score>=80?Math.min(maximum,Math.max(1,base)*2):1;
        db.update("UPDATE ai_edu_review SET interval_days=?,due_at=?,status='REVIEWED',schedule_revision=schedule_revision+IF(last_run_id <=> ?,0,1),last_run_id=?,last_result_at=?,updated_at=? WHERE id=? AND child_id=?",interval,Timestamp.from(clock.instant().plus(Duration.ofDays(interval))),runId,runId,run.get("completed_at")==null?now():run.get("completed_at"),now(),review.get("id"),child);
        db.update("UPDATE ai_edu_review_attempt SET applied=1 WHERE run_id=?",runId);
    }
    @Transactional public String recordTeaching(String child,String run,int step,String event,String kind,String request,String reply,Object revision) {
        var p=lockedProfile(child);
        if(!Objects.equals(p.get("revision"),revision))throw new RenException("学习设置已变化，请重试");
        if(!Set.of("SIMPLE","HINT","EXAMPLE","STEPS","EXPLAIN").contains(kind))throw new RenException("教学请求无效");
        db.update("INSERT IGNORE INTO ai_edu_teaching_event(id,child_id,run_id,step_index,event_id,kind,request_text,reply_text) SELECT ?,?,?,?,?,?,?,? FROM ai_edu_run WHERE id=? AND child_id=? AND status='ACTIVE' AND cursor_index=?",EducationService.id(),child,run,step,event,kind,request,reply,run,child,step);
        var saved=one("SELECT reply_text,step_index,request_text FROM ai_edu_teaching_event WHERE run_id=? AND child_id=? AND event_id=?",run,child,event);
        if(saved==null||EducationService.number(saved.get("step_index"))!=step||!request.equals(saved.get("request_text")))throw new RenException("题目已变化，请重试");
        return saved.get("reply_text").toString();
    }
    int supportLevel(String child,String lesson,int grade,String currentRun) {
        var prior=db.queryForList("""
            SELECT r.id,MIN(COALESCE(a.human_score,IF(a.ai_status='DONE',a.ai_score,NULL))) AS score,
                   SUM(COALESCE(a.human_score,IF(a.ai_status='DONE',a.ai_score,NULL)) IS NULL) AS pending
            FROM ai_edu_run r JOIN ai_edu_answer a ON a.run_id=r.id
            WHERE r.child_id=? AND r.lesson_id=? AND r.grade=? AND r.status='COMPLETED' AND r.id<>?
            GROUP BY r.id ORDER BY MAX(r.completed_at) DESC,r.id DESC LIMIT 2
            """,child,lesson,grade,currentRun);
        int level=0;
        for(var row:prior){if(EducationService.number(row.get("pending"))!=0||row.get("score")==null||EducationService.number(row.get("score"))>=80)break;level++;}
        return level;
    }
}
