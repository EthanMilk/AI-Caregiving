package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import com.fasterxml.jackson.databind.node.*;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;

/** Guardian-authored courses use optimistic drafts and an explicitly reviewed publication. */
@Component @RequiredArgsConstructor
public class EducationCourseLibrary {
    private final JdbcTemplate db;
    private final ObjectMapper json;

    JsonNode parse(Object raw) {
        try { return json.readTree(raw.toString()); }
        catch(Exception e) { throw new RenException("课程资料无法读取"); }
    }
    public JsonNode find(String id) {
        if(!id.matches("course-[a-f0-9]{32}"))return null;
        var rows=db.queryForList("SELECT published_json FROM ai_edu_course WHERE id=? AND published_at IS NOT NULL",id);
        return rows.isEmpty()?null:parse(rows.getFirst().get("published_json"));
    }
    List<Map<String,Object>> available(String child,String stage,int grade) {
        var result=new ArrayList<Map<String,Object>>();
        for(var row:db.queryForList("SELECT published_json FROM ai_edu_course WHERE child_id=? AND age_stage=? AND published_at IS NOT NULL ORDER BY created_at,id",child,stage)) {
            var lesson=parse(row.get("published_json"));
            if(grade>=lesson.path("minGrade").asInt()&&grade<=lesson.path("maxGrade").asInt())result.add(EducationCatalog.summary(lesson));
        }
        return result;
    }
    List<Map<String,Object>> drafts(String child,String stage) {
        return db.queryForList("SELECT id,revision,draft_json,published_at,updated_at FROM ai_edu_course WHERE child_id=? AND age_stage=? ORDER BY updated_at DESC LIMIT 100",child,stage);
    }
    ObjectNode validate(Map<String,Object> body,int grade) {
        var value=json.valueToTree(body);
        if(!value.isObject()||value.toString().length()>60000)throw new RenException("课程内容过长");
        for(String field:List.of("title","unit","knowledgePoint","source"))EducationService.text(body,field,field.equals("source")?300:100);
        if(!Set.of("语文","数学","英语").contains(value.path("subject").asText()))throw new RenException("请选择语文、数学或英语");
        int minutes=value.path("minutes").asInt();
        if(minutes<3||minutes>20)throw new RenException("单节课程预计3—20分钟");
        String semester=value.path("semester").asText("全年");
        if(!Set.of("上","下","全年").contains(semester))throw new RenException("请选择课程学期");
        var steps=value.path("steps");
        if(!steps.isArray()||steps.size()<2||steps.size()>12)throw new RenException("每节课程需要2—12个教学步骤");
        var cleaned=json.createArrayNode();
        for(var step:steps) {
            var target=json.createObjectNode();
            for(String field:List.of("title","text","question","simple","hint","rubric")) {
                String text=step.path(field).asText().strip();
                if(text.isBlank()||text.length()>(field.equals("title")?80:1200))throw new RenException("每步需填写标题、讲解、问题、简化讲解、提示和评分依据");
                target.put(field,text);
            }
            String kind=step.path("kind").asText();
            if(!Set.of("EXACT","OPEN").contains(kind))throw new RenException("题型仅支持明确答案或开放作答");
            var accepted=step.path("accepted");
            if(!accepted.isArray()||accepted.size()>20||kind.equals("EXACT")&&accepted.isEmpty())throw new RenException("明确答案题需要参考答案");
            for(var answer:accepted)if(!answer.isTextual()||answer.asText().isBlank()||answer.asText().length()>300)throw new RenException("请检查参考答案");
            target.put("kind",kind);target.set("accepted",accepted.deepCopy());target.put("requiredText",step.path("requiredText").asText(""));
            cleaned.add(target);
        }
        var course=json.createObjectNode();
        for(String field:List.of("title","unit","knowledgePoint","subject","source"))course.put(field,value.path(field).asText().strip());
        course.put("minGrade",grade);course.put("maxGrade",grade);course.put("semester",semester);
        course.put("minutes",minutes);course.set("steps",cleaned);course.put("schemaVersion",2);
        return course;
    }
    @Transactional Map<String,Object> save(String child,String stage,int grade,Map<String,Object> body) {
        ObjectNode course=validate(body,grade);
        String id=Objects.toString(body.get("id"),"");int revision=1;
        if(id.isEmpty()) {
            id="course-"+EducationService.id();course.put("id",id);course.put("ownerChild",child);course.put("ageStage",stage);
            db.update("INSERT INTO ai_edu_course(id,child_id,age_stage,draft_json) VALUES(?,?,?,?)",id,child,stage,course.toString());
        } else {
            revision=EducationService.number(body.get("revision"));
            course.put("id",id);course.put("ownerChild",child);course.put("ageStage",stage);
            if(db.update("UPDATE ai_edu_course SET draft_json=?,revision=revision+1,updated_at=CURRENT_TIMESTAMP(3) WHERE id=? AND child_id=? AND age_stage=? AND revision=?",course.toString(),id,child,stage,revision)!=1)throw new RenException("课程已被其他成员修改，请刷新后重试");
            revision++;
        }
        return Map.of("id",id,"revision",revision);
    }
    @Transactional void publish(String child,String stage,String id,Map<String,Object> body) {
        if(!EducationService.flag(body.get("reviewed")))throw new RenException("发布前请核对年级、来源、题目和参考答案");
        int revision=EducationService.number(body.get("revision"));
        if(db.update("UPDATE ai_edu_course SET published_json=draft_json,published_at=CURRENT_TIMESTAMP(3),updated_at=CURRENT_TIMESTAMP(3) WHERE id=? AND child_id=? AND age_stage=? AND revision=?",id,child,stage,revision)!=1)throw new RenException("课程版本已变化，请重新预览");
    }
}
