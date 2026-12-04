package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.sql.Timestamp;
import java.time.*;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.monitor.ChildAgeStages;
import xiaozhi.modules.security.user.SecurityUser;

/** Dictionary study uses the existing course/run/answer/grading pipeline. */
@Service @RequiredArgsConstructor
public class WordLearning {
    private final JdbcTemplate db;private final ObjectMapper json;private final EducationCatalog catalog;private final WordLessonRepository lessons;
    private static final Set<String> GOALS=Set.of("meaning","pinyin","stroke","spell","phonics");
    private static final Set<String> EVENTS=Set.of("LOOKUP","VIEW_DEMO","AUDIO_STARTED","AUDIO_COMPLETED");
    public static String label(String goal){return switch(goal){case "pinyin"->"拼音";case "stroke"->"笔画知识";case "spell"->"字母拼写";case "phonics"->"字母组合";default->"词义与用法";};}
    private Map<String,Object> profile(String child){var rows=db.queryForList("SELECT * FROM ai_edu_profile WHERE child_id=?",child);if(rows.isEmpty()||!EducationService.flag(rows.getFirst().get("enabled"))||!EducationService.flag(rows.getFirst().get("cloud_consent")))throw new RenException("请先由监护成员开启学习并确认记录设置");return rows.getFirst();}
    private String authorize(String child){Long user=SecurityUser.getUserId();if(user==null)throw new RenException("请先登录");var rows=db.queryForList("SELECT m.role,c.birth_date FROM ai_monitor_child c JOIN ai_monitor_member m ON m.family_id=c.family_id WHERE c.id=? AND m.user_id=? AND c.state<>'DELETED'",child,user);if(rows.isEmpty()||!Set.of("OWNER","GUARDIAN").contains(rows.getFirst().get("role")))throw new RenException("仅监护成员可记录学习");profile(child);return ChildAgeStages.current(rows.getFirst());}
    private String current(String child){profile(child);return new ChildAgeStages(db).current(child);}
    private String encode(Object value){try{return json.writeValueAsString(value);}catch(Exception e){throw new RenException("学习目标格式无效");}}
    public Map<String,Object> target(Map<String,Object> body){
        String query=EducationService.text(body,"query",64);int selected=0;
        if(body.get("reading") instanceof Number n)selected=n.intValue();
        var entry=catalog.dictionaryForDevice(query,selected);String language=entry.get("language").toString();
        String wanted=Objects.toString(body.get("readingLabel"),"").strip();
        if(!wanted.isEmpty()&&entry.get("readings") instanceof List<?> readings){int index=readings.indexOf(wanted);if(index<0)throw new RenException("所选读音已变化，请重新查词后选择");entry=catalog.dictionaryForDevice(query,index);}
        String goal=Objects.toString(body.get("goal"),"meaning");if(!GOALS.contains(goal))throw new RenException("学习目标无效");
        if((language.equals("zh")&&Set.of("spell","phonics").contains(goal))||(language.equals("en")&&Set.of("pinyin","stroke").contains(goal)))throw new RenException("该学习目标与字词语言不匹配");
        if(goal.equals("spell")&&!Boolean.TRUE.equals(entry.get("spellAudioAvailable")))throw new RenException("这个词可练习词义，字母拼写练习适用于基础拉丁字母");
        if(goal.equals("phonics")&&!Boolean.TRUE.equals(entry.get("phonicsAvailable")))throw new RenException("这个词还没有核实的组合拼读资料，可先练习拼写或词义");
        if(goal.equals("stroke")&&(!(entry.get("characters") instanceof List<?> glyphs)||glyphs.size()!=1||!Boolean.TRUE.equals(((Map<?,?>)glyphs.getFirst()).get("strokeAvailable"))))throw new RenException("请先选择有笔顺资料的单个汉字");
        String reading=language.equals("zh")?Objects.toString(entry.get("pinyin"),""):"";
        if(goal.equals("pinyin")&&reading.isBlank())throw new RenException("当前词条暂无可核实的拼音");
        return new LinkedHashMap<>(Map.of("query",entry.get("query"),"language",language,"readingLabel",reading,"reading",entry.getOrDefault("selectedReading",0),"goal",goal,"goalLabel",label(goal)));
    }
    String key(Map<String,Object> target){try{return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest((target.get("query")+"|"+target.get("language")+"|"+target.get("readingLabel")+"|"+target.get("goal")).getBytes(StandardCharsets.UTF_8)));}catch(Exception e){throw new IllegalStateException(e);}}
    private void requestedStage(String stage,Map<String,Object> body){String selected=Objects.toString(body.get("ageStage"),"current");if(!selected.equals("current")&&!selected.equals(stage))throw new RenException("历史年龄段仅供查看，请切回当前年龄段操作");}
    @Transactional public Object saveReview(String child,Map<String,Object> body){requestedStage(authorize(child),body);return saveReviewDevice(child,body);}
    @Transactional Object saveReviewDevice(String child,Map<String,Object> body){String stage=current(child);var target=target(body);String k="word:"+key(target);String title=target.get("query")+" · "+target.get("goalLabel")+(Objects.toString(target.get("readingLabel"),"").isBlank()?"":" · "+target.get("readingLabel"));
        if("meaning".equals(target.get("goal"))&&db.queryForList("SELECT id FROM ai_edu_review WHERE child_id=? AND age_stage=? AND item_type='WORD' AND item_key=?",child,stage,k).isEmpty())db.update("UPDATE ai_edu_review SET item_key=?,target_json=?,title=? WHERE child_id=? AND age_stage=? AND item_type='WORD' AND item_key=? AND target_json IS NULL",k,encode(target),DictionaryLibrary.clip(title,100),child,stage,target.get("query"));
        db.update("INSERT INTO ai_edu_review(id,child_id,item_type,item_key,title,due_at,age_stage,target_json) VALUES(?,?,'WORD',?,?,?,?,?) ON DUPLICATE KEY UPDATE target_json=VALUES(target_json),status='DUE',due_at=LEAST(due_at,VALUES(due_at)),updated_at=CURRENT_TIMESTAMP(3)",EducationService.id(),child,k,DictionaryLibrary.clip(title,100),Timestamp.from(Instant.now().plus(Duration.ofDays(1))),stage,encode(target));return Map.of("saved",true,"target",target);
    }
    private Map<String,Map<String,Object>> evidence(String child,String stage){
        Map<String,Map<String,Object>> values=new HashMap<>();for(var row:db.queryForList("SELECT w.target_key,a.ai_status,a.ai_score,a.human_score,a.id FROM ai_edu_word_lesson w JOIN ai_edu_run r ON r.lesson_id=w.id AND r.child_id=w.child_id JOIN ai_edu_answer a ON a.run_id=r.id AND a.child_id=w.child_id WHERE w.child_id=? AND w.age_stage=? ORDER BY a.created_at DESC,a.id DESC LIMIT 1000",child,stage))values.putIfAbsent("word:"+row.get("target_key"),row);return values;
    }
    void enrichReviews(String child,String stage,List<Map<String,Object>> reviews){var evidence=evidence(child,stage);for(var review:reviews)if("WORD".equals(review.get("item_type"))){var last=evidence.get(review.get("item_key"));review.put("practice_status",last==null?"NOT_STARTED":last.get("ai_status"));review.put("can_mark_mastered",passing(last));if(last!=null){review.put("practice_answer_id",last.get("id"));review.put("practice_score",last.get("human_score")!=null?last.get("human_score"):last.get("ai_score"));}}}
    private boolean passing(Map<String,Object> last){return last!=null&&(last.get("human_score")!=null&&EducationService.number(last.get("human_score"))>=80||"DONE".equals(last.get("ai_status"))&&last.get("ai_score")!=null&&EducationService.number(last.get("ai_score"))>=80);}
    boolean reviewEvidence(String child,Map<String,Object> review,boolean mastered){boolean pass=passing(evidence(child,review.get("age_stage").toString()).get(review.get("item_key")));if(mastered&&!pass)throw new RenException("请先完成这项字词练习，待评分通过或监护成员复核后再标记掌握");return pass;}
    @Transactional public Object createWeb(String child,Map<String,Object> body){requestedStage(authorize(child),body);return create(child,body);}
    @Transactional Object create(String child,Map<String,Object> body){
        var profile=profile(child);String stage=current(child);var target=target(body);String query=target.get("query").toString(),goal=target.get("goal").toString();String hash=key(target);
        var existing=db.queryForList("SELECT id FROM ai_edu_word_lesson WHERE child_id=? AND age_stage=? AND target_key=?",child,stage,hash);if(!existing.isEmpty())return Map.of("lessonId",existing.getFirst().get("id"),"target",target);
        var entry=catalog.dictionaryForDevice(query,EducationService.number(target.get("reading")));String id="word-"+EducationService.id();int grade=EducationService.number(profile.get("grade"));
        var step=new LinkedHashMap<String,Object>();step.put("title",query+" · "+label(goal));step.put("lookup",query);step.put("reading",target.get("reading"));step.put("wordGoal",goal);step.put("kind","OPEN");step.put("accepted",List.of());step.put("requiredText","");
        List<String> definitions=new ArrayList<>();for(Object raw:(List<?>)entry.getOrDefault("dictionaryDefinitions",List.of())){Object text=((Map<?,?>)raw).get("text");if(text!=null&&definitions.size()<6)definitions.add(DictionaryLibrary.clip(text.toString(),500));}
        String context=String.join("\n",definitions);if(goal.equals("meaning")&&context.isBlank())throw new RenException("当前词条没有可核实释义，暂不生成词义练习");
        step.put("text",goal.equals("meaning")?"一起练习“"+query+"”的意思和用法。可以结合生活中的事情来回答。":"本题练习"+label(goal)+"，不评判口音或发音准确度。");
        step.put("rubric","结合题目和提供的字典资料判断内容是否正确；仅评价本题，不要求超出年级的表达。不将浏览、下载或AI自己的播报视为学生作答。核实的来源资料："+DictionaryLibrary.clip(context,1600));
        switch(goal){
            case "spell"->{step.put("question","请按顺序写出或说出 "+query+" 的字母拼写。");step.put("kind","EXACT");step.put("accepted",List.of(query));}
            case "pinyin"->{String p=target.get("readingLabel").toString();step.put("question","“"+query+"”在当前所选读音中的拼音是什么？");step.put("kind","EXACT");String numbered=String.join(" ",EducationPinyin.syllables(p).stream().map(v->Objects.toString(EducationPinyin.describe(v).get("key"),v)).toList());step.put("accepted",List.of(p,numbered));}
            case "stroke"->{var glyph=(Map<?,?>)((List<?>)entry.get("characters")).getFirst();Object strokes=glyph.get("strokes");int count=strokes instanceof JsonNode node?node.size():((List<?>)strokes).size();step.put("question","“"+query+"”一共有几画？");step.put("kind","EXACT");step.put("accepted",List.of(Integer.toString(count),count+"画"));}
            case "phonics"->{List<?> groups=json.convertValue(entry.get("graphemes"),List.class);String expected=String.join(" / ",groups.stream().map(Object::toString).toList());step.put("text","已核实的字母组合："+expected+"。本题检查字母分组知识，不评分发音。");step.put("question","请用空格或斜线分隔，写出 "+query+" 的字母组合。");step.put("accepted",List.of(expected));}
            default->{boolean single=query.codePointCount(0,query.length())==1;step.put("question",single?"请用“"+query+"”组词或造句，并说说意思。":"请说说“"+query+"”的意思，或用它造一句话。");step.put("requiredText",single?query:"");}
        }
        var lesson=new LinkedHashMap<String,Object>();lesson.put("id",id);lesson.put("title",query+" · "+label(goal));lesson.put("subject","字词练习");lesson.put("minGrade",EducationService.number(profile.get("grade"))==0?0:1);lesson.put("maxGrade",12);lesson.put("minutes",3);lesson.put("source","词条来源资料 · 建立时的题目快照");lesson.put("ownerChild",child);lesson.put("ageStage",stage);lesson.put("wordTarget",target);lesson.put("steps",List.of(step));
        db.update("INSERT IGNORE INTO ai_edu_word_lesson(id,child_id,age_stage,target_key,target_json,snapshot_json) VALUES(?,?,?,?,?,?)",id,child,stage,hash,encode(target),encode(lesson));
        var saved=db.queryForList("SELECT id FROM ai_edu_word_lesson WHERE child_id=? AND age_stage=? AND target_key=?",child,stage,hash);return Map.of("lessonId",saved.getFirst().get("id"),"target",target);
    }
    @Transactional public Object activity(String child,Map<String,Object> body){String stage=authorize(child);String kind=EducationService.text(body,"kind",30),event=EducationService.text(body,"eventId",64);if(!EVENTS.contains(kind))throw new RenException("学习事件无效");
        String requested=Objects.toString(body.get("ageStage"),"current");if(!requested.equals("current")&&!requested.equals(stage))throw new RenException("历史年龄段仅供查看，不记录新的学习行为");
        var target=target(body);String action=kind.equals("LOOKUP")?"DICTIONARY_LOOKUP":kind;db.update("INSERT IGNORE INTO ai_edu_event(id,child_id,kind,item_id,source,actor_id,age_stage,detail_json,event_key) VALUES(?,?,?,?, 'WEB',?,?,?,?)",EducationService.id(),child,action,DictionaryLibrary.clip(target.get("query").toString(),64),SecurityUser.getUserId(),stage,encode(target),event);return Map.of("recorded",true,"masteryChanged",false);
    }
    void deviceLookup(String child,Map<String,Object> entry){String stage=current(child);var target=Map.of("query",entry.get("query"),"language",entry.get("language"),"reading",entry.getOrDefault("selectedReading",0),"readingLabel",Objects.toString(entry.get("pinyin"),""),"goal","meaning","goalLabel","词义与用法");db.update("INSERT INTO ai_edu_event(id,child_id,kind,item_id,source,age_stage,detail_json,event_key) VALUES(?,?,'DICTIONARY_LOOKUP',?,'DEVICE',?,?,?)",EducationService.id(),child,entry.get("query"),stage,encode(target),EducationService.id());}
    public Object activities(String child,String age,int page){Long user=SecurityUser.getUserId();if(user==null||db.queryForList("SELECT c.id FROM ai_monitor_child c JOIN ai_monitor_member m ON m.family_id=c.family_id WHERE c.id=? AND m.user_id=? AND c.state<>'DELETED'",child,user).isEmpty())throw new RenException("无权查看学习资料");String stage="current".equals(age)?new ChildAgeStages(db).current(child):ChildAgeStages.validate(age);if(page<1||page>10000)throw new RenException("页码无效");
        return Map.of("items",db.queryForList("SELECT id,kind,item_id,source,created_at,detail_json FROM ai_edu_event WHERE child_id=? AND age_stage=? AND kind IN ('DICTIONARY_LOOKUP','VIEW_DEMO','AUDIO_STARTED','AUDIO_COMPLETED') ORDER BY created_at DESC,id DESC LIMIT 10 OFFSET ?",child,stage,(page-1)*10),"total",db.queryForObject("SELECT COUNT(*) FROM ai_edu_event WHERE child_id=? AND age_stage=? AND kind IN ('DICTIONARY_LOOKUP','VIEW_DEMO','AUDIO_STARTED','AUDIO_COMPLETED')",Integer.class,child,stage));
    }
}
