package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.*;
import java.sql.Timestamp;
import java.time.*;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import xiaozhi.common.exception.RenException;

/** Descriptive learning evidence; completed work and assessed knowledge are distinct measures. */
@Component @RequiredArgsConstructor
public class EducationReports {
    private final JdbcTemplate db;
    private final ObjectMapper json;
    private final EducationCatalog catalog;
    JsonNode lesson(Map<String,Object> row){try{return row.get("lesson_snapshot")==null?catalog.lesson(row.get("lesson_id").toString()):json.readTree(row.get("lesson_snapshot").toString());}catch(Exception e){return json.createObjectNode().put("title",row.get("lesson_id").toString());}}
    public Map<String,Object> report(String child,String stage,int days,String subject) {
        if(!Set.of(1,7,30).contains(days)||!Set.of("","语文","数学","英语").contains(subject))throw new RenException("请选择日、周或月及学科");
        var start=Timestamp.from(LocalDate.now(EducationLearningFlow.ZONE).minusDays(days-1).atStartOfDay(EducationLearningFlow.ZONE).toInstant());
        var runs=db.queryForList("SELECT * FROM ai_edu_run WHERE child_id=? AND age_stage=? AND created_at>=? ORDER BY created_at DESC,id DESC LIMIT 10001",child,stage,start);
        if(runs.size()>10000)throw new RenException("记录较多，请缩小日期范围");
        var byRun=new HashMap<String,List<Map<String,Object>>>();
        for(var row:db.queryForList("SELECT a.run_id,a.content,a.ai_status,a.ai_score,a.human_score,a.step_index,a.created_at FROM ai_edu_answer a JOIN ai_edu_run r ON r.id=a.run_id WHERE r.child_id=? AND r.age_stage=? AND r.created_at>=? ORDER BY a.step_index",child,stage,start))byRun.computeIfAbsent(row.get("run_id").toString(),key->new ArrayList<>()).add(row);
        var helpCounts=new HashMap<String,Integer>();
        for(var row:db.queryForList("SELECT e.run_id,COUNT(*) AS total FROM ai_edu_teaching_event e JOIN ai_edu_run r ON r.id=e.run_id WHERE r.child_id=? AND r.age_stage=? AND r.created_at>=? GROUP BY e.run_id",child,stage,start))helpCounts.put(row.get("run_id").toString(),EducationService.number(row.get("total")));
        var evidence=new ArrayList<Map<String,Object>>();var points=new LinkedHashMap<String,Map<String,Object>>();
        var daily=new TreeMap<String,Map<String,Object>>();
        int completed=0,mastered=0,needsPractice=0,pending=0,answered=0,helps=0,reviewCompleted=0;
        for(var run:runs) {
            var course=lesson(run);if(!subject.isEmpty()&&!subject.equals(course.path("subject").asText()))continue;
            var answers=byRun.getOrDefault(run.get("id").toString(),List.of());
            int score=100;boolean waiting=answers.size()!=course.path("steps").size();
            for(var answer:answers){Object value=answer.get("human_score");if(value==null&&"DONE".equals(answer.get("ai_status")))value=answer.get("ai_score");if(value==null)waiting=true;else score=Math.min(score,EducationService.number(value));}
            int help=helpCounts.getOrDefault(run.get("id").toString(),0);helps+=help;answered+=answers.size();
            boolean done="COMPLETED".equals(run.get("status"));
            String state=!done?"IN_PROGRESS":waiting?"WAITING":score>=80?"MASTERED":"NEEDS_PRACTICE";
            if(done)completed++;if("MASTERED".equals(state))mastered++;if("NEEDS_PRACTICE".equals(state))needsPractice++;if(done&&waiting)pending++;
            if(done&&"REVIEW".equals(run.get("purpose")))reviewCompleted++;
            var row=new LinkedHashMap<String,Object>();row.put("runId",run.get("id"));row.put("lessonId",run.get("lesson_id"));row.put("title",course.path("title").asText());
            row.put("subject",course.path("subject").asText());row.put("knowledgePoint",course.path("knowledgePoint").asText(course.path("title").asText()));
            row.put("grade",run.get("grade"));row.put("purpose",run.get("purpose"));row.put("status",state);row.put("score",waiting?null:score);
            row.put("answered",answers.size());row.put("helpCount",help);row.put("createdAt",run.get("created_at"));row.put("completedAt",run.get("completed_at"));evidence.add(row);
            String key=course.path("subject").asText()+"|"+row.get("knowledgePoint");points.putIfAbsent(key,row);
            String day=run.get("created_at").toString().substring(0,10);
            var d=daily.computeIfAbsent(day,k->new LinkedHashMap<>(Map.of("day",k,"completed",0,"answered",0)));
            d.put("completed",EducationService.number(d.get("completed"))+(done?1:0));d.put("answered",EducationService.number(d.get("answered"))+answers.size());
        }
        var result=new LinkedHashMap<String,Object>();result.put("days",days);result.put("ageStage",stage);result.put("subject",subject);
        result.put("summary",Map.of("completedLessons",completed,"masteredRuns",mastered,"needsPractice",needsPractice,"pendingAssessment",pending,"answeredQuestions",answered,"helpCount",helps,"completedReviews",reviewCompleted));
        result.put("knowledge",new ArrayList<>(points.values()));result.put("daily",new ArrayList<>(daily.values()));result.put("records",evidence);
        result.put("nextStep",needsPractice>0?"先复习最近未掌握的知识点，遇到困难可请求拆步骤。":pending>0?"部分作答等待评分或复核，确认后自动更新复习安排。":"按今日任务继续学习，并完成到期复习。");
        result.put("notice","统计基于保留期限内的作答；已完成与已掌握分别计算，不推断实际注意力或发音水平。");return result;
    }
}
