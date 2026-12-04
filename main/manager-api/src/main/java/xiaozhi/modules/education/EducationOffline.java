package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.sql.Timestamp;
import java.time.*;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.device.service.DeviceAuthService;
import xiaozhi.modules.monitor.ChildAgeStages;
import xiaozhi.modules.security.user.SecurityUser;

/** Small licensed text packs. Offline views never fabricate cloud scores or overwrite bookmarks. */
@Service
@RequiredArgsConstructor
public class EducationOffline {
    private final EducationService education;
    private final EducationCatalog catalog;
    private final JdbcTemplate db;
    private final ObjectMapper json;
    private Map<String,Object> profile(String child){
        var c=education.child(child,true);
        var current=db.queryForList("SELECT * FROM ai_monitor_child WHERE id=? AND state<>'DELETED' FOR UPDATE",child);
        if(current.isEmpty())throw new RenException("孩子档案已更新，请重新打开");c.putAll(current.getFirst());
        var rows=db.queryForList("SELECT * FROM ai_edu_profile WHERE child_id=? FOR UPDATE",child);
        if(rows.isEmpty())throw new RenException("学习设置已清除，请重新确认设置");var p=rows.getFirst();
        if(!EducationService.flag(p.get("enabled"))||!EducationService.flag(p.get("cloud_consent")))throw new RenException("请先确认并开启学习");
        var out=new LinkedHashMap<String,Object>(p);out.put("stage",ChildAgeStages.current(c));return out;
    }
    private List<Object> lessons(int grade){
        return catalog.lessons(grade).stream().filter(l->(l.get("id").toString().startsWith("graded-")||l.get("id").toString().startsWith("unit-")))
            .map(l->(Object)catalog.lesson(l.get("id").toString())).toList();
    }
    private String revision(int grade,Object lessons,Object books){
        try{return DeviceAuthService.sha256(json.writer().with(com.fasterxml.jackson.databind.SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS).writeValueAsString(Map.of("schema",1,"grade",grade,"lessons",lessons,"books",books)));}
        catch(Exception error){throw new RenException("离线内容暂不可用");}
    }
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public Object pack(String child){
        education.child(child,true);education.lockLearningChild(child);
        var p=profile(child);int grade=EducationService.number(p.get("grade"));
        var lessons=lessons(grade);var books=catalog.books(grade,"").stream().map(b->catalog.book(b.get("id").toString())).toList();
        String hash=revision(grade,lessons,books);
        var items=new LinkedHashMap<String,Integer>();
        for(Object value:lessons){var lesson=(com.fasterxml.jackson.databind.JsonNode)value;items.put("LESSON:"+lesson.path("id").asText(),lesson.path("steps").size());}
        for(var book:books)items.put("BOOK:"+book.path("id").asText(),book.path("paragraphs").size());
        String encoded;
        try{encoded=json.writeValueAsString(items);}catch(Exception error){throw new RenException("离线目录暂不可用");}
        long syncDays=Math.min(7,Math.max(1,EducationService.number(p.get("retention_days"))))+1L;
        db.update("DELETE FROM ai_edu_offline_pack WHERE child_id=? AND user_id=? AND expires_at<CURRENT_TIMESTAMP(3)",child,SecurityUser.getUserId());
        db.update("""
            INSERT INTO ai_edu_offline_pack(id,child_id,user_id,age_stage,grade,revision,items_json,expires_at)
            VALUES(?,?,?,?,?,?,?,?) ON DUPLICATE KEY UPDATE expires_at=VALUES(expires_at),updated_at=CURRENT_TIMESTAMP(3)
            """,EducationService.id(),child,SecurityUser.getUserId(),p.get("stage"),grade,hash,encoded,Timestamp.from(Instant.now().plus(Duration.ofDays(syncDays))));
        var grant=db.queryForList("SELECT id FROM ai_edu_offline_pack WHERE child_id=? AND user_id=? AND age_stage=? AND grade=? AND revision=? FOR UPDATE",child,SecurityUser.getUserId(),p.get("stage"),grade,hash).getFirst().get("id");
        var retained=db.queryForList("SELECT id FROM ai_edu_offline_pack WHERE child_id=? AND user_id=? ORDER BY updated_at DESC,id DESC FOR UPDATE",child,SecurityUser.getUserId());
        int keep=retained.size();
        for(int i=retained.size()-1;i>=0&&keep>16;i--)if(!Objects.equals(retained.get(i).get("id"),grant)){db.update("DELETE FROM ai_edu_offline_pack WHERE id=?",retained.get(i).get("id"));keep--;}
        var result=new LinkedHashMap<String,Object>();
        result.put("schema",1);result.put("scope",DeviceAuthService.sha256(SecurityUser.getUserId()+":"+child));
        result.put("childId",child);result.put("grade",grade);result.put("ageStage",p.get("stage"));result.put("revision",hash);
        result.put("grant",grant);
        result.put("expiresAt",System.currentTimeMillis()+86400000L);result.put("lessons",lessons);result.put("books",books);
        result.put("notice","仅保存本项目原创及公版文字，不包含私有阅读资料、聊天和模型。文字可离线阅读，联网后可同步浏览记录；不生成离线AI评分，不改变云端书签。24小时后需重新联网获取。");
        try{if(json.writeValueAsBytes(result).length>131072)throw new RenException("离线学习包超过大小限制");}
        catch(com.fasterxml.jackson.core.JsonProcessingException error){throw new RenException("离线内容暂不可用");}
        return result;
    }
    @Transactional(isolation=org.springframework.transaction.annotation.Isolation.READ_COMMITTED) public Object sync(String child,Map<String,Object>body){
        education.child(child,true);education.lockLearningChild(child);var p=profile(child);
        var grants=db.queryForList("SELECT age_stage,revision,items_json FROM ai_edu_offline_pack WHERE id=? AND child_id=? AND user_id=? AND expires_at>CURRENT_TIMESTAMP(3) FOR UPDATE",Objects.toString(body.get("grant"),""),child,SecurityUser.getUserId());
        if(grants.isEmpty()||!Objects.equals(body.get("scope"),DeviceAuthService.sha256(SecurityUser.getUserId()+":"+child))
            ||!Objects.equals(body.get("revision"),grants.getFirst().get("revision"))||!Objects.equals(body.get("ageStage"),grants.getFirst().get("age_stage")))throw new RenException("离线学习包已过期、被清除或属于旧版，请先处理本机记录，再重新保存学习包");
        Map<String,Integer> items;
        try{items=json.readValue(grants.getFirst().get("items_json").toString(),new com.fasterxml.jackson.core.type.TypeReference<Map<String,Integer>>(){});}
        catch(Exception error){throw new RenException("离线目录暂不可用，请重新保存");}
        if(!(body.get("events") instanceof List<?> events)||events.size()>100)throw new RenException("离线记录数量无效");
        var accepted=new ArrayList<String>();
        for(Object raw:events){
            if(!(raw instanceof Map<?,?> event))throw new RenException("离线记录无效");
            String id=Objects.toString(event.get("id"),""),kind=Objects.toString(event.get("kind"),""),item=Objects.toString(event.get("item"),"");
            if(!id.matches("[a-zA-Z0-9_-]{16,64}")||!(event.get("index") instanceof Number n)||n.doubleValue()!=n.intValue())throw new RenException("离线进度无效");
            int index=n.intValue();Integer count=items.get(kind+":"+item);
            if(count==null)throw new RenException("离线记录不属于已保存的学习包");
            if(index<0||index>=count)throw new RenException("离线进度超出内容范围");
            var existing=db.queryForList("SELECT age_stage,kind,item_id,item_index FROM ai_edu_offline_view WHERE child_id=? AND event_id=? FOR UPDATE",child,id);
            if(!existing.isEmpty()){
                var row=existing.getFirst();
                if(!Objects.equals(row.get("age_stage"),grants.getFirst().get("age_stage"))||!Objects.equals(row.get("kind"),kind)
                    ||!Objects.equals(row.get("item_id"),item)||EducationService.number(row.get("item_index"))!=index)throw new RenException("离线记录标识已用于其他内容，请检查本机记录");
            }
            db.update("INSERT IGNORE INTO ai_edu_offline_view(child_id,event_id,age_stage,kind,item_id,item_index) VALUES(?,?,?,?,?,?)",child,id,grants.getFirst().get("age_stage"),kind,item,index);accepted.add(id);
        }
        return Map.of("accepted",accepted);
    }
}
