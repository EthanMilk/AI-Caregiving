package xiaozhi.modules.pet;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.sql.Timestamp;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import jakarta.annotation.PreDestroy;
import lombok.RequiredArgsConstructor;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.ColumnMapRowMapper;
import org.springframework.jdbc.core.ConnectionCallback;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.education.*;
import xiaozhi.modules.monitor.MonitorPolicy;
import xiaozhi.modules.security.user.SecurityUser;

@Service
@RequiredArgsConstructor
public class PetService {
    @org.springframework.beans.factory.annotation.Autowired
    private org.springframework.beans.factory.ObjectProvider<xiaozhi.modules.device.service.CameraPreviewService> cameraPreviews;
    @org.springframework.beans.factory.annotation.Autowired(required=false)
    @org.springframework.beans.factory.annotation.Qualifier("childPrimaryDeviceService")
    private Object primaryDevices;
    @org.springframework.beans.factory.annotation.Autowired
    private PetReminders reminders;
    @org.springframework.beans.factory.annotation.Autowired
    private PetGrowth growth;
    @org.springframework.beans.factory.annotation.Autowired
    private xiaozhi.modules.monitor.AdultTestWindow adultTestWindow = xiaozhi.modules.monitor.AdultTestWindow.disabled();
    private final JdbcTemplate db;
    private final ObjectMapper json;
    private final EducationCatalog catalog;
    private final EducationAi ai;
    private final PlatformTransactionManager transactions;
    private volatile PetGamePresentations gamePresentations;
    private PetGamePresentations presentations(){
        var value=gamePresentations;
        if(value==null)synchronized(this){
            value=gamePresentations;if(value==null)gamePresentations=value=new PetGamePresentations(json);
        }
        return value;
    }
    com.fasterxml.jackson.databind.JsonNode staticGameStep(String lesson,com.fasterxml.jackson.databind.JsonNode course,int index){
        return presentations().selectStatic(lesson,course,index);
    }
    com.fasterxml.jackson.databind.JsonNode conversationGameStep(com.fasterxml.jackson.databind.JsonNode step){return presentations().conversation(step);}
    void requireGameReplay(String lesson,com.fasterxml.jackson.databind.JsonNode step){presentations().question(lesson,step);}
    private final AtomicBoolean busy=new AtomicBoolean();
    private record GameTurn(String event,String token) {}
    static String gameCardText(String reply){return reply.replaceFirst("[。.!！?？]+$","");}
    static Map<String,Object> gameHelpView(String challengeId,String reply,boolean reveal){
        return Map.of("challengeId",challengeId,"title",reveal?"题目讲解":"知识提示","text",gameCardText(reply),"reply",reply);
    }
    private final ConcurrentHashMap<String,GameTurn> gameTurns=new ConcurrentHashMap<>();
    String beginGame(String child,String event,String requestedToken){
        return gameTurns.compute(child,(key,previous)->previous!=null&&previous.event().equals(event)&&(requestedToken==null||previous.token().equals(requestedToken))?previous:new GameTurn(event,requestedToken==null?id():requestedToken)).token();
    }
    boolean gameCurrent(String child,String token){var turn=gameTurns.get(child);return turn!=null&&Objects.equals(turn.token(),token);}
    void cancelGame(String child){gameTurns.remove(child);new PetKnowledgeJobs(db).cancelChild(child);}
    boolean cancelGame(String child,String event,String token){var turn=gameTurns.get(child);new PetKnowledgeJobs(db).cancel(child,event,token);return turn!=null&&turn.event().equals(event)&&(token==null||turn.token().equals(token))&&gameTurns.remove(child,turn);}
    private Map<String,Object> feedView(String child,Map<String,Object> row){var result=new LinkedHashMap<>(row);var turn=gameTurns.get(child);if(turn!=null&&turn.event().equals(row.get("id")))result.put("gameToken",turn.token());return result;}
    private final ExecutorService worker=Executors.newSingleThreadExecutor(r->{Thread t=new Thread(r,"pet-learning-review");t.setDaemon(true);return t;});
    private static final ZoneId ZONE=ZoneId.of("Asia/Shanghai");
    private static final List<String> FOOD_ORDER=List.of("apple","strawberry","banana","watermelon","grape","pear","bread","cookie","pudding","cake");
    private static final Map<String,String> INTERESTS=Map.of("SPACE","太空","DINOSAURS","恐龙","ANIMALS","动物","ART","绘画","NATURE","自然","MUSIC","音乐","SPORTS","运动","STORIES","故事");
    static String id(){return UUID.randomUUID().toString().replace("-","");}
    static Timestamp now(){return Timestamp.from(Instant.now());}
    static int number(Object v){return v==null?0:Integer.parseInt(v.toString());}
    JdbcTemplate db(){return db;}
    @Transactional public Object reviewChallenge(String child,String game,Map<String,Object>b){
        var c=child(child,true);require(one("SELECT id FROM ai_monitor_child WHERE id=? FOR UPDATE",child));
        var row=require(one("SELECT * FROM ai_pet_challenge WHERE id=? AND child_id=? FOR UPDATE",game,child));
        String note=text(b,"feedback",600);int score=number(b.get("score"));
        if(!yes(b.get("confirmed"))||score<0||score>100||!"REVIEW_REQUIRED".equals(row.get("ai_status"))||!Objects.equals(row.get("content"),b.get("expectedContent")))throw new RenException("请核对当前回答与分数；记录已变化时需重新打开");
        db.update("UPDATE ai_pet_challenge SET human_score=?,human_feedback=?,ai_status='HUMAN_REVIEWED',updated_at=? WHERE id=?",score,guard(child,note),now(),game);
        int earned=score>=80&&!yes(row.get("solution_shown"))?grant(child,"GAME_UNDERSTANDING",knowledgeSource(row),1,knowledgeTitle(row)):0;
        db.update("INSERT INTO ai_monitor_audit(id,family_id,actor_id,action,object_id) VALUES(?,?,?,?,?)",id(),c.get("family_id"),SecurityUser.getUserId(),"PET_KNOWLEDGE_REVIEW",game);
        return Map.of("reviewed",true,"earned",earned);
    }
    public Object children(){Long user=SecurityUser.getUserId();if(user==null)throw new RenException("请先登录");return db.queryForList("SELECT c.id,c.nickname,c.family_id,c.agent_id AS agentId,m.role FROM ai_monitor_child c JOIN ai_monitor_member m ON m.family_id=c.family_id WHERE m.user_id=? AND c.state<>'DELETED' ORDER BY c.family_id,c.nickname,c.id",user);}
    static boolean yes(Object v){return Boolean.TRUE.equals(v)||"1".equals(String.valueOf(v));}
    static String text(Map<String,?> b,String key,int max){if(!(b.get(key) instanceof String s)||s.isBlank()||s.length()>max)throw new RenException("请检查"+key);return s.strip();}
    Map<String,Object> one(String sql,Object... args){var rows=db.queryForList(sql,args);return rows.isEmpty()?null:rows.getFirst();}
    static Map<String,Object> require(Map<String,Object> v){if(v==null)throw new RenException("记录不存在或无权访问");return v;}
    String encode(Object v){try{return json.writeValueAsString(v);}catch(Exception e){throw new RenException("设置格式错误");}}
    List<String> list(Object v){try{return v==null?List.of():json.readValue(v.toString(),json.getTypeFactory().constructCollectionType(List.class,String.class));}catch(Exception e){return List.of();}}
    Map<String,Object> child(String child,boolean write){
        Long user=SecurityUser.getUserId();if(user==null)throw new RenException("请先登录");
        var row=require(one("SELECT c.*,m.role member_role FROM ai_monitor_child c JOIN ai_monitor_member m ON m.family_id=c.family_id WHERE c.id=? AND m.user_id=? AND c.state<>'DELETED'",child,user));
        if(write&&!Set.of("OWNER","GUARDIAN").contains(row.get("member_role")))throw new RenException("仅监护成员可修改宠物设置");return row;
    }
    Map<String,Object> device(Map<String,Object> b){
        String mac=text(b,"mac",64).toLowerCase(Locale.ROOT);if(!mac.matches("[0-9a-f]{2}(?::[0-9a-f]{2}){5}"))throw new RenException("设备标识无效");
        if(primaryDevices!=null){
            try{primaryDevices.getClass().getMethod("requireActive",String.class).invoke(primaryDevices,mac);}
            catch(java.lang.reflect.InvocationTargetException e){if(e.getCause() instanceof RuntimeException r)throw r;throw new RenException("设备绑定暂时无法核对");}
            catch(ReflectiveOperationException e){throw new RenException("设备绑定暂时无法核对");}
        }
        return one("SELECT c.* FROM ai_monitor_child c JOIN ai_device d ON d.agent_id=BINARY c.agent_id WHERE d.mac_address=? LIMIT 1",mac);
    }
    Map<String,Object> profile(String child){
        return profile(child, true);
    }
    private Map<String,Object> profile(String child, boolean lock){
        var p=one(lock ? "SELECT * FROM ai_pet_profile WHERE child_id=? FOR UPDATE"
                       : "SELECT * FROM ai_pet_profile WHERE child_id=?",child);if(p!=null)return p;
        return defaultProfile();
    }
    private static Map<String,Object> defaultProfile() {
        var d=new LinkedHashMap<String,Object>();d.put("pet_name","元仔");d.put("traits_json","[\"GENTLE\"]");d.put("interests_json","[]");d.put("blocked_topics_json","[\"SCARY\",\"ROMANCE\",\"GAMBLING\",\"WEAPONS\"]");
        d.put("verbosity","NATURAL");d.put("enabled",true);d.put("camera_allowed",false);d.put("memory_enabled",false);d.put("child_rename_allowed",true);d.put("quiet_start","22:00");d.put("quiet_end","07:00");d.put("favorite_food","apple");d.put("revision",0);return d;
    }
    Map<String,Object> wire(Map<String,Object> p){
        var out=new LinkedHashMap<String,Object>();out.put("petName",p.get("pet_name"));out.put("traits",list(p.get("traits_json")));out.put("interests",list(p.get("interests_json")));out.put("blockedTopics",list(p.get("blocked_topics_json")));
        for(String k:List.of("verbosity","enabled","camera_allowed","memory_enabled","child_rename_allowed","quiet_start","quiet_end","favorite_food","revision"))out.put(k,p.get(k));return out;
    }
    /** Display identity for a child whose primary-device binding the caller has already authorized. */
    public String configuredCompanionName(String childId) {
        var settings = profile(childId, false);
        return yes(settings.get("enabled")) ? Objects.toString(settings.get("pet_name"), "元仔") : "学习伙伴";
    }
    public Object workspace(String child){
        var c=child(child,false);var p=profile(child);var out=new LinkedHashMap<String,Object>();out.put("profile",wire(p));out.put("role",c.get("member_role"));out.put("traitOptions",PetPolicy.TRAITS);out.put("interestOptions",INTERESTS);out.put("topicOptions",PetPolicy.TOPICS);out.put("foods",foods(child));
        out.put("rewardRules",Map.of("participation",1,"understanding",1,"review",1,"dailyLimit",10,"threshold",80));
        out.put("lessons",catalog.lessons(number(Optional.ofNullable(one("SELECT grade FROM ai_edu_profile WHERE child_id=?",child)).orElse(Map.of("grade",1)).get("grade"))));
        out.put("reminders",reminders.settings(child));
        out.put("reminderDeliveries",db.queryForList("SELECT kind,reminder_day,state,updated_at FROM ai_pet_reminder_delivery WHERE child_id=? ORDER BY reminder_day DESC,updated_at DESC LIMIT 9",child));
        out.put("rewards",db.queryForList("SELECT source_kind,food_id,quantity,created_at FROM ai_pet_reward WHERE child_id=? ORDER BY created_at DESC LIMIT 30",child));
        out.put("feeds",db.queryForList("SELECT id,food_id,status,created_at,updated_at FROM ai_pet_feed WHERE child_id=? ORDER BY created_at DESC LIMIT 30",child));
        out.put("challenges",db.queryForList("SELECT id,lesson_id,status,content,asr_content,score,feedback,human_score,human_feedback,ai_status,ai_model,created_at FROM ai_pet_challenge WHERE child_id=? ORDER BY created_at DESC LIMIT 30",child));
        out.put("usage",one("SELECT used_seconds FROM ai_pet_usage WHERE child_id=? AND usage_day=?",child,LocalDate.now(ZONE)));
        out.put("devices",activeDevices(c));return out;
    }
    List<Map<String,Object>> activeDevices(Map<String,Object> child){
        return primaryDevices==null?db.queryForList("SELECT mac_address FROM ai_device WHERE agent_id=BINARY ? ORDER BY mac_address",child.get("agent_id")):
            db.queryForList("SELECT d.mac_address FROM ai_device d JOIN ai_child_primary_device p ON BINARY p.agent_id=BINARY d.agent_id AND p.device_mac=d.mac_address WHERE d.agent_id=BINARY ? ORDER BY d.mac_address",child.get("agent_id"));
    }
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public Object save(String child,Map<String,Object> b){
        var c=child(child,true);require(one("SELECT id FROM ai_monitor_child WHERE id=? FOR UPDATE",child));var old=profile(child);
        if(number(b.get("revision"))!=number(old.get("revision")))throw new RenException("设置已更新，请刷新后再保存");
        String name=PetPolicy.name(b.get("petName")),verbosity=text(b,"verbosity",16),food=text(b,"favoriteFood",24),start=text(b,"quietStart",5),end=text(b,"quietEnd",5);
        var traits=PetPolicy.choices(b.get("traits"),PetPolicy.TRAITS.keySet(),3);if(traits.isEmpty())throw new RenException("请选择至少一种性格");
        var interests=PetPolicy.choices(b.get("interests"),INTERESTS.keySet(),4);var blocked=PetPolicy.choices(b.get("blockedTopics"),PetPolicy.TOPICS.keySet(),4);
        if(!Set.of("NATURAL","BRIEF","DETAILED").contains(verbosity)||!PetPolicy.FOOD.containsKey(food))throw new RenException("请检查表达方式和食物");
        try{if(!start.matches("\\d{2}:\\d{2}")||!end.matches("\\d{2}:\\d{2}"))throw new IllegalArgumentException();LocalTime.parse(start);LocalTime.parse(end);}catch(Exception e){throw new RenException("安静时段格式为HH:mm，相同表示关闭");}
        if(yes(b.get("enabled"))&&!yes(b.get("consentConfirmed")))throw new RenException("请确认已向孩子说明个性化、学习奖励及模型处理范围");
        db.update("INSERT INTO ai_pet_profile(child_id,pet_name,traits_json,interests_json,blocked_topics_json,verbosity,enabled,camera_allowed,memory_enabled,child_rename_allowed,quiet_start,quiet_end,favorite_food) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON DUPLICATE KEY UPDATE pet_name=VALUES(pet_name),traits_json=VALUES(traits_json),interests_json=VALUES(interests_json),blocked_topics_json=VALUES(blocked_topics_json),verbosity=VALUES(verbosity),enabled=VALUES(enabled),camera_allowed=VALUES(camera_allowed),memory_enabled=VALUES(memory_enabled),child_rename_allowed=VALUES(child_rename_allowed),quiet_start=VALUES(quiet_start),quiet_end=VALUES(quiet_end),favorite_food=VALUES(favorite_food),revision=revision+1,updated_at=?",child,name,encode(traits),encode(interests),encode(blocked),verbosity,yes(b.get("enabled")),yes(b.get("cameraAllowed")),yes(b.get("memoryEnabled")),yes(b.get("childRenameAllowed")),start,end,food,now());
        db.update("INSERT INTO ai_monitor_audit(id,family_id,actor_id,action,object_id) VALUES(?,?,?,?,?)",id(),c.get("family_id"),SecurityUser.getUserId(),"PET_SETTINGS",child);
        if(b.containsKey("reminders"))reminders.save(child,b.get("reminders"));
        return wire(profile(child));
    }
    String context(Map<String,Object> p){
        String traits=String.join("、",list(p.get("traits_json")).stream().map(PetPolicy.TRAITS::get).filter(Objects::nonNull).toList());
        String interests=yes(p.get("memory_enabled"))?String.join("、",list(p.get("interests_json")).stream().map(INTERESTS::get).filter(Objects::nonNull).toList()):"未开启跨会话兴趣偏好";
        return "你的宠物名字是“"+p.get("pet_name")+"”，本体是孩子绑定的ESP32设备，形象为Otto。表达风格："+traits+"。可选兴趣主题："+interests+"，只有话题相关时才结合，不强行转题。表达详略偏好："+switch(Objects.toString(p.get("verbosity"),"NATURAL")){case "BRIEF"->"优先用两三个短句说明重点，复杂内容可分步展开";case "DETAILED"->"按年龄给出原因和具体例子，不堆砌术语";default->"根据话题自然展开";}+"。保留自然情感，不重复自我介绍。不声称自己是孩子的亲属、恋人或有生命的动物。知识始终可直接获取，虚拟食物是学习活动奖励，不能购买、充值或作为知识价格。不能以饥饿、生病、死亡、降低好感强迫学习。不要引导将真实食物或液体放入设备。食物数量和学习记录只能依据系统确认，不自行编造。孩子想练习时先给提示，邀请尝试再讲解；可以说开始知识游戏进入小挑战，不把普通聊天强制变成考试。";
    }
    List<Map<String,Object>> foods(String child){return FOOD_ORDER.stream().map(food->{Map<String,Object> m=new LinkedHashMap<>();m.put("id",food);m.put("name",PetPolicy.FOOD.get(food));m.put("image","/pet/foods/"+food+".png");var r=one("SELECT quantity FROM ai_pet_food WHERE child_id=? AND food_id=?",child,food);m.put("quantity",r==null?0:number(r.get("quantity")));return m;}).toList();}
    public String guard(String child,String text){return PetPolicy.outputPermitted(text,list(profile(child).get("blocked_topics_json")))?text:"这部分内容暂不适合当前设置，我们可以换一个安全的例子继续。";}
    String rewardTitle(String source){String lesson=source.contains(":")?source.substring(0,source.indexOf(':')):source;try{return catalog.lesson(lesson).path("title").asText("学习活动");}catch(Exception e){return "conversation".equals(lesson)?"本次对话的知识互动":"学习活动";}}
    Map<String,Object> denied(Map<String,Object> out,String reply){out.put("allowed",false);out.put("handled",true);out.put("reply",reply);return out;}
    static boolean learningAllowed(Map<String,Object> education) {
        return education!=null&&yes(education.get("enabled"))&&yes(education.get("cloud_consent"));
    }
    static int age(Map<String,Object> child) {
        try{return Period.between(LocalDate.parse(child.get("birth_date").toString()),LocalDate.now(ZONE)).getYears();}
        catch(RuntimeException error){return -1;}
    }
    static boolean companionAllowed(Map<String,Object> child,Map<String,Object> profile) {
        return age(child)>=3&&age(child)<=17&&number(profile.get("revision"))>0&&yes(profile.get("enabled"));
    }
    private static final Set<String> VOICE_STATES = Set.of("ACTIVE", "EDUCATION_ONLY", "PAUSED");
    private record VoiceGrants(boolean education, boolean monitoring, boolean companion) {
        boolean available() { return education || monitoring || companion; }
    }
    private static VoiceGrants voiceGrants(Map<String,Object> child, Map<String,Object> profile,
                                           Map<String,Object> education, int age) {
        return new VoiceGrants(age>=3 && age<=20 && learningAllowed(education),
                age>=3 && age<=17 && "ACTIVE".equals(child.get("state")) && yes(child.get("cloud_consent")),
                companionAllowed(child, profile));
    }
    private static String policyVersionSuffix(Map<String,Object> child, Map<String,Object> education) {
        return ":"+child.get("policy_version")+":"+(education==null?0:education.get("revision"))+":"+child.get("id");
    }
    private static boolean inQuietHours(Map<String,Object> profile, LocalTime time) {
        return PetPolicy.quiet(profile.get("quiet_start").toString(),profile.get("quiet_end").toString(),time);
    }

    private static final String REVIEW_POLICY = """
            SELECT c.id,c.nickname,c.birth_date,c.state,c.cloud_consent,c.policy_version,
                   binding.device_mac AS primary_mac,
                   pet.revision AS pet_revision,pet.enabled AS pet_enabled,
                   pet.quiet_start,pet.quiet_end,pet.blocked_topics_json,pet.pet_name,
                   edu.revision AS education_revision,edu.enabled AS education_enabled,
                   edu.cloud_consent AS education_cloud_consent,
                   EXISTS(SELECT 1 FROM ai_monitor_session s
                          WHERE s.child_id=c.id AND s.device_mac=? AND s.notice_version=-1) AS identity_pending
            FROM ai_device d
            LEFT JOIN ai_monitor_child c ON c.agent_id=d.agent_id COLLATE utf8mb4_unicode_ci
                 AND BINARY c.agent_id=BINARY d.agent_id AND c.state<>'DELETED'
            LEFT JOIN ai_child_primary_device binding ON binding.child_id=CONVERT(c.id USING ascii) COLLATE ascii_bin
                 AND BINARY binding.child_id=BINARY c.id
            LEFT JOIN ai_pet_profile pet ON pet.child_id=c.id
            LEFT JOIN ai_edu_profile edu ON edu.child_id=c.id
            WHERE d.mac_identity=? AND d.mac_address=?
            """;

    /** Each pre- and post-audit read obtains its own current policy snapshot. */
    public Map<String,Object> reviewPolicy(Map<String,Object> request) {
        if (primaryDevices == null) {
            // Older deployments have no primary-device table. Their separate reads
            // still need the same transaction snapshot.
            var transaction=new TransactionTemplate(transactions);
            transaction.setReadOnly(true);
            transaction.setIsolationLevel(org.springframework.transaction.TransactionDefinition.ISOLATION_REPEATABLE_READ);
            return transaction.execute(status -> legacyReviewPolicy(request));
        }
        String mac=text(request,"mac",64).toLowerCase(Locale.ROOT);
        if (!mac.matches("[0-9a-f]{2}(?::[0-9a-f]{2}){5}")) throw new RenException("设备标识无效");
        var row=readReviewPolicy(mac);
        if (row==null || row.get("id")!=null && !mac.equals(row.get("primary_mac")))
            throw new RenException("设备不是该孩子当前主设备，无法访问儿童资料；请在智控台办理绑定或换机");
        if (!VOICE_STATES.contains(Objects.toString(row.get("state"),"")) || yes(row.get("identity_pending")))
            return Map.of("allowed",false);
        var settings=row.get("pet_revision")==null ? defaultProfile() : Map.of(
                "revision",row.get("pet_revision"),"enabled",row.get("pet_enabled"),
                "quiet_start",row.get("quiet_start"),"quiet_end",row.get("quiet_end"),
                "blocked_topics_json",row.get("blocked_topics_json"),"pet_name",row.get("pet_name"));
        var education=row.get("education_revision")==null ? null : Map.of(
                "revision",row.get("education_revision"),"enabled",row.get("education_enabled"),
                "cloud_consent",row.get("education_cloud_consent"));
        return grantReview(row,mac,settings,education);
    }

    private Map<String,Object> readReviewPolicy(String mac) {
        long started=System.nanoTime();
        return db.execute((ConnectionCallback<Map<String,Object>>) connection -> {
            long acquired=System.nanoTime();
            try (var query=connection.prepareStatement(REVIEW_POLICY)) {
                query.setString(1,mac);
                query.setString(2,mac.replace(":",""));
                query.setString(3,mac);
                try (var rows=query.executeQuery()) {
                    return rows.next() ? new ColumnMapRowMapper().mapRow(rows,0) : null;
                }
            } finally {
                long leaseMs=TimeUnit.NANOSECONDS.toMillis(acquired-started);
                long sqlMs=TimeUnit.NANOSECONDS.toMillis(System.nanoTime()-acquired);
                if (leaseMs+sqlMs>=100)
                    LoggerFactory.getLogger(PetService.class).info(
                            "CHILD_REVIEW_POLICY_READ connectionMs={} sqlMs={}",leaseMs,sqlMs);
            }
        });
    }

    private Map<String,Object> legacyReviewPolicy(Map<String,Object> request) {
        var c=device(request);
        if(c==null || !VOICE_STATES.contains(c.get("state"))) return Map.of("allowed",false);
        String child=c.get("id").toString(), mac=text(request,"mac",64);
        if(xiaozhi.modules.monitor.MonitorService.identityPending(db,child,mac)) return Map.of("allowed",false);
        var settings=profile(child,false);
        var education=one("SELECT revision,enabled,cloud_consent FROM ai_edu_profile WHERE child_id=?",child);
        return grantReview(c,mac,settings,education);
    }

    private Map<String,Object> grantReview(Map<String,Object> c,String mac,Map<String,Object> settings,
                                          Map<String,Object> education) {
        int childAge=age(c);
        var grants = voiceGrants(c,settings,education,childAge);
        if(!grants.available()) return Map.of("allowed",false);
        if(inQuietHours(settings,LocalTime.now(ZONE)) && adultTestWindow.expiresAt(c,mac).isEmpty())
            return Map.of("allowed",false);
        var policy = new LinkedHashMap<String,Object>(Map.of("bound",true,"allowed",true,"childId",c.get("id"),"age",childAge,
                "version",settings.get("revision")+policyVersionSuffix(c,education),
                "blockedTopics",list(settings.get("blocked_topics_json")),
                "petName",Objects.toString(settings.get("pet_name"),"")));
        policy.put("standalone", !grants.monitoring() && grants.companion());
        if (c.get("policy_version") != null) policy.put("monitorVersion", c.get("policy_version"));
        return policy;
    }
    /** Prepare only the trusted system prefix. A real utterance still runs gate and review. */
    @Transactional(readOnly=true, isolation=org.springframework.transaction.annotation.Isolation.REPEATABLE_READ)
    public Map<String,Object> voicePrefix(Map<String,Object> request) {
        var child = device(request);
        if (child == null || !VOICE_STATES.contains(child.get("state"))) return Map.of("allowed", false);
        String id = child.get("id").toString();
        String mac = text(request, "mac", 64).toLowerCase(Locale.ROOT);
        if (xiaozhi.modules.monitor.MonitorService.identityPending(db, id, mac)) return Map.of("allowed", false);
        var settings = profile(id, false);
        int childAge = age(child);
        // This prefix is for ordinary companion answers. An education-only grant is insufficient.
        var grants = voiceGrants(child, settings, null, childAge);
        if (!grants.companion() && !grants.monitoring()) return Map.of("allowed", false);
        if (inQuietHours(settings, LocalTime.now(ZONE)) && adultTestWindow.expiresAt(child, mac).isEmpty())
            return Map.of("allowed", false);
        String prefix = MonitorPolicy.prompt(childAge, null, null);
        if (!grants.monitoring())
            return Map.of("allowed", true, "prefix", prefix + context(settings));
        String name = request.get("assistantName") instanceof String value ? value : null;
        return Map.of("allowed", true, "prefix", prefix + MonitorPolicy.facts(name),
            "petRules", yes(settings.get("enabled")) ? context(settings) : "");
    }

    static boolean forgetCommand(String content) {
        return content.matches("^(?:请)?(?:帮我)?(?:忘记我的兴趣|清除我的兴趣|不要记住我的喜好|清除我的长期记忆|清除我的成长记忆)(?:吧)?[。！!？?]*$");
    }
    private String growthContext(String child,Map<String,Object> c,Map<String,Object> p,String query){
        return growth!=null&&yes(p.get("memory_enabled"))&&!query.isBlank()?growth.prompt(child,xiaozhi.modules.monitor.ChildAgeStages.current(c),query):"";
    }
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public Object standby(Map<String,Object>b){
        var disabled=Map.of("pollAfterSeconds",60,"offlineGrade",0,"offlineUntil",0);
        var c=device(b);if(c==null)return disabled;
        String child=c.get("id").toString(),mac=text(b,"mac",64);
        c.putAll(require(one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE",child)));
        // Receipts describe an earlier playback. Quiet hours or a newly disabled
        // profile must not erase that outcome, nor grant permission to play again.
        if(b.get("ackId") instanceof String id&&id.matches("[a-f0-9]{32}"))reminders.acknowledge(child,mac,id,Objects.toString(b.get("ackState"),""));
        var status=gate(Map.of("mac",mac,"active",false),true);
        var p=profile(child);
        if(!Boolean.TRUE.equals(status.get("allowed")))return disabled;
        var education=one("SELECT grade,enabled,cloud_consent FROM ai_edu_profile WHERE child_id=?",child);
        ZonedDateTime current=ZonedDateTime.now(ZONE);
        ZonedDateTime until=current.plusMinutes(30);
        if(!Objects.equals(p.get("quiet_start"),p.get("quiet_end"))){
            var quiet=current.toLocalDate().atTime(LocalTime.parse(p.get("quiet_start").toString())).atZone(ZONE);
            if(!quiet.isAfter(current))quiet=quiet.plusDays(1);
            if(quiet.isBefore(until))until=quiet;
        }
        boolean offline=Boolean.TRUE.equals(b.get("offlineCapable"))&&learningAllowed(education);
        var result=new LinkedHashMap<String,Object>();
        result.put("pollAfterSeconds",30);result.put("offlineGrade",offline?number(education.get("grade")):0);
        result.put("offlineUntil",offline?until.toEpochSecond():0);
        if(number(p.get("revision"))>0&&!Boolean.TRUE.equals(status.get("educationOnly"))){
            var reminder=reminders.offer(child,c.get("birth_date"),mac,current);
            if(!reminder.isEmpty())result.put("reminder",reminder);
        }
        return result;
    }
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public Object takeReminder(Map<String,Object>b){
        String mac=text(b,"mac",64);var c=device(b);if(c==null)return Map.of();
        String child=c.get("id").toString();
        if(b.containsKey("ackId")){
            Object raw=b.get("ackId");String state=Objects.toString(b.get("ackState"),"");
            boolean acknowledged=raw instanceof String id&&id.matches("[a-f0-9]{32}")
                &&reminders.acknowledge(child,mac,id,state);
            return Map.of("acknowledged",acknowledged);
        }
        var status=gate(Map.of("mac",mac,"active",false),true);
        if(!Boolean.TRUE.equals(status.get("allowed"))||number(profile(child).get("revision"))<1)return Map.of();
        if(Boolean.TRUE.equals(status.get("educationOnly"))||!Boolean.TRUE.equals(status.get("petFeaturesAllowed")))return Map.of();
        String id=text(b,"id",32);if(!id.matches("[a-f0-9]{32}"))return Map.of();
        var reminder=reminders.take(child,mac,id,ZonedDateTime.now(ZONE));
        if(reminder.isEmpty())return Map.of();
        status.put("reminder",reminder);return status;
    }
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public Map<String,Object> gate(Map<String,Object> b,boolean heartbeat){
        var c=device(b);
        if(c==null){if(b.containsKey("expectedChildId"))throw new RenException("孩子的设备绑定已变化，请刷新后重试");return Map.of("bound",false);}
        String child=c.get("id").toString();
        if(b.containsKey("expectedChildId")&&!Objects.equals(child,b.get("expectedChildId")))throw new RenException("孩子的设备绑定已变化，请刷新后重试");
        c.putAll(require(one("SELECT * FROM ai_monitor_child WHERE id=? FOR UPDATE",child)));var p=profile(child);
        Map<String,Object> out=new LinkedHashMap<>();out.put("bound",true);out.put("allowed",true);out.put("childId",child);out.put("monitorVersion",c.get("policy_version"));var eduVersion=one("SELECT revision,enabled,cloud_consent FROM ai_edu_profile WHERE child_id=?",child);String versionSuffix=policyVersionSuffix(c,eduVersion);out.put("version",p.get("revision")+versionSuffix);out.put("prompt",context(p));out.put("blockedTopics",list(p.get("blocked_topics_json")));out.put("corePattern",PetPolicy.patterns());out.put("topicPatterns",PetPolicy.topicPatterns());out.put("petName",p.get("pet_name"));
        out.put("petFeaturesAllowed",yes(p.get("enabled")));
        String content=heartbeat?"":text(b,"text",2000);String risk=MonitorPolicy.risk(content);
        if(b.get("cancelGameEventId") instanceof String event){
            if(!event.matches("[a-zA-Z0-9_-]{1,64}"))throw new RenException("游戏请求标识无效");
            boolean cancelled=cancelGame(child,event,b.get("gameToken") instanceof String token?token:null);
            if(cancelled)db.update("UPDATE ai_pet_challenge SET status='PAUSED' WHERE child_id=? AND event_id=? AND status='OPEN'",child,event);
            out.put("gameCancelled",cancelled);
        }
        if(Set.of("URGENT","SAFE_CONTACT").contains(risk)){cancelGame(child);out.put("emergency",true);return out;}
        var stopAction=heartbeat?null:MonitorPolicy.deviceAction(content,b.get("controlContext"));
        if(stopAction!=null&&"CAMERA_STOP".equals(stopAction.get("kind"))){
            if(cameraPreviews!=null)cameraPreviews.getObject().stopDevice(text(b,"mac",64));
            out.put("deviceAction",stopAction);out.put("controlReply",true);return out;
        }
        if(!heartbeat&&xiaozhi.modules.monitor.MonitorService.stoppingOrPausing(content)){cancelGame(child);return out;}
        if("DELETED".equals(c.get("state")))return denied(out,"这个孩子档案已删除，请家长检查绑定。");
        if(!VOICE_STATES.contains(c.get("state")))return denied(out,"当前档案不可用，请和家长一起检查设置。");
        String identityMac=text(b,"mac",64);
        if(!heartbeat&&xiaozhi.modules.monitor.MonitorService.identityChanged(content)){
            xiaozhi.modules.monitor.MonitorService.requireIdentity(db,c,identityMac,text(b,"sessionId",80));
            cancelGame(child);out.put("identityConfirmationRequired",true);out.put("controlReply",true);
            return denied(out,"个人内容已暂停。请本人回来使用时说“我是本人”。");
        }
        if(xiaozhi.modules.monitor.MonitorService.identityPending(db,child,identityMac)){
            if(!heartbeat&&xiaozhi.modules.monitor.MonitorService.confirmsIdentity(content)){
                xiaozhi.modules.monitor.MonitorService.confirmIdentity(db,child,identityMac);
                out.put("identityConfirmed",true);out.put("controlReply",true);return denied(out,"");
            }
            if(stopAction==null||"CAMERA".equals(stopAction.get("kind"))){
                out.put("identityConfirmationRequired",true);out.put("controlReply",true);
                return denied(out,"个人内容已暂停。请本人回来使用时说“我是本人”。");
            }
        }
        if(!heartbeat&&forgetCommand(content)){
            clearMemory(child,c,null);
            var cleared=profile(child);
            out.put("prompt",context(cleared));out.put("version",number(cleared.get("revision"))+versionSuffix);
            out.put("handled",true);out.put("controlReply",true);out.put("reply","已清除保存的兴趣偏好和成长记忆，并关闭跨会话记忆。");return out;
        }
        int childAge=age(c);
        var grants=voiceGrants(c,p,eduVersion,childAge);
        boolean education=grants.education(), monitoring=grants.monitoring(), companion=grants.companion();
        out.put("educationAllowed",education);out.put("monitoring",monitoring);
        // A saved companion grant remains independent of observation assent.
        out.put("companionAllowed",companion);
        out.put("standalone",!monitoring&&companion);
        out.put("educationOnly",education&&!monitoring&&!companion);
        boolean gamesAllowed=education&&yes(p.get("enabled"))&&(monitoring||companion);
        out.put("gameAllowed",gamesAllowed);
        boolean visibleGame=b.get("visibleChallengeId") instanceof String game&&!game.isBlank();
        if(!gamesAllowed){
            cancelGame(child);
            int paused=db.update("UPDATE ai_pet_challenge SET status='PAUSED' WHERE child_id=? AND status='OPEN'",child);
            if(paused>0||visibleGame)out.put("leaveGame",true);
        }
        if(!grants.available())return denied(out,"当前没有可用的陪伴或学习授权，请和家长一起检查设置。");
        // Defaults shown in the UI are effective before the first settings save.
        {
            LocalDate day=LocalDate.now(ZONE);var use=one("SELECT * FROM ai_pet_usage WHERE child_id=? AND usage_day=? FOR UPDATE",child,day);
            int used=use==null?0:number(use.get("used_seconds"));
            if(!heartbeat||Boolean.TRUE.equals(b.get("active"))){
                int delta=0;
                if(use!=null){
                    Object raw=use.get("last_seen");Instant last=raw instanceof Timestamp t?t.toInstant():((LocalDateTime)raw).atZone(ZONE).toInstant();
                    long elapsed=Duration.between(last,Instant.now()).getSeconds();
                    if(elapsed>=0&&elapsed<=25)delta=(int)elapsed;
                }
                db.update("INSERT INTO ai_pet_usage(child_id,usage_day,used_seconds,last_seen) VALUES(?,?,?,?) ON DUPLICATE KEY UPDATE used_seconds=used_seconds+VALUES(used_seconds),last_seen=VALUES(last_seen)",child,day,delta,now());
                used+=delta;
            }
            out.put("usedSeconds",used);
            var testUntil=adultTestWindow.expiresAt(c,text(b,"mac",64));
            if(testUntil.isPresent())out.put("adultTestWindowUntil",testUntil.get().toString());
            if(testUntil.isEmpty() && inQuietHours(p,LocalTime.now(ZONE)))
                return denied(out,"现在是家长设置的休息时段，我们之后再继续。");
        }
        // Learning-only authorization does not carry a companion persona or
        // retrieve facts from its separately controlled long-term memory.
        out.put("prompt",!yes(p.get("enabled"))||Boolean.TRUE.equals(out.get("educationOnly"))?"":out.get("prompt")+growthContext(child,c,p,content));
        if(heartbeat){
            out.put("cameraAllowed",(monitoring||companion)&&yes(p.get("camera_allowed")));
            if(!yes(p.get("enabled"))||Boolean.TRUE.equals(out.get("educationOnly")))return out;
            var pending=one("SELECT * FROM ai_pet_feed WHERE child_id=? AND device_mac=? AND status IN ('RESERVED','STARTED','UNKNOWN') ORDER BY created_at LIMIT 1",child,text(b,"mac",64));
            if(pending!=null)out.put("feed",feedView(child,pending));
            else if(Boolean.TRUE.equals(b.get("reminderReady")) && number(p.get("revision"))>0
                && Objects.equals(out.get("version"),b.get("reminderVersion"))){
                var reminder=reminders.offer(child,c.get("birth_date"),text(b,"mac",64),ZonedDateTime.now(ZONE));
                if(!reminder.isEmpty())out.put("reminder",reminder);
            }
            return out;
        }
        var explicitAction=MonitorPolicy.deviceAction(content,b.get("controlContext"));
        boolean observedGameRequest=PetGameIntents.observedRequest(content);
        if(!gamesAllowed&&(observedGameRequest||content.matches("(?:请)?(?:开始知识游戏|开始知识互动|来个知识游戏|来个小挑战|围绕刚才(?:来个|做个)?(?:知识游戏|小挑战)|玩知识游戏|继续知识互动|继续游戏|继续小练习|查看知识反馈|看看知识反馈|知识反馈|这题的反馈)[。！？!?]*")
            ||visibleGame&&(content.matches("(?:请)?(?:给个提示|提示一下|知识提示|讲解这题|看看答案|告诉我答案)[。！？!?]*")||content.matches("^(?:我的答案是|我回答的是|答案是).+")))){
            out.put("handled",true);out.put("leaveGame",true);out.put("reply","知识互动当前已暂停，可以继续使用已获授权的聊天或学习功能。");return out;
        }
        if(!yes(p.get("enabled"))){
            if(PetPolicy.feeding(content)||PetPolicy.basket(content)){
                out.put("handled",true);out.put("reply","陪伴与游戏当前已关闭，可以继续使用已获授权的聊天或学习功能。");
            }
            return out;
        }
        if(Boolean.TRUE.equals(out.get("educationOnly")))return out;
        if(!yes(p.get("camera_allowed"))&&explicitAction!=null&&"CAMERA".equals(explicitAction.get("kind")))return denied(out,"摄像头功能当前未获家长允许，可以先用语言描述。");
        if(!PetPolicy.permitted(content,list(p.get("blocked_topics_json"))))return denied(out,"这个话题不在当前可用范围，我们可以换个安全的问题。");
        if(growth!=null){
            var action=growth.voice(c,text(b,"mac",64),Objects.toString(b.get("sessionId"),""),content,yes(p.get("memory_enabled")));
            if(!action.isEmpty()){out.putAll(action);return out;}
        }
        if(content.matches("(?:请)?(?:查看知识准备|知识准备状态|重试知识题)[。！？!?]*")){
            out.put("handled",true);
            if(!gamesAllowed){out.put("reply","知识互动当前未获授权，准备任务不会自动重试。");return out;}
            var job=one("SELECT * FROM ai_pet_knowledge_job WHERE child_id=? AND device_mac=? ORDER BY created_at DESC,id DESC LIMIT 1",child,text(b,"mac",64));
            if(job==null){out.put("reply","还没有知识准备记录，可以说开始知识游戏。");return out;}
            if(!Objects.equals(out.get("version"),job.get("policy_version"))){out.put("reply","这份知识准备的授权或设置已变化，请开始新的知识游戏。");return out;}
            boolean retry=content.contains("重试");
            var view=PetKnowledgeJobs.view(job);
            if(retry&&!Boolean.TRUE.equals(view.get("knowledgeRetryable"))){out.putAll(view);if("".equals(out.get("reply")))out.put("reply","题目已经准备完成，可以说查看知识准备。");return out;}
            out.put("gameRequest",true);out.put("gameEventId",job.get("event_id"));out.put("knowledgeStatusOnly",!retry);
            if(job.get("feed_id")!=null)out.put("feedId",job.get("feed_id"));
            if(retry)out.put("gameToken",beginGame(child,job.get("event_id").toString(),null));
            return out;
        }
        if(observedGameRequest||content.matches("(?:请)?(?:开始知识游戏|开始知识互动|来个知识游戏|来个小挑战|围绕刚才(?:来个|做个)?(?:知识游戏|小挑战)|玩知识游戏)[。！？!?]*")){
            out.put("gameToken",beginGame(child,text(b,"eventId",64),null));
            out.put("handled",true);out.put("gameRequest",true);return out;
        }
        if(content.matches("(?:请)?(?:查看知识反馈|看看知识反馈|知识反馈|这题的反馈)[。！？!?]*")){
            var last=one("SELECT * FROM ai_pet_challenge WHERE child_id=? AND status='ANSWERED' ORDER BY updated_at DESC LIMIT 1",child);
            out.put("handled",true);out.put("reply",last==null?"还没有作答记录，可以直接开始知识游戏。":!challengeCurrent(c,last)?"这道互动的设置或资料已变化，可以重新开始一个知识游戏。":guard(child,Objects.toString(last.get("human_feedback"),Objects.toString(last.get("feedback"),"题目的详细核对还在进行，可以稍后再问。"))));return out;
        }
        if(content.matches("(?:请)?(?:继续知识互动|继续游戏|继续小练习)[。！？!?]*")){
            var prior=one("SELECT * FROM ai_pet_challenge WHERE child_id=? AND status IN ('OPEN','PAUSED') ORDER BY created_at DESC LIMIT 1",child);
            if(prior==null){out.put("handled",true);out.put("reply","还没有暂停中的互动，可以直接开始学习，或查看食物篮。");return out;}
            if(!challengeCurrent(c,prior)){db.update("UPDATE ai_pet_challenge SET status='PAUSED' WHERE id=?",prior.get("id"));out.put("handled",true);out.put("leaveGame",true);out.put("reply","这道互动的设置或资料已变化，请重新开始一个知识游戏。");return out;}
            db.update("UPDATE ai_pet_challenge SET status='OPEN' WHERE id=?",prior.get("id"));out.putAll(challengeView(prior));out.put("handled",true);return out;
        }
        if(PetPolicy.basket(content)){
            db.update("UPDATE ai_pet_challenge SET status='PAUSED' WHERE child_id=? AND status='OPEN'",child);out.put("leaveGame",true);
            String items=String.join("，",foods(child).stream().filter(x->number(x.get("quantity"))>0).map(x->x.get("name")+""+x.get("quantity")+"份").toList());out.put("handled",true);out.put("foods",foods(child));out.put("inputText",content.contains("实物")?content+"（按食物篮指令理解）":content);out.put("reply",(items.isEmpty()?"食物篮现在还没有食物，可以先完成一次学习活动。":"食物篮里有："+items+"。")+"食物来自学习活动，没有食物也能直接学习。");return out;
        }
        if(PetPolicy.feeding(content)){
            String food=PetPolicy.food(content.replaceAll("\\s+",""));if(food==null){out.put("handled",true);out.put("foods",foods(child));out.put("reply","想投喂哪种屏幕里的食物？可以说投喂苹果，或查看食物篮。");return out;}
            try{out.put("feed",reserve(child,food,text(b,"eventId",64),text(b,"mac",64)));out.put("reply","收到这份"+PetPolicy.FOOD.get(food)+"，正在准备投喂。");}catch(RenException e){out.put("reply",e.getMsg());}out.put("handled",true);return out;
        }
        if(content.matches(".*(?:不玩了|退出游戏|暂停游戏|继续学习|开始学习|开始今天的课程|待机).*")){
            cancelGame(child);
            db.update("UPDATE ai_pet_challenge SET status='PAUSED' WHERE child_id=? AND status='OPEN'",child);
            if(content.matches(".*(?:不玩了|退出游戏|暂停游戏).*")){out.put("handled",true);out.put("restoreCard",true);out.put("reply","知识互动先暂停，随时可以直接学习或聊天。");return out;}
        }
        var challenge=one("SELECT * FROM ai_pet_challenge WHERE child_id=? AND status='OPEN' ORDER BY created_at DESC LIMIT 1",child);
        if(challenge!=null&&!challengeCurrent(c,challenge)){
            db.update("UPDATE ai_pet_challenge SET status='PAUSED' WHERE id=?",challenge.get("id"));out.put("leaveGame",true);challenge=null;
        }
        if(challenge!=null&&b.containsKey("visibleChallengeId")&&!Objects.equals(challenge.get("id"),b.get("visibleChallengeId"))){
            db.update("UPDATE ai_pet_challenge SET status='PAUSED' WHERE id=? AND status='OPEN'",challenge.get("id"));
            out.put("leaveGame",true);challenge=null;
        }
        if(challenge!=null&&content.matches("(?:请)?(?:给个提示|提示一下|知识提示|讲解这题|看看答案|告诉我答案)[。！？!?]*")){
            try{var step=json.readTree(challenge.get("step_json").toString());boolean reveal=content.matches(".*(?:讲解|答案).*");
                if(reveal)db.update("UPDATE ai_pet_challenge SET solution_shown=1 WHERE id=?",challenge.get("id"));
                out.put("handled",true);out.putAll(gameHelpView(challenge.get("id").toString(),guard(child,reveal?EducationCatalog.learningText(step)+"。这次先一起看讲解，之后可以换个小挑战核对理解。":step.path("hint").asText("先回想刚才的讲解，找出题目里的关键词，再试着说出你的想法。")),reveal));return out;
            }catch(Exception e){throw new RenException("知识提示暂不可用");}
        }
        String teachingWord=content.replaceAll("[\\s，,。.!！?？、]+$", "").toLowerCase(Locale.ROOT);
        boolean lookupRequest=(Boolean.TRUE.equals(b.get("dictionaryIntent"))&&!content.startsWith("我的答案是"))||catalog.teachingEnglish(teachingWord)||EnglishSpeech.resolve(content)!=null
            ||EnglishSpeech.meaningQuestion(content)!=null||EnglishSpeech.audioKind(content)!=null||EnglishSpeech.diagramKind(content)!=null
            ||(!content.startsWith("我的答案是")&&(xiaozhi.modules.education.LearningIntents.candidate(content)
                ||xiaozhi.modules.education.LearningIntents.readingCommand(content)));
        if(challenge!=null&&explicitAction==null&&!lookupRequest&&!PetPolicy.hardware(content)&&!content.matches(".*(?:[？?]|你叫什么|你是谁|查.{0,3}字|查单词|查词|怎么写|怎么拼|怎么读|听拼写|听拼读|听单词发音|读书|阅读|讲故事|心情|难过|生气|想聊|不玩了|退出游戏|继续学习|开始学习|开始今天的课程).*")){
            if(content.matches("^(?:我的答案是|我回答的是|答案是)[\\s，。！？,.!?]*$")){out.put("handled",true);out.put("reply","还没有听到具体回答，可以先想一想，也可以要一个提示。这次不评分和发奖励。");return out;}
            try{if(EducationService.confirmAnswer(json.readTree(challenge.get("step_json").toString()),content)){
                out.put("handled",true);out.put("reply","我听到的是“"+content+"”，还不能确定这是本题的回答。想答题可以说“我的答案是”再接答案；想查看食物篮或执行指令，也可以直接说。这次先不评分和发奖励。");return out;
            }}catch(java.io.IOException e){throw new RenException("互动题目暂不可用");}
            int earned=answerChallenge(child,challenge,content);out.put("handled",true);out.put("restoreCard",true);
            try{var step=json.readTree(challenge.get("step_json").toString());Integer reference=EducationService.ruleScore(step,content);
                String feedback=reference==null?"我会结合题目核对你的想法；还不能直接认定已经掌握。":reference>=80?"这次回答与参考一致。":("这次回答与参考有些不同。我们一起看："+EducationCatalog.learningText(step)+"。参考回答是："+step.path("accepted").path(0).asText()+"。");
                out.put("reply",guard(child,feedback+(earned>0?"这次参与获得1份"+PetPolicy.FOOD.get(p.get("favorite_food"))+"。":"这项参与奖励已领取或今天已达到上限。")+"进一步的知识核对完成后，可说查看知识反馈。也可以继续聊天或休息。"));
            }catch(Exception e){out.put("reply","这次回答已保存，可以稍后查看知识反馈。");}return out;
        }
        if(challenge!=null){db.update("UPDATE ai_pet_challenge SET status='PAUSED' WHERE id=?",challenge.get("id"));out.put("leaveGame",true);}
        if(yes(p.get("memory_enabled"))&&number(p.get("revision"))>0&&content.matches("^(?:我喜欢|我对).{1,16}(?:感兴趣)?[。！!]*$")){
            var saved=new ArrayList<>(list(p.get("interests_json")));INTERESTS.forEach((key,label)->{if(content.contains(label)&&!saved.contains(key)&&saved.size()<4)saved.add(key);});
            if(!saved.equals(list(p.get("interests_json")))){
                db.update("UPDATE ai_pet_profile SET interests_json=?,revision=revision+1,updated_at=? WHERE child_id=?",encode(saved),now(),child);
                p=profile(child);
                out.put("prompt",context(p)+growthContext(child,c,p,content));out.put("version",p.get("revision")+versionSuffix);
            }
        }
        if(content.matches(".*(?:以后叫你|给你取名|你的名字改成).{1,24}")){
            String name=content.replaceFirst("^.*(?:以后叫你|给你取名|你的名字改成)","").replaceAll("[。！？!？]$","");
            if(!yes(p.get("child_rename_allowed")))return denied(out,"宠物名字目前由家长设置，可以和家长一起商量。");
            if(number(p.get("revision"))==0)return denied(out,"请先让家长保存宠物设置，之后可以按允许的范围改名。");
            name=PetPolicy.name(name);db.update("UPDATE ai_pet_profile SET pet_name=?,revision=revision+1,updated_at=? WHERE child_id=?",name,now(),child);out.put("handled",true);out.put("reply","好呀，以后可以叫我"+name+"。设备的唤醒词仍保持原来的设置。");out.put("version",(number(p.get("revision"))+1)+versionSuffix);return out;
        }
        if(Boolean.TRUE.equals(out.get("standalone"))){
            out.put("prompt",MonitorPolicy.prompt(childAge,null,null)+context(p)+growthContext(child,c,p,content));
            if(explicitAction!=null)out.put("deviceAction",explicitAction);
        }
        return out;
    }
    public Object history(String child,String kind,int page){
        child(child,false);if(page<1||page>10000)throw new RenException("页码无效");
        if("feeds".equals(kind))return Map.of("items",db.queryForList("SELECT f.id,f.food_id,f.status,f.created_at,f.updated_at,k.status knowledge_state,k.reason knowledge_reason,k.retryable knowledge_retryable,k.attempts knowledge_attempt,k.challenge_id knowledge_challenge_id FROM ai_pet_feed f LEFT JOIN ai_pet_knowledge_job k ON k.feed_id=f.id AND k.child_id=f.child_id WHERE f.child_id=? ORDER BY f.created_at DESC,f.id DESC LIMIT 10 OFFSET ?",child,(page-1)*10),"total",db.queryForObject("SELECT COUNT(*) FROM ai_pet_feed WHERE child_id=?",Integer.class,child));
        String table=switch(kind){case "rewards"->"ai_pet_reward";case "knowledge"->"ai_pet_knowledge_job";case "challenges"->"ai_pet_challenge";default->throw new RenException("记录类型无效");};
        String columns=switch(kind){case "challenges"->"id,lesson_id,status,content,asr_content,score,feedback,human_score,human_feedback,ai_status,ai_model,created_at";case "knowledge"->"id,event_id,feed_id,status,reason,retryable,attempts,challenge_id,created_at,updated_at";default->"id,source_kind,source_id,food_id,quantity,knowledge_label,created_at";};
        return Map.of("items",db.queryForList("SELECT "+columns+" FROM "+table+" WHERE child_id=? ORDER BY created_at DESC,id DESC LIMIT 10 OFFSET ?",child,(page-1)*10),"total",db.queryForObject("SELECT COUNT(*) FROM "+table+" WHERE child_id=?",Integer.class,child));
    }
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public Map<String,Object> reserve(String child,String food,String event,String mac){
        var childProfile=require(one("SELECT * FROM ai_monitor_child WHERE id=? AND state<>'DELETED' FOR UPDATE",child));if(!PetPolicy.FOOD.containsKey(food)||!event.matches("[a-zA-Z0-9_-]{1,64}"))throw new RenException("投喂参数无效");
        var existing=one("SELECT * FROM ai_pet_feed WHERE child_id=? AND event_id=?",child,event);if(existing!=null)return feedView(child,existing);
        var settings=profile(child);if(number(settings.get("revision"))==0)throw new RenException("请先由家长保存宠物设置");
        if(!companionAllowed(childProfile,settings))throw new RenException("投喂属于3—17岁且已开启的陪伴功能，另行授权的学习仍可使用");
        boolean testing=adultTestWindow.active(childProfile,mac);
        if(!yes(settings.get("enabled"))||(!testing&&inQuietHours(settings,LocalTime.now(ZONE))))throw new RenException("当前设置暂停了陪伴与投喂");
        if(db.queryForObject("SELECT COUNT(*) FROM ai_pet_feed WHERE child_id=? AND status IN ('RESERVED','STARTED','UNKNOWN')",Integer.class,child)>0)throw new RenException("上一份投喂仍待确认，请先核对设备状态");
        int changed=db.update("UPDATE ai_pet_food SET quantity=quantity-1 WHERE child_id=? AND food_id=? AND quantity>0",child,food);if(changed!=1)throw new RenException("这份食物暂时没有库存，可以直接学习获得食物");
        String key=id();db.update("INSERT INTO ai_pet_feed(id,child_id,device_mac,event_id,food_id) VALUES(?,?,?,?,?)",key,child,mac,event,food);cancelGame(child);beginGame(child,key,null);return feedView(child,require(one("SELECT * FROM ai_pet_feed WHERE id=?",key)));
    }
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public Object feedWeb(String child,Map<String,Object> b){child(child,true);String mac=text(b,"mac",64);var bound=device(Map.of("mac",mac));if(bound==null||!child.equals(bound.get("id")))throw new RenException("设备不属于该孩子");return reserve(child,text(b,"foodId",24),text(b,"eventId",64),mac);}
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public Object receipt(Map<String,Object> b){
        var c=require(device(b));String child=c.get("id").toString(),feed=text(b,"feedId",32),state=text(b,"status",24);require(one("SELECT id FROM ai_monitor_child WHERE id=? FOR UPDATE",child));var f=require(one("SELECT * FROM ai_pet_feed WHERE id=? AND child_id=? AND device_mac=? FOR UPDATE",feed,child,text(b,"mac",64)));
        String old=f.get("status").toString();if("COMPLETED".equals(old))return completedFeed(c,f,feed,text(b,"mac",64));if(Set.of("NOT_STARTED","INTERRUPTED").contains(old))return f;
        if(!Set.of("STARTED","COMPLETED","INTERRUPTED","NOT_STARTED","UNKNOWN").contains(state))throw new RenException("设备回执无效");
        if("NOT_STARTED".equals(state)&&!"RESERVED".equals(old))throw new RenException("投喂已经开始，不能按未开始恢复食物");
        if("NOT_STARTED".equals(state))db.update("UPDATE ai_pet_food SET quantity=quantity+1 WHERE child_id=? AND food_id=?",child,f.get("food_id"));
        db.update("UPDATE ai_pet_feed SET status=?,updated_at=? WHERE id=?",state,now(),feed);
        if("COMPLETED".equals(state))return completedFeed(c,require(one("SELECT * FROM ai_pet_feed WHERE id=?",feed)),feed,text(b,"mac",64));
        return require(one("SELECT * FROM ai_pet_feed WHERE id=?",feed));
    }
    private Map<String,Object> completedFeed(Map<String,Object> child,Map<String,Object> feed,String id,String mac){
        if("DELETED".equals(child.get("state"))||!canDeliverChallenge(child,mac)){var result=new LinkedHashMap<>(feed);result.putAll(PetKnowledgeJobs.view(Map.of("status","FAILED","reason","AUTHORIZATION_REQUIRED","attempts",0)));result.put("learningAvailable",false);return result;}
        var job=new PetKnowledgeJobs(db).byFeed(child.get("id").toString(),id);
        if(job!=null){var view=new LinkedHashMap<String,Object>(PetKnowledgeJobs.view(job));view.put("feedId",id);view.put("status","COMPLETED");view.put("learningAvailable",true);if("READY".equals(job.get("status"))){var challenge=one("SELECT * FROM ai_pet_challenge WHERE id=? AND child_id=?",job.get("challenge_id"),child.get("id"));if(challenge!=null&&challengeCurrent(child,challenge))view.putAll(challengeView(challenge));}return view;}
        var existing=one("SELECT * FROM ai_pet_challenge WHERE feed_id=?",id);
        if(existing!=null)return challengeCurrent(child,existing)?challengeView(existing):Map.of("feedId",id,"status","COMPLETED","learningAvailable",false);
        // Source selection happens once in PetGames, after the voice service has
        // supplied its current approved reference. Never publish a placeholder.
        return Map.of("feedId",id,"status","COMPLETED","learningAvailable",true);
    }
    Map<String,Object> challenge(String child,String feed){
        var existing=one("SELECT * FROM ai_pet_challenge WHERE feed_id=?",feed);if(existing!=null)return challengeCurrent(require(one("SELECT * FROM ai_monitor_child WHERE id=?",child)),existing)?challengeView(existing):Map.of("feedId",feed,"status","COMPLETED");
        var p=one("SELECT * FROM ai_edu_profile WHERE child_id=? AND enabled=1 AND cloud_consent=1",child);if(p==null)return Map.of("reply","谢谢这份虚拟食物！随时可以直接问我知识，也可以请家长开启学习。");
        int grade=number(p.get("grade"));var recent=one("SELECT lesson_id FROM ai_edu_run WHERE child_id=? ORDER BY updated_at DESC LIMIT 1",child);String lesson=recent==null?catalog.lessons(grade).getFirst().get("id").toString():recent.get("lesson_id").toString();
        try{catalog.suitable(lesson,grade);}catch(Exception e){lesson=catalog.lessons(grade).getFirst().get("id").toString();}
        var course=catalog.lesson(lesson);var steps=course.path("steps");int index=db.queryForObject("SELECT COUNT(*) FROM ai_pet_challenge WHERE child_id=? AND lesson_id=?",Integer.class,child,lesson)%steps.size();var step=staticGameStep(lesson,course,index);
        db.update("UPDATE ai_pet_challenge SET status='PAUSED' WHERE child_id=? AND status='OPEN'",child);String key=id();db.update("INSERT INTO ai_pet_challenge(id,child_id,feed_id,lesson_id,step_json,grade) VALUES(?,?,?,?,?,?)",key,child,feed,lesson,step.toString(),grade);
        var row=require(one("SELECT * FROM ai_pet_challenge WHERE id=?",key));
        if(!challengeCurrent(require(one("SELECT * FROM ai_monitor_child WHERE id=?",child)),row)){db.update("UPDATE ai_pet_challenge SET status='PAUSED' WHERE id=?",key);return Map.of("feedId",feed,"status","COMPLETED");}
        return challengeView(row);
    }
    private boolean canDeliverChallenge(Map<String,Object> child,String mac){
        var status=gate(Map.of("mac",mac,"expectedChildId",child.get("id"),"active",false),true);
        return Boolean.TRUE.equals(status.get("allowed"))&&Boolean.TRUE.equals(status.get("gameAllowed"));
    }
    boolean challengeCurrent(Map<String,Object> child,Map<String,Object> row){
        if(row==null||!Objects.equals(child.get("id"),row.get("child_id")))return false;
        var education=one("SELECT grade,enabled,cloud_consent FROM ai_edu_profile WHERE child_id=?",child.get("id"));
        if(!learningAllowed(education)||number(row.get("grade"))!=number(education.get("grade")))return false;
        String lesson=Objects.toString(row.get("lesson_id"),"");
        try{
            var step=json.readTree(row.get("step_json").toString());
            if(!presentations().replayable(lesson,step)||!PetPolicy.outputPermitted(gameQuestion(row,step),list(profile(child.get("id").toString()).get("blocked_topics_json"))))return false;
        }catch(Exception error){return false;}
        if("conversation".equals(lesson))return true;
        try{catalog.suitable(lesson,number(education.get("grade")));var course=catalog.lesson(lesson);return !course.has("ownerChild")||Objects.equals(child.get("id"),course.path("ownerChild").asText())&&xiaozhi.modules.monitor.ChildAgeStages.current(child).equals(course.path("ageStage").asText());}
        catch(Exception e){return false;}
    }
    String gameQuestion(Map<String,Object> row,com.fasterxml.jackson.databind.JsonNode step){
        return presentations().question(Objects.toString(row.get("lesson_id"),""),step);
    }
    Map<String,Object> challengeView(Map<String,Object> row){try{var step=json.readTree(row.get("step_json").toString());String value=step.path("title").asText("知识小互动")+"。"+gameQuestion(row,step)+"。可以说给个提示、讲解这题或退出游戏。没有食物也能学习或玩游戏。有效参与可获得1份虚拟食物，知识核对通过可再得1份，同一知识去重，每日最多10份。";String checked=guard(row.get("child_id").toString(),value);if(!value.equals(checked))throw new RenException("当前设置下这道题暂不可用");return Map.of("challengeId",row.get("id"),"reply",checked,"title",step.path("title").asText("知识小互动"),"text",gameCardText(checked),"source",step.path("source").asText("适龄课程"));}catch(Exception e){throw new RenException("互动题目暂不可用，可以直接继续学习或重新开始知识游戏");}}
    int answerChallenge(String child,Map<String,Object> row,String content){
        try{var step=json.readTree(row.get("step_json").toString());Integer score=EducationService.ruleScore(step,content);db.update("UPDATE ai_pet_challenge SET status='ANSWERED',content=?,score=?,ai_status='PENDING',updated_at=? WHERE id=? AND status='OPEN'",content,score,now(),row.get("id"));return grant(child,"GAME_PARTICIPATION",knowledgeSource(row),1,step.path("title").asText("知识互动"));}catch(Exception e){throw new RenException("互动回答保存未完成，请稍后重试");}
    }
    static String knowledge(String s){
        // Adding a validation constraint must not turn the same question into a new reward source.
        try{var node=new ObjectMapper().readTree(s);if(node.hasNonNull("knowledgeId"))return node.path("knowledgeId").asText();if(node.isObject()){var object=(com.fasterxml.jackson.databind.node.ObjectNode)node;if(object.path("sourceQuestion").isTextual())object.put("question",object.path("sourceQuestion").asText());object.remove(List.of("requiredText","contextText","sourceQuestion","gamePresentation"));}s=node.toString();}
        catch(java.io.IOException e){throw new RenException("互动题目暂不可用");}
        return UUID.nameUUIDFromBytes(s.getBytes(java.nio.charset.StandardCharsets.UTF_8)).toString();
    }
    static String knowledgeSource(Map<String,Object> row){String lesson=row.get("lesson_id").toString(),key=knowledge(row.get("step_json").toString());return key.startsWith(lesson+":")?key:lesson+":"+key;}
    String knowledgeTitle(Map<String,Object> row){
        try{String title=json.readTree(row.get("step_json").toString()).path("title").asText();return title.isBlank()?rewardTitle(knowledgeSource(row)):title;}
        catch(java.io.IOException e){throw new RenException("互动题目暂不可用");}
    }
    int grant(String child,String kind,String source,int amount){
        return grant(child,kind,source,amount,rewardTitle(source));
    }
    int grant(String child,String kind,String source,int amount,String label){
        var c=one("SELECT id FROM ai_monitor_child WHERE id=? AND state<>'DELETED' FOR UPDATE",child);if(c==null)return 0;var p=profile(child);if(number(p.get("revision"))==0||!yes(p.get("enabled")))return 0;
        if(one("SELECT child_id FROM ai_edu_profile WHERE child_id=? AND enabled=1 AND cloud_consent=1",child)==null)return 0;
        if(one("SELECT id FROM ai_pet_reward WHERE child_id=? AND source_kind=? AND source_id=?",child,kind,source)!=null)return 0;
        String equivalent=switch(kind){case "LEARNING"->"GAME_PARTICIPATION";case "GAME_PARTICIPATION"->"LEARNING";case "UNDERSTANDING"->"GAME_UNDERSTANDING";case "GAME_UNDERSTANDING"->"UNDERSTANDING";default->kind;};
        if(!equivalent.equals(kind)&&one("SELECT id FROM ai_pet_reward WHERE child_id=? AND source_kind=? AND source_id=?",child,equivalent,source)!=null)return 0;
        Integer today=db.queryForObject("SELECT COALESCE(SUM(quantity),0) FROM ai_pet_reward WHERE child_id=? AND created_at>=?",Integer.class,child,Timestamp.valueOf(LocalDate.now(ZONE).atStartOfDay()));if(today+amount>10)return 0;
        String food=p.get("favorite_food").toString();db.update("INSERT INTO ai_pet_reward(id,child_id,source_kind,source_id,food_id,quantity,knowledge_label) VALUES(?,?,?,?,?,?,?)",id(),child,kind,source,food,amount,label.length()>160?label.substring(0,160):label);
        db.update("INSERT INTO ai_pet_food(child_id,food_id,quantity) VALUES(?,?,?) ON DUPLICATE KEY UPDATE quantity=quantity+VALUES(quantity)",child,food,amount);
        return amount;
    }
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public void rewardAnswer(String child,String answer,String lesson,int step){grant(child,"LEARNING",lesson+":"+step,1);}
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public void rewardReview(String child,String review){
        var item=one("SELECT title FROM ai_edu_review WHERE id=? AND child_id=?",review,child);if(item==null)return;
        grant(child,"REVIEW",review+":"+LocalDate.now(ZONE),1,Objects.toString(item.get("title"),"知识复习"));
    }
    private void clearMemory(String child,Map<String,Object> c,Long actor){
        db.update("DELETE FROM ai_pet_growth_memory WHERE child_id=?",child);
        db.update("UPDATE ai_pet_profile SET interests_json='[]',memory_enabled=0,revision=revision+1,updated_at=? WHERE child_id=?",now(),child);
        // Audit survives erasure and also invalidates old forms before a pet
        // profile exists, without creating a new companion grant.
        db.update("INSERT INTO ai_monitor_audit(id,family_id,actor_id,action,object_id) VALUES(?,?,?,?,?)",id(),c.get("family_id"),actor,"PET_MEMORY_CLEARED",child);
    }
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public void forget(String child){var c=child(child,true);require(one("SELECT id FROM ai_monitor_child WHERE id=? FOR UPDATE",child));clearMemory(child,c,SecurityUser.getUserId());}
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public void erase(String child){child(child,true);require(one("SELECT id FROM ai_monitor_child WHERE id=? FOR UPDATE",child));for(String table:List.of("ai_pet_knowledge_job","ai_pet_challenge","ai_pet_feed","ai_pet_reward","ai_pet_food","ai_pet_usage"))db.update("DELETE FROM "+table+" WHERE child_id=?",child);db.update("UPDATE ai_pet_profile SET revision=revision+1,reward_after=?,updated_at=? WHERE child_id=?",now(),now(),child);}
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public Object resolve(String child,String feed,Map<String,Object> b){
        var c=child(child,true);require(one("SELECT id FROM ai_monitor_child WHERE id=? FOR UPDATE",child));var f=require(one("SELECT * FROM ai_pet_feed WHERE id=? AND child_id=? FOR UPDATE",feed,child));
        if(!Set.of("UNKNOWN","RESERVED").contains(f.get("status")))throw new RenException("仅能核对待确认或尚未接收的投喂");
        if(!yes(b.get("confirmed")))throw new RenException("请先核对设备实际情况");String state=text(b,"status",24);if(!Set.of("COMPLETED","NOT_STARTED").contains(state))throw new RenException("请选择实际结果");
        if("NOT_STARTED".equals(state))db.update("UPDATE ai_pet_food SET quantity=quantity+1 WHERE child_id=? AND food_id=?",child,f.get("food_id"));
        db.update("UPDATE ai_pet_feed SET status=?,updated_at=? WHERE id=?",state,now(),feed);db.update("INSERT INTO ai_monitor_audit(id,family_id,actor_id,action,object_id) VALUES(?,?,?,?,?)",id(),c.get("family_id"),SecurityUser.getUserId(),"PET_FEED_"+state,feed);return require(one("SELECT id,status FROM ai_pet_feed WHERE id=?",feed));
    }
    public void eraseInternal(String child){for(String table:List.of("ai_pet_knowledge_job","ai_pet_challenge","ai_pet_feed","ai_pet_reward","ai_pet_food","ai_pet_usage","ai_pet_profile"))db.update("DELETE FROM "+table+" WHERE child_id=?",child);}
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public void correctChallenge(String child,String challenge,Map<String,Object>b){
        var c=child(child,true);String content=text(b,"content",1000);
        require(one("SELECT id FROM ai_pet_challenge WHERE id=? AND child_id=? FOR UPDATE",challenge,child));
        boolean command=PetPolicy.basket(content)||PetPolicy.hardware(content)||PetPolicy.feeding(content)
            ||content.matches(".*(?:查字|怎么写|开始学习|开始今天的课程|继续学习|讲故事|退出游戏).*");
        db.update("UPDATE ai_pet_challenge SET asr_content=COALESCE(asr_content,content),content=?,score=NULL,human_score=NULL,human_feedback=NULL,feedback=?,ai_status=?,lease_id=NULL,attempts=0,status=?,updated_at=? WHERE id=? AND child_id=?",
            content,command?"已由监护成员纠正为指令，不作为作答或知识掌握依据。历史已发出的虚拟食物保留，不因此扣减。":null,command?"NOT_AN_ANSWER":"PENDING",command?"PAUSED":"ANSWERED",now(),challenge,child);
        db.update("INSERT INTO ai_monitor_audit(id,family_id,actor_id,action,object_id) VALUES(?,?,?,?,?)",id(),c.get("family_id"),SecurityUser.getUserId(),command?"PET_COMMAND_CORRECTION":"PET_ANSWER_CORRECTION",challenge);
    }
    @Scheduled(fixedDelay=15000) public void schedule(){if(busy.compareAndSet(false,true))worker.submit(()->{try{reviewJobs();}finally{busy.set(false);}});}
    void reviewJobs(){
        db.update("UPDATE ai_pet_knowledge_job SET status='FAILED',reason='PREPARATION_UNAVAILABLE',retryable=IF(attempts<2,1,0),lease_id=NULL,updated_at=CURRENT_TIMESTAMP(3) WHERE status='PREPARING' AND updated_at<TIMESTAMPADD(SECOND,-100,CURRENT_TIMESTAMP(3))");
        db.update("DELETE j FROM ai_pet_knowledge_job j JOIN ai_edu_profile p ON p.child_id=j.child_id WHERE j.updated_at<TIMESTAMPADD(DAY,-p.retention_days,CURRENT_TIMESTAMP)");
        db.update("DELETE FROM ai_pet_reminder_delivery WHERE reminder_day<DATE_SUB(CURRENT_DATE,INTERVAL 30 DAY)");
        db.update("DELETE FROM ai_edu_offline_pack WHERE expires_at<CURRENT_TIMESTAMP(3)");
        db.update("DELETE v FROM ai_edu_offline_view v JOIN ai_edu_profile p ON p.child_id=v.child_id WHERE v.received_at<TIMESTAMPADD(DAY,-p.retention_days,CURRENT_TIMESTAMP)");
        db.update("DELETE f FROM ai_pet_followup f JOIN ai_edu_profile p ON p.child_id=f.child_id WHERE f.status IN ('CLOSED','DECLINED','ANSWERED') AND f.updated_at<TIMESTAMPADD(DAY,-p.retention_days,CURRENT_TIMESTAMP)");
        db.update("DELETE g FROM ai_pet_challenge g JOIN ai_edu_profile p ON p.child_id=g.child_id WHERE g.updated_at<TIMESTAMPADD(DAY,-p.retention_days,CURRENT_TIMESTAMP)");
        db.update("DELETE FROM ai_pet_usage WHERE usage_day<DATE_SUB(CURRENT_DATE,INTERVAL 90 DAY)");
        new TransactionTemplate(transactions).executeWithoutResult(status->{
            var candidates=db.queryForList("SELECT a.child_id,a.id,a.rule_score,a.ai_score,a.human_score,r.lesson_id,a.step_index FROM ai_edu_answer a JOIN ai_edu_run r ON r.id=a.run_id JOIN ai_pet_profile p ON p.child_id=a.child_id WHERE p.enabled=1 AND (a.human_score IS NOT NULL OR a.ai_status='DONE') AND a.created_at>=p.reward_after AND COALESCE(a.human_score,a.rule_score,IF(a.ai_status='DONE',a.ai_score,NULL),0)>=80 AND NOT EXISTS(SELECT 1 FROM ai_pet_reward w WHERE w.child_id=a.child_id AND w.source_kind='UNDERSTANDING' AND w.source_id=CONCAT(r.lesson_id,':',a.step_index)) ORDER BY a.created_at LIMIT 50");
            for(var a:candidates)grant(a.get("child_id").toString(),"UNDERSTANDING",a.get("lesson_id")+":"+a.get("step_index"),1);
        });
        var jobs=db.queryForList("SELECT g.*,p.revision pet_revision,e.revision edu_revision FROM ai_pet_challenge g JOIN ai_pet_profile p ON p.child_id=g.child_id JOIN ai_edu_profile e ON e.child_id=g.child_id WHERE p.enabled=1 AND e.enabled=1 AND e.cloud_consent=1 AND ((g.ai_status='PENDING' AND g.attempts<3) OR (g.ai_status='RUNNING' AND g.updated_at<TIMESTAMPADD(SECOND,-120,CURRENT_TIMESTAMP))) ORDER BY g.created_at LIMIT 8");
        for(var job:jobs){String lease=id(),key=job.get("id").toString();int claimed=db.update("UPDATE ai_pet_challenge SET ai_status='RUNNING',lease_id=?,attempts=attempts+1,updated_at=? WHERE id=? AND (ai_status='PENDING' OR (ai_status='RUNNING' AND updated_at<TIMESTAMPADD(SECOND,-120,CURRENT_TIMESTAMP)))",lease,now(),key);if(claimed!=1)continue;
            try{var step=json.readTree(job.get("step_json").toString());var result=ai.grade(number(job.get("grade")),step,Objects.toString(job.get("content"),""));boolean conflict=EducationService.gradeNeedsReview(step,Objects.toString(job.get("content"),""),result);
                new TransactionTemplate(transactions).executeWithoutResult(status->{String child=job.get("child_id").toString();var c=one("SELECT id FROM ai_monitor_child WHERE id=? AND state<>'DELETED' FOR UPDATE",child);if(c==null)return;int changed=db.update("UPDATE ai_pet_challenge g JOIN ai_pet_profile p ON p.child_id=g.child_id JOIN ai_edu_profile e ON e.child_id=g.child_id SET g.ai_status=?,g.score=?,g.feedback=?,g.ai_model=?,g.lease_id=NULL,g.updated_at=? WHERE g.id=? AND g.lease_id=? AND p.enabled=1 AND e.enabled=1 AND e.cloud_consent=1 AND p.revision=? AND e.revision=?",(conflict?"REVIEW_REQUIRED":"DONE"),result.score(),guard(child,(conflict?"模型建议与参考答案不一致，需监护成员复核。":"")+result.feedback()),result.model(),now(),key,lease,job.get("pet_revision"),job.get("edu_revision"));if(changed==0)db.update("UPDATE ai_pet_challenge SET ai_status='PAUSED',lease_id=NULL WHERE id=? AND lease_id=?",key,lease);if(changed==1&&!conflict&&result.score()>=80&&!yes(job.get("solution_shown"))){int earned=grant(child,"GAME_UNDERSTANDING",knowledgeSource(job),1,knowledgeTitle(job));db.update("UPDATE ai_pet_challenge SET feedback=CONCAT(feedback,?) WHERE id=?",earned>0?" 这次知识核对获得1份虚拟食物。":" 这项知识核对奖励已领取或今天已达上限。",key);}});
            }catch(Exception e){db.update("UPDATE ai_pet_challenge SET ai_status=IF(attempts>=3,'FAILED','PENDING'),lease_id=NULL,updated_at=? WHERE id=? AND lease_id=?",now(),key,lease);}
        }
    }
    @PreDestroy public void stop(){worker.shutdownNow();}
}
