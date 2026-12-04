package xiaozhi.modules.education;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.sql.Timestamp;
import java.time.*;
import java.util.*;
import java.util.regex.Pattern;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import jakarta.annotation.PreDestroy;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.monitor.ChildAgeStages;
import xiaozhi.modules.security.user.SecurityUser;

@Service
@RequiredArgsConstructor
public class EducationService {
    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger(EducationService.class);
    private final JdbcTemplate db;
    private final ObjectMapper json;
    private final EducationCatalog catalog;
    private final EducationAi ai;
    @org.springframework.beans.factory.annotation.Autowired private xiaozhi.modules.mall.MallReadingBooks mallBooks;
    @org.springframework.beans.factory.annotation.Autowired
    private xiaozhi.modules.pet.PetService pets;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private WordLearning wordLearning;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private WordLessonRepository wordLessons;
    @org.springframework.beans.factory.annotation.Autowired private FamilyReadingLibrary familyReading;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private EducationLearningFlow learningFlow;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private EducationCourseLibrary courseLibrary;
    @org.springframework.beans.factory.annotation.Autowired(required=false) private EducationReports learningReports;
    private final AtomicBoolean gradingBusy=new AtomicBoolean();
    private final ExecutorService gradingWorker=Executors.newSingleThreadExecutor(r->{Thread t=new Thread(r,"education-grading");t.setDaemon(true);return t;});
    static String id(){return UUID.randomUUID().toString().replace("-","");}
    static Timestamp now(){return Timestamp.from(Instant.now());}
    private static Timestamp weekStart(){
        ZoneId zone=ZoneId.of("Asia/Shanghai");
        return Timestamp.from(LocalDate.now(zone).with(DayOfWeek.MONDAY).atStartOfDay(zone).toInstant());
    }
    static int number(Object value){return value==null?0:Integer.parseInt(value.toString());}
    static boolean flag(Object value){return Boolean.TRUE.equals(value)||"1".equals(String.valueOf(value));}
    static String text(Map<String,?> value,String key,int max){Object raw=value.get(key); if(!(raw instanceof String s)||s.isBlank()||s.strip().length()>max)throw new RenException("请检查"+key+"的长度与内容");return s.strip();}
    Map<String,Object> one(String sql,Object... args){var rows=db.queryForList(sql,args);return rows.isEmpty()?null:rows.getFirst();}
    static Map<String,Object> required(Map<String,Object> row){if(row==null)throw new RenException("记录不存在或无权访问");return row;}
    Map<String,Object> child(String childId,boolean write){
        Long user=SecurityUser.getUserId(); if(user==null)throw new RenException("请先登录");
        Map<String,Object> c=required(one("SELECT c.*,m.role AS member_role FROM ai_monitor_child c JOIN ai_monitor_member m ON m.family_id=c.family_id WHERE c.id=? AND m.user_id=? AND c.state<>'DELETED'",childId,user));
        if(write&&!Set.of("OWNER","GUARDIAN").contains(c.get("member_role")))throw new RenException("仅家庭监护成员可操作学习数据");
        return c;
    }
    Map<String,Object> profile(String childId){return required(one("SELECT * FROM ai_edu_profile WHERE child_id=?",childId));}
    String currentAgeStage(String childId){return new ChildAgeStages(db).current(childId);}
    private void enabled(Map<String,Object> p){if(!flag(p.get("enabled"))||!flag(p.get("cloud_consent")))throw new RenException("请先由监护成员开启学习并确认模型处理说明");}
    String encode(Object value){try{return json.writeValueAsString(value);}catch(Exception e){throw new RenException("学习数据格式无效");}}
    <T>T decode(String value,Class<T> type){try{return json.readValue(value,type);}catch(Exception e){throw new RenException("学习数据格式无效");}}
    public Object view(Object value){
        if(value instanceof Map<?,?> map){Map<String,Object> out=new LinkedHashMap<>(); map.forEach((key,v)->{String[] parts=key.toString().split("_");StringBuilder k=new StringBuilder(parts[0]);for(int i=1;i<parts.length;i++)if(!parts[i].isEmpty())k.append(Character.toUpperCase(parts[i].charAt(0))).append(parts[i].substring(1));out.put(k.toString(),view(v));});return out;}
        if(value instanceof List<?> list)return list.stream().map(this::view).toList();
        if(value instanceof Timestamp t)return t.toInstant().atZone(ZoneId.of("Asia/Shanghai")).toOffsetDateTime().toString();
        if(value instanceof LocalDateTime t)return t.atZone(ZoneId.of("Asia/Shanghai")).toOffsetDateTime().toString();
        if(value instanceof Long n&&(n>9007199254740991L||n< -9007199254740991L))return n.toString();return value;
    }
    public Object workspace(String childId){return workspace(childId,null);}
    /** The management view pages the complete history; workspace remains a bounded summary. */
    public Map<String,Object> plans(String childId,String ageStage,int page,int pageSize,String status,String query){
        var c=child(childId,false);
        String selected=ChildAgeStages.resolve(c,ageStage), own=ChildAgeStages.where("",selected);
        if(!Set.of("","DRAFT","PUBLISHED","PAUSED","EXPIRED").contains(status))throw new RenException("请选择有效的计划状态");
        String keyword=query==null?"":query.trim();
        if(keyword.length()>100)throw new RenException("计划搜索词最多100字");
        int size=Math.max(1,Math.min(50,pageSize)), current=Math.max(1,Math.min(1000000,page));
        String source="""
            (SELECT id,child_id,title,lesson_ids,minutes,days,weekly_lessons,age_stage,created_at,published_at,
                    TIMESTAMPADD(DAY,days,published_at) AS ends_at,
                    CASE WHEN status='PUBLISHED' AND TIMESTAMPADD(DAY,days,published_at)<=CURRENT_TIMESTAMP
                         THEN 'EXPIRED' ELSE status END AS status
             FROM ai_edu_plan WHERE child_id=?
            """+own+") plan_history";
        String filter=" WHERE 1=1";
        var args=new ArrayList<Object>();args.add(childId);
        if(!status.isEmpty()){filter+=" AND status=?";args.add(status);}
        if(!keyword.isEmpty()){filter+=" AND title LIKE ? ESCAPE '!'";args.add("%"+keyword.replace("!","!!").replace("%","!%").replace("_","!_")+"%");}
        long total=db.queryForObject("SELECT COUNT(*) FROM "+source+filter,Long.class,args.toArray());
        args.add(size);args.add((current-1)*size);
        var items=db.queryForList("SELECT * FROM "+source+filter+" ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",args.toArray());
        return Map.of("items",items,"total",total,"page",current,"pageSize",size);
    }
    public Object workspace(String childId,String ageStage){
        var c=child(childId,false);
        String selected=ChildAgeStages.resolve(c,ageStage), own=ChildAgeStages.where("",selected); var p=one("SELECT * FROM ai_edu_profile WHERE child_id=?",childId);
        Map<String,Object> out=new LinkedHashMap<>();out.put("role",c.get("member_role"));out.put("profile",p);if(ageStage!=null)out.putAll(new ChildAgeStages(db).describe(c,ageStage));
        out.put("suggestedGrade", "3-5".equals(ChildAgeStages.current(c)) ? 0 : 3);
        if(p==null)return out;
        int grade=number(p.get("grade"));var available=new ArrayList<>(catalog.lessons(grade));if(wordLessons!=null)available.addAll(wordLessons.list(childId,selected==null?currentAgeStage(childId):selected));if(courseLibrary!=null)available.addAll(courseLibrary.available(childId,selected==null?currentAgeStage(childId):selected,grade));out.put("lessons",available);
        out.put("plans",db.queryForList("""
            SELECT id,child_id,title,lesson_ids,minutes,days,weekly_lessons,age_stage,created_at,published_at,
                   TIMESTAMPADD(DAY,days,published_at) AS ends_at,
                   CASE WHEN status='PUBLISHED' AND TIMESTAMPADD(DAY,days,published_at)<=CURRENT_TIMESTAMP
                        THEN 'EXPIRED' ELSE status END AS status
            FROM ai_edu_plan WHERE child_id=?
            """+own+" ORDER BY created_at DESC LIMIT 30",childId));
        String currentStage = ChildAgeStages.current(c);
        if ((selected == null || selected.equals(currentStage)) && p.get("active_plan_id") != null) {
            out.put("currentPlan", activePlan(childId, p.get("active_plan_id"), currentStage));
        }
        var reviews=db.queryForList("SELECT * FROM ai_edu_review WHERE child_id=?"+own+" ORDER BY due_at LIMIT 100",childId);if(wordLearning!=null)wordLearning.enrichReviews(childId,selected==null?currentAgeStage(childId):selected,reviews);out.put("reviews",reviews);
        out.put("runs",db.queryForList("SELECT id,lesson_id,grade,device_mac,cursor_index,status,age_stage,purpose,task_id,plan_id,lesson_version,created_at,updated_at FROM ai_edu_run WHERE child_id=?"+own+" ORDER BY updated_at DESC LIMIT 30",childId));
        if(selected==null||selected.equals(currentStage)){
            String stage=currentStage;
            Timestamp monday=weekStart();
            var summary=new LinkedHashMap<String,Object>();
            summary.put("completedLessons",db.queryForObject("""
                SELECT COUNT(DISTINCT lesson_id) FROM ai_edu_run
                WHERE child_id=? AND age_stage=? AND status='COMPLETED' AND updated_at>=?
                """,Integer.class,childId,stage,monday));
            summary.put("answeredQuestions",db.queryForObject("""
                SELECT COUNT(*) FROM ai_edu_answer a JOIN ai_edu_run r ON r.id=a.run_id
                WHERE a.child_id=? AND r.age_stage=? AND a.created_at>=?
                """,Integer.class,childId,stage,monday));
            summary.put("reviewsDue",db.queryForObject("""
                SELECT COUNT(*) FROM ai_edu_review
                WHERE child_id=? AND age_stage=? AND due_at<=?
                """,Integer.class,childId,stage,now()));
            out.put("weeklyLearning",summary);
        }
        if(learningFlow!=null&&(selected==null||selected.equals(currentStage))&&flag(p.get("enabled"))&&flag(p.get("cloud_consent")))out.put("today",learningFlow.today(childId));
        out.put("books",shelf(c,childId,grade,"",selected==null?currentStage:selected));return out;
    }
    @Transactional public Object createChild(String family,Map<String,Object> body){
        Long user=SecurityUser.getUserId();var member=required(one("SELECT role FROM ai_monitor_member WHERE family_id=? AND user_id=?",family,user));
        if(!Set.of("OWNER","GUARDIAN").contains(member.get("role")))throw new RenException("仅监护成员可添加档案");
        LocalDate birth;try{birth=LocalDate.parse(text(body,"birthDate",10));}catch(Exception e){throw new RenException("出生日期无效");}
        int age=Period.between(birth,LocalDate.now(ZoneId.of("Asia/Shanghai"))).getYears();if(age<3||age>20)throw new RenException("学习档案支持3—20岁；学前请选择学前启蒙，入学后按实际年级选择");
        String key=id();db.update("INSERT INTO ai_monitor_child(id,family_id,nickname,birth_date,state) VALUES(?,?,?,?,'EDUCATION_ONLY')",key,family,text(body,"nickname",40),birth);return Map.of("id",key);
    }
    @Transactional public void saveProfile(String childId,Map<String,Object> body){
        child(childId,true);int grade=number(body.get("grade")),retention=number(body.getOrDefault("retentionDays",90));
        lockLearningChild(childId);
        var previous=one("SELECT grade FROM ai_edu_profile WHERE child_id=? FOR UPDATE",childId);
        if(grade<0||grade>12||!Set.of(7,30,90,365).contains(retention))throw new RenException("请选择学前启蒙或实际年级，并检查记录保留期限");
        boolean active=flag(body.get("enabled")),consent=flag(body.get("cloudConsent"));
        if(active&&!consent)throw new RenException("开启前请确认学习记录与模型处理说明");
        String semester=text(body,"semester",8);if(!Set.of("上","下").contains(semester))throw new RenException("请选择学期");
        db.update("INSERT INTO ai_edu_profile(child_id,grade,semester,textbook,enabled,cloud_consent,retention_days) VALUES(?,?,?,?,?,?,?) ON DUPLICATE KEY UPDATE grade=VALUES(grade),semester=VALUES(semester),textbook=VALUES(textbook),enabled=VALUES(enabled),cloud_consent=VALUES(cloud_consent),retention_days=VALUES(retention_days),revision=revision+1,updated_at=?",childId,grade,semester,text(body,"textbook",100),active,consent,retention,now());
        boolean changedGrade=previous!=null&&number(previous.get("grade"))!=grade;
        if(!active||!consent||changedGrade)db.update("UPDATE ai_edu_run SET status='PAUSED',updated_at=? WHERE child_id=? AND status='ACTIVE'",now(),childId);
        if(changedGrade){
            db.update("UPDATE ai_edu_plan SET status='PAUSED' WHERE child_id=? AND status='PUBLISHED'",childId);
            db.update("UPDATE ai_edu_profile SET active_plan_id=NULL WHERE child_id=?",childId);
        }
        db.update("INSERT INTO ai_edu_event(id,child_id,kind,item_id,source,actor_id,age_stage) VALUES(?,?,'PROFILE_SETTINGS',?,'PARENT',?,?)",id(),childId,active?"ENABLED":"PAUSED",SecurityUser.getUserId(),new ChildAgeStages(db).current(childId));
    }
    @Transactional public Object savePlan(String childId,Map<String,Object> b){
        child(childId,true);var p=planProfileForUpdate(childId);enabled(p);int minutes=number(b.get("minutes")),days=number(b.get("days"));
        if(minutes<3||minutes>30||days<1||days>30)throw new RenException("每日3—30分钟，计划1—30天");
        if(!(b.get("lessonIds") instanceof List<?> ids)||ids.isEmpty()||ids.size()>20||ids.stream().anyMatch(i->!(i instanceof String))||new HashSet<>(ids).size()!=ids.size())throw new RenException("请选择1—20节不同的课程");
        Integer weeklyLessons = b.get("weeklyLessons") == null ? null : number(b.get("weeklyLessons"));
        if (weeklyLessons != null && (weeklyLessons < 1 || weeklyLessons > ids.size()))
            throw new RenException("每周目标应为 1 节至本计划的课程总数");
        for(Object lesson:ids)suitable(childId,lesson.toString(),number(p.get("grade")));
        int dailyNew=number(b.getOrDefault("dailyNewLimit",2)),dailyReview=number(b.getOrDefault("dailyReviewLimit",3));
        if(dailyNew<1||dailyNew>5||dailyReview<0||dailyReview>5)throw new RenException("每日新课1—5节，复习0—5项");
        String plan=id();db.update("INSERT INTO ai_edu_plan(id,child_id,title,lesson_ids,minutes,days,age_stage,weekly_lessons,daily_new_limit,daily_review_limit,include_reviews) VALUES(?,?,?,?,?,?,?,?,?,?,?)",plan,childId,text(b,"title",80),encode(ids),minutes,days,currentAgeStage(childId),weeklyLessons,dailyNew,dailyReview,!Boolean.FALSE.equals(b.get("includeReviews")));return Map.of("id",plan);
    }
    void lockLearningChild(String childId) {
        required(one("SELECT id FROM ai_monitor_child WHERE id=? AND state<>'DELETED' FOR UPDATE",childId));
    }

    private Map<String,Object> planProfileForUpdate(String childId) {
        lockLearningChild(childId);
        return required(one("SELECT * FROM ai_edu_profile WHERE child_id=? FOR UPDATE",childId));
    }

    @Transactional public void publish(String childId,String planId){
        child(childId,true);var p=planProfileForUpdate(childId);enabled(p);var plan=required(one("""
            SELECT *,CURRENT_TIMESTAMP<TIMESTAMPADD(DAY,days,published_at) AS current_plan
            FROM ai_edu_plan WHERE id=? AND child_id=? FOR UPDATE
            """,planId,childId));
        ChildAgeStages.requireCurrent(plan,new ChildAgeStages(db).current(childId));
        if (planId.equals(p.get("active_plan_id")) && "PUBLISHED".equals(plan.get("status")) && flag(plan.get("current_plan"))) return;
        for(Object key:decode(plan.get("lesson_ids").toString(),List.class))suitable(childId,key.toString(),number(p.get("grade")));
        db.update("UPDATE ai_edu_profile SET active_plan_id=?,revision=revision+1,updated_at=? WHERE child_id=?",planId,now(),childId);
        db.update("UPDATE ai_edu_plan SET status='PAUSED' WHERE child_id=? AND status='PUBLISHED'",childId);
        var snapshots=new LinkedHashMap<String,Object>();
        for(Object key:decode(plan.get("lesson_ids").toString(),List.class))snapshots.put(key.toString(),catalog.lesson(key.toString()));
        db.update("UPDATE ai_edu_plan SET status='PUBLISHED',published_at=?,lesson_snapshots=?,workflow_version=2 WHERE id=? AND child_id=?",now(),encode(snapshots),planId,childId);
        if(learningFlow!=null)learningFlow.rebuild(childId);
    }
    @Transactional public void pausePlan(String childId){
        child(childId,true);
        var p=planProfileForUpdate(childId);
        if (p.get("active_plan_id")==null) return;
        db.update("""
            UPDATE ai_edu_plan
            SET status=IF(CURRENT_TIMESTAMP>=TIMESTAMPADD(DAY,days,published_at),'EXPIRED','PAUSED')
            WHERE child_id=? AND id=? AND status='PUBLISHED'
            """,childId,p.get("active_plan_id"));
        db.update("UPDATE ai_edu_profile SET active_plan_id=NULL,revision=revision+1 WHERE child_id=?",childId);
    }

    Map<String, Object> activePlan(String childId, Object planId, String ageStage) {
        var plan = one("""
            SELECT *,TIMESTAMPADD(DAY,days,published_at) AS ends_at
            FROM ai_edu_plan
            WHERE id=? AND child_id=? AND age_stage=? AND status='PUBLISHED'
              AND CURRENT_TIMESTAMP<TIMESTAMPADD(DAY,days,published_at)
            """, planId, childId, ageStage);
        if (plan == null) return null;
        List<?> lessons = decode(plan.get("lesson_ids").toString(), List.class);
        var completed = new HashSet<String>();
        var thisWeek = new HashSet<String>();
        for (var row : db.queryForList("""
            SELECT lesson_id,
                   MAX(updated_at)>=? AS this_week
            FROM ai_edu_run
            WHERE child_id=? AND age_stage=? AND status='COMPLETED' AND updated_at>=?
              AND purpose<>'REVIEW' AND (plan_id=? OR plan_id IS NULL AND ?=1)
            GROUP BY lesson_id
            """, weekStart(), childId, ageStage, plan.get("published_at"),planId,number(plan.get("workflow_version")))) {
            String lesson = row.get("lesson_id").toString();
            completed.add(lesson);
            if (flag(row.get("this_week"))) thisWeek.add(lesson);
        }
        plan.put("lesson_count", lessons.size());
        plan.put("completed_count", lessons.stream().filter(completed::contains).count());
        plan.put("weekly_completed_count", lessons.stream().filter(thisWeek::contains).count());
        plan.put("next_lesson_id", lessons.stream().filter(id -> !completed.contains(id)).findFirst().orElse(null));
        return plan;
    }

    public Object records(String childId,int page){return records(childId,page,null);}
    public Object records(String childId,int page,String ageStage){
        var c=child(childId,false);String stage=ChildAgeStages.resolve(c,ageStage), own=ChildAgeStages.where("r",stage);if(page<1||page>10000)throw new RenException("页码无效");
        var items=db.queryForList("SELECT a.*,r.lesson_id,r.lesson_snapshot,r.purpose,r.plan_id,r.grade AS learning_grade FROM ai_edu_answer a JOIN ai_edu_run r ON r.id=a.run_id WHERE a.child_id=?"+own+" ORDER BY a.created_at DESC,a.id DESC LIMIT 10 OFFSET ?",childId,(page-1)*10);
        for(var answer:items){var lesson=lessonSnapshot(answer);answer.remove("lesson_snapshot");answer.put("lesson_title",lesson.path("title").asText());answer.put("knowledge_point",lesson.path("knowledgePoint").asText());if(lesson.has("wordTarget"))answer.put("word_target",lesson.path("wordTarget"));}
        return Map.of("items",items,"total",db.queryForObject("SELECT COUNT(*) FROM ai_edu_answer a JOIN ai_edu_run r ON r.id=a.run_id WHERE a.child_id=?"+own+"",Integer.class,childId),
            "offlineViews",db.queryForList("SELECT * FROM ai_edu_offline_view WHERE child_id=?"+ChildAgeStages.where("",stage)+" ORDER BY received_at DESC,event_id DESC LIMIT 10",childId));
    }
    private void suitable(String child,String id,int grade){catalog.suitable(id,grade);var lesson=catalog.lesson(id);if(lesson.has("ownerChild")&&(!child.equals(lesson.path("ownerChild").asText())||!currentAgeStage(child).equals(lesson.path("ageStage").asText())))throw new RenException("这份字词练习不属于当前孩子与年龄段");}
    @Transactional public Object start(String childId,String lessonId,String mac){
        var p=planProfileForUpdate(childId);enabled(p);suitable(childId,lessonId,number(p.get("grade")));String run=id();
        db.update("UPDATE ai_edu_run SET status='PAUSED',updated_at=? WHERE child_id=? AND status='ACTIVE' AND device_mac <=> ?",now(),childId,mac);
        var plan=p.get("active_plan_id")==null?null:activePlan(childId,p.get("active_plan_id"),currentAgeStage(childId));
        boolean planned=plan!=null&&decode(plan.get("lesson_ids").toString(),List.class).contains(lessonId);
        JsonNode lesson=planned&&learningFlow!=null?learningFlow.plannedLesson(plan,lessonId):catalog.lesson(lessonId);
        String snapshot=encode(lesson);
        db.update("INSERT INTO ai_edu_run(id,child_id,lesson_id,grade,device_mac,age_stage,purpose,plan_id,lesson_snapshot,lesson_version) VALUES(?,?,?,?,?,?,?,?,?,?)",run,childId,lessonId,number(p.get("grade")),mac,currentAgeStage(childId),planned?"NEW":"PRACTICE",planned?plan.get("id"):null,snapshot,EducationLearningFlow.digest(snapshot));return run(childId,run);
    }
    @Transactional public Object startWeb(String childId,Map<String,Object> b){child(childId,true);return start(childId,text(b,"lessonId",64),null);}
    @Transactional public Map<String,Object> startOrResumeDeviceLesson(String childId,String mac,String lessonId) {
        var old=resumeDeviceLesson(childId,mac,lessonId);
        if(old!=null)return old;
        return (Map<String,Object>)start(childId,lessonId,mac);
    }

    @Transactional public Map<String,Object> resumeDeviceLesson(String childId,String mac,String lessonId) {
        var profile=planProfileForUpdate(childId);
        enabled(profile);
        int grade=number(profile.get("grade"));
        String stage=currentAgeStage(childId);
        String query="""
            SELECT id,lesson_id FROM ai_edu_run
            WHERE child_id=? AND device_mac=? AND age_stage=? AND grade=?
              AND status IN ('ACTIVE','PAUSED')
            """;
        var candidate=lessonId==null
            ? one(query+" ORDER BY updated_at DESC,id DESC LIMIT 1 FOR UPDATE",childId,mac,stage,grade)
            : one(query+" AND lesson_id=? ORDER BY updated_at DESC,id DESC LIMIT 1 FOR UPDATE",childId,mac,stage,grade,lessonId);
        if(candidate==null)return null;
        suitable(childId,candidate.get("lesson_id").toString(),grade);
        String runId=candidate.get("id").toString();
        db.update("UPDATE ai_edu_run SET status='PAUSED',updated_at=? WHERE child_id=? AND device_mac=? AND id<>? AND status='ACTIVE'",now(),childId,mac,runId);
        db.update("UPDATE ai_edu_run SET status='ACTIVE',updated_at=? WHERE child_id=? AND id=? AND status='PAUSED'",now(),childId,runId);
        return run(childId,runId);
    }
    /** Explicit review continuation never allocates a new lesson or resumes a NEW/PRACTICE run. */
    @Transactional public Map<String,Object> resumeDeviceReview(String childId,String mac) {
        var profile=planProfileForUpdate(childId);
        enabled(profile);
        int grade=number(profile.get("grade"));
        String stage=currentAgeStage(childId);
        Object plan=profile.get("active_plan_id");
        if(plan!=null&&activePlan(childId,plan,stage)==null)return null;
        var candidate=one("""
            SELECT id,lesson_id FROM ai_edu_run
            WHERE child_id=? AND device_mac=? AND age_stage=? AND grade=?
              AND purpose='REVIEW' AND status IN ('ACTIVE','PAUSED') AND plan_id <=> ?
            ORDER BY updated_at DESC,id DESC LIMIT 1 FOR UPDATE
            """,childId,mac,stage,grade,plan);
        if(candidate==null)return null;
        suitable(childId,candidate.get("lesson_id").toString(),grade);
        String runId=candidate.get("id").toString();
        db.update("UPDATE ai_edu_run SET status='PAUSED',updated_at=? WHERE child_id=? AND device_mac=? AND id<>? AND status='ACTIVE'",now(),childId,mac,runId);
        db.update("UPDATE ai_edu_run SET status='ACTIVE',updated_at=? WHERE child_id=? AND id=? AND status='PAUSED'",now(),childId,runId);
        return run(childId,runId);
    }
    Map<String,Object> ownedRun(String childId,String runId){return required(one("SELECT * FROM ai_edu_run WHERE id=? AND child_id=?",runId,childId));}
    public Map<String,Object> run(String childId,String runId){
        var row=ownedRun(childId,runId);JsonNode lesson=lessonSnapshot(row);int index=number(row.get("cursor_index"));
        Map<String,Object> result=new LinkedHashMap<>(row);result.put("title",lesson.path("title").asText());result.remove("lesson_snapshot");result.put("subject",lesson.path("subject").asText());result.put("knowledgePoint",lesson.path("knowledgePoint").asText());result.put("stepCount",lesson.path("steps").size());
        if(index<lesson.path("steps").size()){
            var step=EducationCatalog.contextualStep(lesson.path("steps"),index);var value=json.convertValue(step,Map.class);value.remove("accepted");value.remove("rubric");
            int support=learningFlow==null?0:learningFlow.supportLevel(childId,row.get("lesson_id").toString(),number(row.get("grade")),runId);
            if(support>0){String aided=step.path(support>1?"scaffold":"simple").asText();if(!aided.isBlank())value.put("text",aided);}
            result.put("supportLevel",support);result.put("step",value);
            result.put("answer",one("SELECT * FROM ai_edu_answer WHERE run_id=? AND step_index=?",runId,index));
        }
        return result;
    }
    public Object runWeb(String childId,String runId){child(childId,false);return run(childId,runId);}
    public static String normalizeAnswer(String raw){
        String value=raw.toLowerCase(Locale.ROOT).replaceAll("[\\s，。！？、,.!?：:]","").replaceFirst("^(?:我的答案是|我回答的是|答案是|等于|是)","");
        String digits="零一二三四五六七八九";StringBuilder out=new StringBuilder();for(char ch:value.toCharArray())out.append(digits.indexOf(ch)>=0?Character.forDigit(digits.indexOf(ch),10):ch);return out.toString();
    }
    public static Integer ruleScore(JsonNode step,String answer){
        if("spell".equals(step.path("wordGoal").asText())){String expected=step.path("accepted").path(0).asText().toLowerCase(Locale.ROOT).replace(" ","");String actual=answer.toLowerCase(Locale.ROOT).replace('’','\'').replaceFirst("^(?:我的答案是|答案是|我拼的是)","");actual=expected.matches(".*[-'].*")?actual.replaceAll("[\\s.,，。]",""):actual.replaceAll("[\\s—–/.,，。-]","");return actual.matches("[a-z'-]+")?(actual.equals(expected)?100:0):null;}
        if("phonics".equals(step.path("wordGoal").asText())){String actual=answer.toLowerCase(Locale.ROOT).strip().replaceAll("[，。,.]$","").replaceAll("[\\s/—–-]+"," ");String expected=step.path("accepted").path(0).asText().toLowerCase(Locale.ROOT).replaceAll("[\\s/—–-]+"," ");return actual.matches("[a-z ]+")?(actual.equals(expected)?100:0):null;}
        if(!"EXACT".equals(step.path("kind").asText()))return null;
        for(JsonNode expected:step.path("accepted"))if(normalizeAnswer(expected.asText()).equals(normalizeAnswer(answer)))return 100;
        String actual=normalizeAnswer(answer);
        String required=step.path("requiredText").asText("");
        if(!required.isBlank()&&!actual.contains(normalizeAnswer(required)))return 0;
        // Ambiguous oral phrasing is left to the rubric, never silently marked wrong.
        return actual.matches("[0-9]+|[a-z]+")?0:null;
    }
    public static boolean confirmAnswer(JsonNode step,String answer){
        if(!"EXACT".equals(step.path("kind").asText())||answer.matches("^(?:我的答案是|我回答的是|答案是).*"))return false;
        Integer reference=ruleScore(step,answer);
        String required=step.path("requiredText").asText("");
        return reference==null||(!required.isBlank()&&!normalizeAnswer(answer).contains(normalizeAnswer(required)));
    }
    public static boolean numericAnswerForm(String text){
        String value=normalizeAnswer(text);
        return value.matches("[0-9十百千万亿〇两正负点分之比又/%.％+−-]+")
            &&value.matches(".*[0-9十百千万亿〇两].*");
    }
    public static boolean numericAnswerExpected(JsonNode step){
        var accepted=step.path("accepted");
        if(!"EXACT".equals(step.path("kind").asText())||!accepted.isArray()||accepted.isEmpty())return false;
        for(var answer:accepted)if(!numericAnswerForm(answer.asText()))return false;
        return true;
    }
    public static boolean gradeNeedsReview(JsonNode step,String answer,EducationAi.Grade grade){
        Integer reference=ruleScore(step,answer);
        return (reference!=null&&Math.abs(reference-grade.score())>=30)
            ||(grade.score()>=80&&grade.feedback().matches("(?s).*(?:回答错误|答案错误|回答不正确|不符合题目|不符合要求|不包含.{0,8}(?:字|词)|需要重新作答).*"));
    }
    @Transactional public Object answer(String childId,String runId,Map<String,Object> b,String source){
        var p=planProfileForUpdate(childId);enabled(p);var r=required(one("SELECT * FROM ai_edu_run WHERE id=? AND child_id=? FOR UPDATE",runId,childId));ChildAgeStages.requireCurrent(r,currentAgeStage(childId));if(!"ACTIVE".equals(r.get("status")))throw new RenException("这节课当前未在进行");
        if(number(r.get("grade"))!=number(p.get("grade")))throw new RenException("年级已变更，请重新开始适合的课程");
        int index=number(r.get("cursor_index"));var step=lessonSnapshot(r).path("steps").get(index);
        if(number(b.get("stepIndex"))!=index)throw new RenException("题目已切换，请刷新后确认当前题目");
        if(step==null)throw new RenException("这节课已结束");String event=text(b,"eventId",64),content=text(b,"content",1000);
        var existing=one("SELECT * FROM ai_edu_answer WHERE run_id=? AND step_index=?",runId,index);if(existing!=null)return existing;
        String key=id();Integer score=ruleScore(step,content);
        db.update("INSERT INTO ai_edu_answer(id,child_id,run_id,step_index,event_id,content,source,rule_score) VALUES(?,?,?,?,?,?,?,?)",key,childId,runId,index,event,content,source,score);
        if(pets!=null)pets.rewardAnswer(childId,key,r.get("lesson_id").toString(),index);
        var course=lessonSnapshot(r);if(!"REVIEW".equals(r.get("purpose"))&&wordLearning!=null&&course.has("wordTarget"))wordLearning.saveReviewDevice(childId,json.convertValue(course.path("wordTarget"),Map.class));else if(!"REVIEW".equals(r.get("purpose")))review(childId,"LESSON",r.get("lesson_id").toString(),course.path("title").asText());
        return required(one("SELECT * FROM ai_edu_answer WHERE id=?",key));
    }
    @Transactional public Object answerWeb(String childId,String runId,Map<String,Object> b){child(childId,true);return answer(childId,runId,b,"TEXT");}
    @Transactional public Object advance(String childId,String runId){
        enabled(planProfileForUpdate(childId));var r=required(one("SELECT * FROM ai_edu_run WHERE id=? AND child_id=? FOR UPDATE",runId,childId));ChildAgeStages.requireCurrent(r,currentAgeStage(childId));if(!"ACTIVE".equals(r.get("status")))throw new RenException("课程当前未在进行");
        int current=number(r.get("cursor_index"));if(one("SELECT id FROM ai_edu_answer WHERE run_id=? AND step_index=?",runId,current)==null)throw new RenException("请先回答本题，或明确说不知道；识别有误可在记录中纠正");
        int next=current+1;boolean done=next>=lessonSnapshot(r).path("steps").size();
        db.update("UPDATE ai_edu_run SET cursor_index=?,status=?,updated_at=?,completed_at=IF(?,CURRENT_TIMESTAMP(3),NULL) WHERE id=? AND child_id=? AND cursor_index=?",next,done?"COMPLETED":"ACTIVE",now(),done,runId,childId,current);if(done&&learningFlow!=null)learningFlow.reconcile(runId);return run(childId,runId);
    }
    @Transactional public Object advanceWeb(String childId,String runId){child(childId,true);return advance(childId,runId);}
    @Transactional public void correct(String childId,String answerId,Map<String,Object> body){
        child(childId,true);var a=required(one("SELECT a.*,r.lesson_id FROM ai_edu_answer a JOIN ai_edu_run r ON r.id=a.run_id WHERE a.id=? AND a.child_id=?",answerId,childId));
        String content=text(body,"content",1000);var step=lessonForRun(childId,a.get("run_id").toString()).path("steps").get(number(a.get("step_index")));
        Integer manual=body.get("humanScore")==null?null:number(body.get("humanScore"));if(manual!=null&&(manual<0||manual>100))throw new RenException("评分范围0—100");
        saveAnswerHistory(childId,answerId,"GUARDIAN");
        db.update("UPDATE ai_edu_answer SET content=?,source='CORRECTED',human_score=?,rule_score=?,ai_score=NULL,ai_feedback=NULL,ai_status='PENDING',attempts=0,lease_id=NULL,revision=revision+1,updated_at=? WHERE id=? AND child_id=?",content,manual,ruleScore(step,content),now(),answerId,childId);
        db.update("INSERT INTO ai_edu_event(id,child_id,kind,item_id,source,actor_id,age_stage) VALUES(?,?,'ANSWER_CORRECTED',?,'PARENT',?,?)",id(),childId,answerId,SecurityUser.getUserId(),currentAgeStage(childId));
        if(learningFlow!=null)learningFlow.reconcile(a.get("run_id").toString());
    }
    @Transactional public Object review(String childId,String type,String key,String title){
        if(!Set.of("WORD","LESSON").contains(type)||key.isBlank()||key.length()>80||title.length()>100)throw new RenException("复习项目无效");
        db.update("INSERT INTO ai_edu_review(id,child_id,item_type,item_key,title,due_at,age_stage) VALUES(?,?,?,?,?,?,?) ON DUPLICATE KEY UPDATE status='DUE',due_at=LEAST(due_at,VALUES(due_at)),updated_at=VALUES(updated_at)",id(),childId,type,key,title,Timestamp.from(Instant.now().plus(Duration.ofDays(1))),new ChildAgeStages(db).current(childId));return Map.of("saved",true);
    }
    Map<String,Object> dueDeviceReview(String childId){
        return one("SELECT * FROM ai_edu_review WHERE child_id=? AND age_stage=? AND due_at<=? ORDER BY due_at,id LIMIT 1",
            childId,currentAgeStage(childId),now());
    }
    Map<String,Object> nextDeviceReview(String childId){
        return one("SELECT due_at FROM ai_edu_review WHERE child_id=? AND age_stage=? AND due_at>? ORDER BY due_at,id LIMIT 1",
            childId,currentAgeStage(childId),now());
    }
    public Object addWord(String childId,Map<String,Object> b){child(childId,true);enabled(profile(childId));if(wordLearning!=null)return wordLearning.saveReview(childId,b);String q=text(b,"query",64);catalog.dictionary(q);return review(childId,"WORD",q,q);}
    @Transactional public void reviewed(String childId,String reviewId,Map<String,Object> b){
        child(childId,true);var row=required(one("SELECT * FROM ai_edu_review WHERE id=? AND child_id=?",reviewId,childId));
        ChildAgeStages.requireCurrent(row,new ChildAgeStages(db).current(childId));
        boolean evidence=wordLearning==null||!"WORD".equals(row.get("item_type"))||wordLearning.reviewEvidence(childId,row,flag(b.get("mastered")));
        int maximum=Math.min(30,Math.max(1,number(profile(childId).get("retention_days"))-1));
        int days=flag(b.get("mastered"))?Math.min(maximum,Math.max(1,number(row.get("interval_days")))*2):1;
        db.update("UPDATE ai_edu_review SET interval_days=?,due_at=?,status='REVIEWED',schedule_revision=schedule_revision+1,last_run_id=NULL,updated_at=? WHERE id=? AND child_id=?",days,Timestamp.from(Instant.now().plus(Duration.ofDays(days))),now(),reviewId,childId);
        if(pets!=null&&evidence)pets.rewardReview(childId,reviewId);
    }
    JsonNode lessonSnapshot(Map<String,Object> row){
        Object snapshot=row.get("lesson_snapshot");
        if(snapshot==null)return catalog.lesson(row.get("lesson_id").toString());
        try{return json.readTree(snapshot.toString());}catch(Exception e){throw new RenException("课程历史版本无法读取");}
    }
    JsonNode lessonForRun(String child,String run){return lessonSnapshot(ownedRun(child,run));}
    private void saveAnswerHistory(String child,String answer,String actor){
        var row=required(one("SELECT * FROM ai_edu_answer WHERE id=? AND child_id=? FOR UPDATE",answer,child));
        db.update("INSERT IGNORE INTO ai_edu_answer_history(id,answer_id,child_id,revision,snapshot_json,changed_by) VALUES(?,?,?,?,?,?)",id(),answer,child,row.get("revision"),encode(view(row)),actor);
    }
    @Transactional public Object todayForMall(String childId) {
        child(childId, true);
        var p = one("SELECT enabled,cloud_consent FROM ai_edu_profile WHERE child_id=?", childId);
        if (p == null || !flag(p.get("enabled")) || !flag(p.get("cloud_consent"))) return Map.of("tasks", List.of());
        return learningFlow.today(childId);
    }

    @Transactional public Object todayWeb(String child){child(child,false);return learningFlow.today(child);}
    @Transactional public Object rebuildToday(String child){child(child,true);learningFlow.rebuild(child);return learningFlow.today(child);}
    @Transactional public Map<String,Object> startDaily(String child,String task,String mac,boolean reviewsOnly){
        var p=planProfileForUpdate(child);enabled(p);
        var selected=learningFlow.task(child,task,reviewsOnly);
        if(selected==null)return null;
        String runId=Objects.toString(selected.get("run_id"),"");
        if(!runId.isEmpty()){
            var old=ownedRun(child,runId);
            if("ACTIVE".equals(old.get("status"))||"PAUSED".equals(old.get("status"))){
                db.update("UPDATE ai_edu_run SET status='PAUSED',updated_at=? WHERE child_id=? AND device_mac <=> ? AND status='ACTIVE' AND id<>?",now(),child,mac,runId);
                db.update("UPDATE ai_edu_run SET status='ACTIVE',device_mac=?,updated_at=? WHERE child_id=? AND id=?",mac,now(),child,runId);
                return run(child,runId);
            }
            learningFlow.reconcile(runId);return null;
        }
        String lesson=selected.get("lesson_id").toString();
        var snapshot=learningFlow.parse(selected.get("lesson_snapshot"));
        if(number(p.get("grade"))<snapshot.path("minGrade").asInt()||number(p.get("grade"))>snapshot.path("maxGrade").asInt())throw new RenException("任务年级已变化");
        runId=id();
        db.update("UPDATE ai_edu_run SET status='PAUSED',updated_at=? WHERE child_id=? AND device_mac <=> ? AND status='ACTIVE'",now(),child,mac);
        db.update("INSERT INTO ai_edu_run(id,child_id,lesson_id,grade,device_mac,age_stage) VALUES(?,?,?,?,?,?)",runId,child,lesson,p.get("grade"),mac,currentAgeStage(child));
        learningFlow.attach(selected,runId);return run(child,runId);
    }
    boolean hasDailyFlow(){return learningFlow!=null;}
    @Transactional public Object startDailyWeb(String child,Map<String,Object> body){child(child,true);return startDaily(child,body.get("taskId")==null?null:text(body,"taskId",32),null,false);}
    public Object coursesWeb(String child){child(child,false);return courseLibrary.drafts(child,currentAgeStage(child));}
    @Transactional public Object saveCourseWeb(String child,Map<String,Object> body){child(child,true);enabled(profile(child));lockLearningChild(child);return courseLibrary.save(child,currentAgeStage(child),number(profile(child).get("grade")),body);}
    @Transactional public void publishCourseWeb(String child,String course,Map<String,Object> body){child(child,true);enabled(profile(child));lockLearningChild(child);courseLibrary.publish(child,currentAgeStage(child),course,body);}
    public Object answerDetail(String child,String answer){
        child(child,false);var row=required(one("SELECT a.*,r.lesson_id,r.lesson_snapshot,r.grade AS learning_grade,r.purpose FROM ai_edu_answer a JOIN ai_edu_run r ON r.id=a.run_id WHERE a.id=? AND a.child_id=?",answer,child));
        var lesson=lessonSnapshot(row);row.remove("lesson_snapshot");row.put("lesson_title",lesson.path("title").asText());
        var step=lesson.path("steps").get(number(row.get("step_index")));row.put("question",step==null?"":step.path("question").asText());
        var history=db.queryForList("SELECT revision,snapshot_json,changed_by,created_at FROM ai_edu_answer_history WHERE answer_id=? AND child_id=? ORDER BY revision DESC LIMIT 50",answer,child);
        for(var entry:history)entry.put("snapshot",decode(entry.remove("snapshot_json").toString(),Map.class));row.put("history",history);
        row.put("teaching",db.queryForList("SELECT kind,request_text,reply_text,created_at FROM ai_edu_teaching_event WHERE child_id=? AND run_id=? AND step_index=? ORDER BY created_at LIMIT 100",child,row.get("run_id"),row.get("step_index")));
        return row;
    }
    public Object learningReport(String child,String ageStage,int days,String subject){var c=child(child,false);String stage=ChildAgeStages.resolve(c,ageStage);return learningReports.report(child,stage==null?currentAgeStage(child):stage,days,subject);}
    public Object teachWeb(String child,String run,Map<String,Object> body){child(child,true);return teach(child,run,text(body,"question",1000),text(body,"eventId",64));}
    public Map<String,Object> teach(String child,String run,String question,String event){
        var p=profile(child);enabled(p);var row=ownedRun(child,run);ChildAgeStages.requireCurrent(row,currentAgeStage(child));
        if(!"ACTIVE".equals(row.get("status"))||number(row.get("grade"))!=number(p.get("grade")))throw new RenException("请先恢复当前年级课程");
        int index=number(row.get("cursor_index"));var step=EducationCatalog.contextualStep(lessonSnapshot(row).path("steps"),index);
        String kind=question.matches(".*(?:不会|不知道|简单|没听懂|不明白).*")?"SIMPLE":question.contains("提示")?"HINT":question.contains("例子")?"EXAMPLE":question.contains("步骤")?"STEPS":"EXPLAIN";
        var cached=one("SELECT reply_text,kind,step_index,request_text FROM ai_edu_teaching_event WHERE run_id=? AND child_id=? AND event_id=?",run,child,event);
        if(cached!=null){if(number(cached.get("step_index"))!=index||!question.equals(cached.get("request_text")))throw new RenException("教学请求编号已用于其他内容");return Map.of("text",cached.get("reply_text"),"kind",cached.get("kind"),"question",step.path("question").asText());}
        String field=kind.equals("HINT")?"hint":kind.equals("SIMPLE")?"simple":kind.equals("EXAMPLE")?"example":kind.equals("STEPS")?"scaffold":"";
        String reply=step.path(field).asText();
        if(reply.isBlank())try{reply=ai.explain(number(row.get("grade")),step,question);}catch(Exception unavailable){reply=EducationCatalog.learningText(step);}
        if(reply==null||reply.isBlank())reply=EducationCatalog.learningText(step);
        var latest=ownedRun(child,run);var current=profile(child);enabled(current);
        if(!Objects.equals(p.get("revision"),current.get("revision"))||!"ACTIVE".equals(latest.get("status"))||number(latest.get("cursor_index"))!=index)throw new RenException("题目或学习设置已变化，请重试");
        if(learningFlow!=null)reply=learningFlow.recordTeaching(child,run,index,event,kind,question,reply,p.get("revision"));
        return Map.of("text",reply,"kind",kind,"question",step.path("question").asText());
    }
    public Object books(String childId,String query){
        return books(childId,query,"current");
    }

    public Object books(String childId,String query,String ageStage){
        var c=child(childId,false);
        String selected=ChildAgeStages.resolve(c,ageStage);
        return shelf(c,childId,number(profile(childId).get("grade")),query,
            selected==null?ChildAgeStages.current(c):selected);
    }

    List<Map<String,Object>> booksForDevice(String childId){
        var c=required(one("SELECT family_id,birth_date FROM ai_monitor_child WHERE id=? AND state<>'DELETED'",childId));
        return shelf(c,childId,number(profile(childId).get("grade")),"",currentAgeStage(childId));
    }

    private List<Map<String,Object>> shelf(Map<String,Object> child, String childId, int grade, String query, String stage) {
        if(!ChildAgeStages.current(child).equals(stage))return historicalShelf(childId,query,stage);
        var list=new ArrayList<Map<String,Object>>();
        if (familyReading != null) list.addAll(familyReading.shelf(child.get("family_id").toString(),childId,grade,query));
        if (mallBooks != null) list.addAll(mallBooks.shelf(childId,query));
        list.addAll(catalog.books(grade,query));
        var positions = new HashMap<String,Map<String,Object>>();
        for (var bookmark : db.queryForList("""
            SELECT book_id,paragraph_index,updated_at,completed_at FROM ai_edu_bookmark WHERE child_id=? AND age_stage=?
            """, childId,stage)) positions.put(bookmark.get("book_id").toString(),bookmark);
        for (var entry : list) {
            var bookmark = positions.get(entry.get("id").toString());
            if (bookmark == null) continue;
            entry.put("reading_index",bookmark.get("paragraph_index"));
            entry.put("last_read_at",bookmark.get("updated_at"));
            entry.put("completed",bookmark.get("completed_at")!=null);
        }
        return list;
    }
    private List<Map<String,Object>> historicalShelf(String childId,String query,String stage){
        var books=new ArrayList<Map<String,Object>>();
        for(var saved:db.queryForList("""
            SELECT book_id,paragraph_index,updated_at,reading_grade,completed_at
            FROM ai_edu_bookmark WHERE child_id=? AND age_stage=? ORDER BY updated_at DESC,book_id
            """,childId,stage)){
            String id=saved.get("book_id").toString();
            JsonNode book;
            try{book=ownedBook(childId,id,false,historicalGrade(saved));}
            catch(RenException unavailable){continue;}
            String title=book.path("title").asText(),author=book.path("author").asText();
            if(!query.isBlank()&&!(title+" "+author).toLowerCase(Locale.ROOT).contains(query.strip().toLowerCase(Locale.ROOT)))continue;
            var row=new LinkedHashMap<String,Object>();
            row.put("id",id);row.put("title",title);row.put("author",author);row.put("source",book.path("source").asText());
            row.put("license",book.path("license").asText());row.put("paragraph_count",book.path("paragraphs").size());
            row.put("reading_index",saved.get("paragraph_index"));row.put("last_read_at",saved.get("updated_at"));
            row.put("completed",saved.get("completed_at")!=null);
            books.add(row);
        }
        return books;
    }
    private static Integer historicalGrade(Map<String,Object> bookmark){
        Object grade=bookmark.get("reading_grade");
        // A legacy bookmark proves access at the time. The historical view
        // still requires the material's current publication and assignment.
        return grade==null?null:number(grade);
    }

    String recentBook(String childId) {
        var state=one("SELECT last_book_id FROM ai_edu_reader_state WHERE child_id=? AND age_stage=?",childId,currentAgeStage(childId));
        String latest=state==null?"":Objects.toString(state.get("last_book_id"),"");
        var shelf=booksForDevice(childId);
        if(shelf.stream().anyMatch(book->latest.equals(book.get("id"))&&book.containsKey("last_read_at")))return latest;
        return shelf.stream().filter(book -> book.containsKey("last_read_at"))
            .max(Comparator.comparing((Map<String,Object> book) -> book.get("last_read_at").toString())
                .thenComparing(book -> book.get("id").toString()))
            .map(book -> book.get("id").toString()).orElse(null);
    }

    public Object readingChildren() {
        Long user = SecurityUser.getUserId();
        if (user == null) throw new RenException("请先登录");
        return db.queryForList("""
            SELECT c.id,c.nickname,c.family_id,p.grade
            FROM ai_monitor_child c JOIN ai_monitor_member m ON m.family_id=c.family_id
            JOIN ai_edu_profile p ON p.child_id=c.id
            WHERE m.user_id=? AND m.role IN ('OWNER','GUARDIAN') AND c.state<>'DELETED'
            ORDER BY c.family_id,c.nickname,c.id
            """, user);
    }

    public Object readingMaterials(String childId) {
        var child=child(childId, true);
        var materials=new ArrayList<>(familyReading.materials(child.get("family_id").toString(),childId));
        return materials;
    }

    @Transactional
    public Object createReadingMaterial(String childId, Map<String, Object> input) {
        if (!flag(input.get("rightsConfirmed"))) throw new RenException("请确认具备家庭使用权");
        String title = text(input, "title", 100);
        String author = text(input, "author", 100);
        var paragraphs = EducationBooks.paragraphs(text(input, "text", 200000));
        if (paragraphs.isEmpty()) throw new RenException("未找到可阅读的正文");
        return saveReadingDraft(childId,title,author,paragraphs,input);
    }

    @Transactional
    public Object importReadingMaterial(String childId, String title, String author, List<String> paragraphs) {
        return saveReadingDraft(childId,title,author,paragraphs,Map.of());
    }

    private Object saveReadingDraft(String childId, String title, String author, List<String> paragraphs,
                                    Map<String,Object> grades) {
        var child = child(childId,true);
        int grade = number(profile(childId).get("grade"));
        int min = number(grades.getOrDefault("minGrade",grade));
        int max = number(grades.getOrDefault("maxGrade",grade));
        validateGradeRange(min,max);
        String book = familyReading.saveDraft(child.get("family_id").toString(),childId,title,author,paragraphs,min,max);
        return Map.of("id",book,"title",title,"paragraphCount",paragraphs.size());
    }

    public Object previewReadingMaterial(String childId, String materialId, int index) {
        var child=child(childId, true);
        var local=familyReading.find(child.get("family_id").toString(),childId,materialId,false);
        return readingPage(materialId,familyReading.book(required(local)),index);
    }

    @Transactional
    public void publishReadingMaterial(String childId, String materialId, boolean published) {
        publishReadingMaterial(childId,materialId,published,Map.of());
    }

    @Transactional
    public void publishReadingMaterial(String childId, String materialId, boolean published, Map<String,Object> grades) {
        var child=child(childId, true);
        var local=familyReading.find(child.get("family_id").toString(),childId,materialId,true);
        if (local != null) {
            if (!published) {
                familyReading.unpublish(childId,materialId);
                return;
            }
            var p=profile(childId);
            enabled(p);
            int grade=number(p.get("grade"));
            int min=number(grades.getOrDefault("minGrade",Objects.requireNonNullElse(local.get("min_grade"),grade)));
            int max=number(grades.getOrDefault("maxGrade",Objects.requireNonNullElse(local.get("max_grade"),grade)));
            validateGradeRange(min,max);
            if (grade < min || grade > max) throw new RenException("孩子当前年级不在这份资料的适用范围内");
            familyReading.publish(childId,materialId,min,max);
            return;
        }
        throw new RenException("未找到家庭阅读资料");
    }

    private static void validateGradeRange(int min, int max) {
        if (min < 0 || max > 12 || min > max) throw new RenException("请选择有效的适用阶段范围（学前启蒙为0）");
    }

    void assertVoiceRun(String child,String run,String mac){required(one("SELECT id FROM ai_edu_run WHERE id=? AND child_id=? AND device_mac=?",run,child,mac));}
    void markDisplayed(String child,String run,int step){db.update("UPDATE ai_edu_run SET displayed_step=? WHERE id=? AND child_id=? AND cursor_index=?",step,run,child,step);}
    void pauseFromDevice(String child){db.update("UPDATE ai_edu_profile SET enabled=0,revision=revision+1,updated_at=? WHERE child_id=?",now(),child);}
    @Transactional public Map<String,Object> reviseVoice(String child,String run,String content){
        enabled(profile(child));var r=ownedRun(child,run);if(!"ACTIVE".equals(r.get("status")))throw new RenException("这节课当前未在进行");
        var a=required(one("SELECT * FROM ai_edu_answer WHERE run_id=? AND child_id=? AND step_index=?",run,child,r.get("cursor_index")));
        if(content.length()>1000)throw new RenException("回答过长");var step=lessonSnapshot(r).path("steps").get(number(r.get("cursor_index")));
        saveAnswerHistory(child,a.get("id").toString(),"STUDENT");
        db.update("UPDATE ai_edu_answer SET content=?,source='AUDIO_REVISED',rule_score=?,human_score=NULL,ai_score=NULL,ai_feedback=NULL,ai_status='PENDING',attempts=0,lease_id=NULL,revision=revision+1,updated_at=? WHERE id=? AND child_id=?",content,ruleScore(step,content),now(),a.get("id"),child);
        return required(one("SELECT * FROM ai_edu_answer WHERE id=? AND child_id=?",a.get("id"),child));
    }
    @Transactional
    public void deleteBook(String childId,String bookId){
        String familyId=child(childId,true).get("family_id").toString();
        required(familyReading.find(familyId,childId,bookId,true));
        familyReading.delete(familyId,bookId);
    }
    JsonNode ownedBook(String childId,String bookId){
        return ownedBook(childId,bookId,false);
    }
    private JsonNode ownedBook(String childId,String bookId,boolean lock){
        return ownedBook(childId,bookId,lock,number(profile(childId).get("grade")));
    }
    private JsonNode ownedBook(String childId,String bookId,boolean lock,Integer grade){
        if (bookId.startsWith("mb") && mallBooks != null) return mallBooks.read(childId,bookId);
        JsonNode local=catalog.book(bookId);
        if(local!=null){
            if(grade!=null&&(grade<local.path("minGrade").asInt()||grade>local.path("maxGrade").asInt()))
                throw new RenException("这份阅读资料当前不可读");
            return local;
        }
        var c=required(one("SELECT family_id FROM ai_monitor_child WHERE id=? AND state<>'DELETED'",childId));
        var row=required(familyReading.find(c.get("family_id").toString(),childId,bookId,lock));
        requireBookAssignment(row,grade);
        return familyReading.book(row);
    }
    private static void requireBookAssignment(Map<String,Object> book,Integer grade){
        if (book.get("published_at") == null || grade!=null&&(grade < number(book.get("min_grade"))
            || grade > number(book.get("max_grade")))) throw new RenException("这份阅读资料当前不可读");
    }
    @Transactional(readOnly=true)
    public Map<String,Object> read(String childId,String bookId,Integer requested){
        enabled(profile(childId));
        return readingSnapshot(childId,bookId,requested,currentAgeStage(childId));
    }

    private Map<String,Object> bookmark(String childId,String bookId,String stage,boolean lock){
        return one("SELECT paragraph_index,completed_at,revision,last_operation_id FROM ai_edu_bookmark "+
            "WHERE child_id=? AND book_id=? AND age_stage=?"+(lock?" FOR UPDATE":""),childId,bookId,stage);
    }
    static long expectedReaderRevision(Object value){
        if(!(value instanceof String || value instanceof Integer || value instanceof Long))return -1;
        try { return Long.parseLong(value.toString()); }
        catch(NumberFormatException e){return -1;}
    }

    private Map<String,Object> readingSnapshot(String childId,String bookId,Integer index,String stage){
        var book=ownedBook(childId,bookId);
        var saved=bookmark(childId,bookId,stage,false);
        var page=readingPage(bookId,book,index!=null?index:saved==null?0:number(saved.get("paragraph_index")));
        page.put("ageStage",stage);
        page.put("revision",saved==null?"0":saved.get("revision").toString());
        page.put("completed",saved!=null&&saved.get("completed_at")!=null);
        return page;
    }

    @Transactional
    public Map<String,Object> saveReadingPosition(String childId,String bookId,Map<String,Object> input){
        var child=required(one("SELECT * FROM ai_monitor_child WHERE id=? AND state<>'DELETED' FOR UPDATE",childId));
        var p=required(one("SELECT * FROM ai_edu_profile WHERE child_id=? FOR UPDATE",childId));
        enabled(p);
        String stage=ChildAgeStages.current(child);
        long expected=expectedReaderRevision(input.get("revision"));
        if(!stage.equals(input.get("ageStage")) || expected<0)
            throw new RenException("阅读档案已变化，请重新打开书籍");
        if(!(input.get("index") instanceof Integer index))throw new RenException("请选择阅读段落");
        int grade=number(p.get("grade"));
        var page=readingPage(bookId,ownedBook(childId,bookId,true,grade),index);
        // Compare the latest version of this book. An unrelated book can advance independently.
        var saved=bookmark(childId,bookId,stage,true);
        long revision=saved==null?0:((Number)saved.get("revision")).longValue();
        String operation=input.get("operationId") instanceof String id&&id.matches("[a-f0-9-]{32,36}")?id:null;
        if(operation!=null&&saved!=null&&operation.equals(saved.get("last_operation_id")))
            return Map.of("saved",true,"revision",Long.toString(revision));
        if(expected!=revision)
            return Map.of("saved",false,"revision",Long.toString(revision));
        boolean complete=Boolean.TRUE.equals(input.get("completed"));
        boolean restart=Boolean.TRUE.equals(input.get("restart"));
        if(complete&&index+1!=number(page.get("count")))throw new RenException("请读到最后一段后再标记读完");
        if(restart&&index!=0)throw new RenException("从头读必须从第一段开始");
        var state=one("SELECT revision FROM ai_edu_reader_state WHERE child_id=? AND age_stage=? FOR UPDATE",childId,stage);
        long next=Math.max(revision,state==null?0:((Number)state.get("revision")).longValue())+1;
        db.update("""
            INSERT INTO ai_edu_bookmark(child_id,book_id,paragraph_index,age_stage,reading_grade,completed_at,revision,last_operation_id)
            VALUES(?,?,?,?,?,IF(?,CURRENT_TIMESTAMP(3),NULL),?,?)
            ON DUPLICATE KEY UPDATE paragraph_index=VALUES(paragraph_index),reading_grade=VALUES(reading_grade),
                completed_at=CASE WHEN VALUES(completed_at) IS NOT NULL THEN VALUES(completed_at)
                    WHEN ? THEN NULL ELSE completed_at END,revision=VALUES(revision),
                last_operation_id=VALUES(last_operation_id),updated_at=CURRENT_TIMESTAMP(3)
            """,childId,bookId,index,stage,grade,complete,next,operation,restart);
        db.update("""
            INSERT INTO ai_edu_reader_state(child_id,age_stage,revision,last_book_id) VALUES(?,?,?,?)
            ON DUPLICATE KEY UPDATE revision=VALUES(revision),last_book_id=VALUES(last_book_id)
            """,childId,stage,next,bookId);
        return Map.of("saved",true,"revision",Long.toString(next));
    }
    @Transactional(readOnly=true)
    public Object readWeb(String childId,String bookId,Integer index){return readWeb(childId,bookId,index,null);}
    @Transactional(readOnly=true)
    public Object readWeb(String childId,String bookId,Integer index,String ageStage){
        var c=child(childId,true);String selected=ChildAgeStages.resolve(c,ageStage);
        if(selected==null||selected.equals(ChildAgeStages.current(c)))return read(childId,bookId,index);
        var saved=required(one("SELECT paragraph_index,reading_grade,completed_at FROM ai_edu_bookmark WHERE child_id=? AND book_id=? AND age_stage=?",childId,bookId,selected));
        var book=ownedBook(childId,bookId,false,historicalGrade(saved));
        int position=index!=null?index:number(saved.get("paragraph_index"));
        var page = new LinkedHashMap<>(readingPage(bookId, book, position));
        page.put("historical", true);
        page.put("ageStage",selected);
        page.put("completed",saved.get("completed_at")!=null);
        return page;
    }

    @Transactional
    public Object saveReadingWeb(String childId,String bookId,Map<String,Object> input){
        child(childId,true);
        return saveReadingPosition(childId,bookId,input);
    }

    boolean readingAllowed(String childId,String bookId,String stage){
        var child=one("SELECT * FROM ai_monitor_child WHERE id=? AND state<>'DELETED'",childId);
        var p=one("SELECT enabled,cloud_consent,grade FROM ai_edu_profile WHERE child_id=?",childId);
        if(child==null||p==null||!flag(p.get("enabled"))||!flag(p.get("cloud_consent"))||
                !ChildAgeStages.current(child).equals(stage))return false;
        int grade=number(p.get("grade"));
        if (bookId.startsWith("mb") && mallBooks != null) return mallBooks.allowed(childId,bookId);
        var builtin=catalog.book(bookId);
        if(builtin!=null)return grade>=builtin.path("minGrade").asInt()&&grade<=builtin.path("maxGrade").asInt();
        return one("""
            SELECT b.id FROM ai_edu_book b JOIN ai_edu_book_assignment a ON a.book_id=b.id
            WHERE b.id=? AND b.family_id=? AND a.child_id=? AND a.published_at IS NOT NULL
              AND ? BETWEEN a.min_grade AND a.max_grade
            LIMIT 1
            """,bookId,child.get("family_id"),childId,grade)!=null;
    }

    public Object readingAccessWeb(String childId,String bookId,String stage){
        var child=child(childId,true);
        if(ChildAgeStages.current(child).equals(stage))return Map.of("allowed",readingAllowed(childId,bookId,stage));
        try{readWeb(childId,bookId,null,stage);return Map.of("allowed",true);}
        catch(RenException unavailable){return Map.of("allowed",false);}
    }

    private Map<String, Object> readingPage(String id, JsonNode book, int index) {
        var paragraphs = book.path("paragraphs");
        if (index < 0 || index >= paragraphs.size()) throw new RenException("已到书籍边界");
        Map<String, Object> page = new LinkedHashMap<>(Map.of("id", id, "title", book.path("title").asText(), "author", book.path("author").asText(),
            "source", book.path("source").asText(), "license", book.path("license").asText(),
            "index", index, "count", paragraphs.size(), "text", paragraphs.get(index).asText()));
        if (book.has("ragOrigin")) {
            var origin = book.path("ragOrigin");
            page.put("datasetName", origin.path("datasetName").asText());
            page.put("documentName", origin.path("documentName").asText());
            page.put("sourceVersion", origin.path("version").asText());
        }
        return page;
    }

    public Object explainReadingWeb(String childId, String bookId, String ageStage, Map<String, Object> input) {
        var child = child(childId, true);
        String selected = ChildAgeStages.resolve(child, ageStage);
        if (selected != null && !selected.equals(ChildAgeStages.current(child))) {
            throw new RenException("请切换到当前年龄段后再使用AI讲解");
        }
        if (!(input.get("index") instanceof Integer index)) throw new RenException("请选择要讲解的段落");
        var result=explainReading(childId, bookId, index, text(input, "question", 300));
        child(childId,true);
        return result;
    }

    Map<String, Object> explainReading(String childId, String bookId, int index, String question) {
        var profile = profile(childId);
        enabled(profile);
        var book = ownedBook(childId, bookId);
        var page = readingPage(bookId, book, index);
        String stage=currentAgeStage(childId);
        int grade = number(profile.get("grade"));
        String paragraph = page.get("text").toString();
        try {
            String answer=ai.explainReading(grade,paragraph,question);
            if(!readingAllowed(childId,bookId,stage))throw new RenException("这本书已不在当前书架上");
            return Map.of("answer",answer,"citation",page);
        } catch (RenException e) {
            throw e;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new RenException("讲解已中断，请重试");
        } catch (Exception e) {
            LOG.warn("Reading explanation failed ({})",e.getClass().getSimpleName());
            throw new RenException("AI讲解暂不可用，可以继续阅读原文");
        }
    }
    @Transactional public void erase(String childId){child(childId,true);lockLearningChild(childId);db.update("DELETE FROM ai_edu_offline_pack WHERE child_id=?",childId);db.update("DELETE FROM ai_edu_offline_view WHERE child_id=?",childId);db.update("DELETE FROM ai_edu_profile WHERE child_id=?",childId);if(wordLessons!=null)db.update("DELETE FROM ai_edu_word_lesson WHERE child_id=?",childId);}
    @Scheduled(fixedDelay=3000) public void gradePending(){
        if(!gradingBusy.compareAndSet(false,true))return;
        gradingWorker.execute(()->{
            try { gradeNext(); }
            catch(Exception failure) { LOG.warn("Education grading worker failed ({})",failure.getClass().getSimpleName()); }
            finally { gradingBusy.set(false); }
        });
    }
    @PreDestroy public void stop(){gradingWorker.shutdownNow();}
    void gradeNext(){
        db.update("UPDATE ai_edu_answer SET ai_status=IF(attempts>=3,'ERROR','PENDING'),lease_id=NULL WHERE ai_status='RUNNING' AND updated_at < DATE_SUB(CURRENT_TIMESTAMP,INTERVAL 3 MINUTE)");
        var candidate=one("SELECT a.*,r.lesson_id,r.lesson_snapshot,r.grade,p.revision AS profile_revision FROM ai_edu_answer a JOIN ai_edu_run r ON r.id=a.run_id JOIN ai_edu_profile p ON p.child_id=a.child_id JOIN ai_monitor_child c ON c.id=a.child_id WHERE a.ai_status='PENDING' AND a.attempts<3 AND p.enabled=1 AND p.cloud_consent=1 AND c.state<>'DELETED' ORDER BY a.created_at LIMIT 1");
        if(candidate==null)return;String key=candidate.get("id").toString(),lease=id();
        if(db.update("UPDATE ai_edu_answer SET ai_status='RUNNING',lease_id=?,attempts=attempts+1,updated_at=? WHERE id=? AND ai_status='PENDING'",lease,now(),key)!=1)return;
        try{
            var steps=lessonSnapshot(candidate).path("steps");
            var step=EducationCatalog.contextualStep(steps,number(candidate.get("step_index")));
            var grade=ai.grade(number(candidate.get("grade")),step,candidate.get("content").toString());
            boolean conflict=gradeNeedsReview(step,candidate.get("content").toString(),grade);
            String review=conflict?"REVIEW_REQUIRED":"DONE";String feedback=conflict?"模型建议与参考答案不一致，需监护成员复核。"+grade.feedback():grade.feedback();
            int saved=db.update("UPDATE ai_edu_answer a JOIN ai_edu_profile p ON p.child_id=a.child_id SET a.ai_score=?,a.ai_feedback=?,a.ai_model=?,a.ai_status=?,a.updated_at=? WHERE a.id=? AND a.lease_id=? AND a.revision=? AND p.enabled=1 AND p.cloud_consent=1 AND p.revision=?",grade.score(),feedback,grade.model(),review,now(),key,lease,candidate.get("revision"),candidate.get("profile_revision"));
            if(saved==1&&learningFlow!=null)learningFlow.reconcile(candidate.get("run_id").toString());
            if(saved==0)db.update("UPDATE ai_edu_answer SET ai_status='PENDING',lease_id=NULL,attempts=GREATEST(0,attempts-1),updated_at=? WHERE id=? AND lease_id=? AND ai_status='RUNNING'",now(),key,lease);
        }catch(Exception failure){
            LOG.warn("Education grade will retry or require review ({})",failure.getClass().getSimpleName());
            db.update("UPDATE ai_edu_answer SET ai_status=IF(attempts>=3,'ERROR','PENDING'),lease_id=NULL,updated_at=? WHERE id=? AND lease_id=?",now(),key,lease);
        }
    }
    @Scheduled(fixedDelay=3600000) public void cleanup(){
        db.update("UPDATE ai_edu_profile p JOIN ai_edu_plan n ON n.id=p.active_plan_id SET p.active_plan_id=NULL,p.revision=p.revision+1 WHERE n.status='PUBLISHED' AND n.published_at < TIMESTAMPADD(DAY,-n.days,CURRENT_TIMESTAMP)");
        db.update("UPDATE ai_edu_plan SET status='EXPIRED' WHERE status='PUBLISHED' AND published_at < TIMESTAMPADD(DAY,-days,CURRENT_TIMESTAMP)");
        db.update("DELETE t FROM ai_edu_daily_task t JOIN ai_edu_profile p ON p.child_id=t.child_id WHERE t.study_day<DATE(TIMESTAMPADD(DAY,-p.retention_days,CURRENT_TIMESTAMP))");
        db.update("DELETE a FROM ai_edu_answer a JOIN ai_edu_profile p ON p.child_id=a.child_id WHERE a.created_at < TIMESTAMPADD(DAY,-p.retention_days,CURRENT_TIMESTAMP)");
        db.update("DELETE r FROM ai_edu_run r JOIN ai_edu_profile p ON p.child_id=r.child_id WHERE r.updated_at < TIMESTAMPADD(DAY,-p.retention_days,CURRENT_TIMESTAMP)");
        db.update("DELETE e FROM ai_edu_event e JOIN ai_edu_profile p ON p.child_id=e.child_id WHERE e.created_at < TIMESTAMPADD(DAY,-p.retention_days,CURRENT_TIMESTAMP)");
        db.update("DELETE r FROM ai_edu_review r JOIN ai_edu_profile p ON p.child_id=r.child_id WHERE r.updated_at < TIMESTAMPADD(DAY,-p.retention_days,CURRENT_TIMESTAMP)");
        if(wordLessons!=null)db.update("DELETE w FROM ai_edu_word_lesson w JOIN ai_edu_profile p ON p.child_id=w.child_id WHERE w.created_at < TIMESTAMPADD(DAY,-p.retention_days,CURRENT_TIMESTAMP) AND NOT EXISTS(SELECT 1 FROM ai_edu_run r WHERE r.lesson_id=w.id) AND NOT EXISTS(SELECT 1 FROM ai_edu_plan n WHERE n.child_id=w.child_id AND JSON_VALID(n.lesson_ids) AND JSON_CONTAINS(n.lesson_ids,JSON_QUOTE(w.id)))");
        db.update("DELETE b FROM ai_edu_bookmark b JOIN ai_edu_profile p ON p.child_id=b.child_id WHERE b.updated_at < TIMESTAMPADD(DAY,-p.retention_days,CURRENT_TIMESTAMP)");
    }
}
