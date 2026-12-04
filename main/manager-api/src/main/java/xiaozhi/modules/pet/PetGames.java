package xiaozhi.modules.pet;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.*;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.education.*;

/** Source-bound games; model planning happens outside the committing transaction. */
@Service @RequiredArgsConstructor
public class PetGames {
    private final PetService pets;
    private final EducationCatalog catalog;
    private final EducationAi ai;
    private final PlatformTransactionManager transactions;
    private final java.util.concurrent.Semaphore planning=new java.util.concurrent.Semaphore(4);

    public Object startWeb(String child,Map<String,Object> b){
        var childRow=pets.child(child,true);var devices=pets.activeDevices(childRow);
        if(devices.isEmpty())throw new RenException("请先为孩子绑定设备");var device=devices.getFirst();
        var input=new LinkedHashMap<String,Object>(b);input.remove("reference");input.put("expectedChildId",child);input.put("mac",device.get("mac_address"));return start(input);
    }
    public Object turnWeb(String child,String game,Map<String,Object>b){
        pets.child(child,true);
        return new TransactionTemplate(transactions).execute(status->{
            pets.require(pets.one("SELECT id FROM ai_monitor_child WHERE id=? FOR UPDATE",child));
            var row=pets.require(pets.one("SELECT * FROM ai_pet_challenge WHERE id=? AND child_id=?",game,child));
            if(!"OPEN".equals(row.get("status")))return Map.of("reply","ANSWERED".equals(row.get("status"))?"本次回答已保存，可以在成长记录查看核对结果，或开始新的知识互动。":"这道互动已暂停，请继续有效的互动或重新开始一个知识游戏。");
            var latest=pets.one("SELECT id FROM ai_pet_challenge WHERE child_id=? AND status='OPEN' ORDER BY created_at DESC LIMIT 1",child);
            if(latest==null||!game.equals(latest.get("id")))throw new RenException("题目已切换，请重新打开");
            var devices=pets.activeDevices(pets.child(child,true));if(devices.isEmpty())throw new RenException("请先绑定设备");var d=devices.getFirst();
            String content=PetService.text(b,"content",1000);
            if(!Set.of("给个提示","讲解这题","退出游戏").contains(content))content="我的答案是"+content;
            return pets.gate(Map.of("mac",d.get("mac_address"),"eventId",PetService.id(),"text",content,"expectedChildId",child,"visibleChallengeId",game),false);
        });
    }
    public Object start(Map<String,Object> b){
        String mac=PetService.text(b,"mac",64),event=PetService.text(b,"eventId",64);
        if(!event.matches("[a-zA-Z0-9_-]{1,64}"))throw new RenException("游戏请求标识无效");
        var gate=pets.gate(Map.of("mac",mac,"active",false),true);
        if(!Boolean.TRUE.equals(gate.get("bound"))||!Boolean.TRUE.equals(gate.get("allowed"))||!Boolean.TRUE.equals(gate.get("gameAllowed")))
            return PetKnowledgeJobs.view(Map.of("status","FAILED","reason","AUTHORIZATION_REQUIRED","retryable",false,"attempts",0));
        String child=gate.get("childId").toString();
        if(b.containsKey("expectedChildId")&&!Objects.equals(child,b.get("expectedChildId")))throw new RenException("孩子的设备绑定已变化，请刷新后重试");
        if(b.containsKey("version")&&!Objects.equals(gate.get("version"),b.get("version")))
            return PetKnowledgeJobs.view(Map.of("status","CANCELLED","reason","CONTEXT_CHANGED","retryable",false,"attempts",0));
        var jobs=new PetKnowledgeJobs(pets.db());
        var prior=jobs.find(child,event);
        if(Boolean.TRUE.equals(b.get("statusOnly"))||prior!=null&&"READY".equals(prior.get("status"))){
            if(prior==null)return PetKnowledgeJobs.view(null);
            if(!Objects.equals(mac,prior.get("device_mac"))||!Objects.equals(gate.get("version"),prior.get("policy_version")))return PetKnowledgeJobs.view(Map.of("status","CANCELLED","reason","CONTEXT_CHANGED","attempts",0));
            var result=new LinkedHashMap<>(PetKnowledgeJobs.view(prior));
            if("READY".equals(prior.get("status"))){
                var row=pets.one("SELECT * FROM ai_pet_challenge WHERE id=? AND child_id=?",prior.get("challenge_id"),child);
                if(row==null||!pets.challengeCurrent(pets.device(Map.of("mac",mac)),row))return PetKnowledgeJobs.view(Map.of("status","CANCELLED","reason","SOURCE_UNAVAILABLE","attempts",prior.get("attempts")));
                var active=pets.one("SELECT id FROM ai_pet_challenge WHERE child_id=? AND status='OPEN' ORDER BY created_at DESC LIMIT 1",child);
                if("OPEN".equals(row.get("status"))&&active!=null&&Objects.equals(row.get("id"),active.get("id")))result.putAll(pets.challengeView(row));
                else result.put("reply","题目已经准备完成，目前未处于进行中。可以查看知识反馈，或重新开始知识游戏。");
            }
            return result;
        }
        String token=b.get("gameToken") instanceof String value?value:null;
        if(token!=null&&(!token.matches("[a-zA-Z0-9_-]{1,64}")||!pets.gameCurrent(child,token)))return PetKnowledgeJobs.view(Map.of("status","CANCELLED","reason","CANCELLED","attempts",0));
        if(token==null)token=pets.beginGame(child,event,null);
        var input=new LinkedHashMap<String,Object>(b);input.put("gameToken",token);
        String feed=b.get("feedId") instanceof String f?f:null;
        if(feed!=null)pets.require(pets.one("SELECT id FROM ai_pet_feed WHERE id=? AND child_id=? AND device_mac=? AND status='COMPLETED'",feed,child,mac));
        var ticket=jobs.claim(child,event,feed,mac,gate.get("version").toString(),token);
        if(!ticket.acquired())return PetKnowledgeJobs.view(ticket.row());
        if(!planning.tryAcquire()){jobs.fail(ticket,new PetKnowledgeJobs.Failure("CAPACITY_BUSY",true,false));return PetKnowledgeJobs.view(jobs.find(child,event));}
        try{
            @SuppressWarnings("unchecked") var planned=(Map<String,Object>)prepare(input,ticket);
            if(!(planned.get("challengeId") instanceof String)||!pets.gameCurrent(child,token)){
                jobs.fail(ticket,new PetKnowledgeJobs.Failure("CANCELLED",false,true));return PetKnowledgeJobs.view(Map.of("status","CANCELLED","reason","CONTEXT_CHANGED","attempts",ticket.row().getOrDefault("attempts",0)));
            }
            var result=new LinkedHashMap<>(planned);result.putAll(PetKnowledgeJobs.view(jobs.find(child,event)));result.putAll(planned);return result;
        }catch(Exception error){jobs.fail(ticket,PetKnowledgeJobs.classify(error));return PetKnowledgeJobs.view(jobs.find(child,event));}
        finally{planning.release();}
    }
    private Object prepare(Map<String,Object> b,PetKnowledgeJobs.Ticket ticket){
        String mac=PetService.text(b,"mac",64),event=PetService.text(b,"eventId",64);
        if(!event.matches("[a-zA-Z0-9_-]{1,64}"))throw new RenException("游戏请求标识无效");
        var gateQuery=new LinkedHashMap<String,Object>(Map.of("mac",mac,"active",false));
        if(b.containsKey("expectedChildId"))gateQuery.put("expectedChildId",b.get("expectedChildId"));
        var before=pets.gate(gateQuery,true);
        if(!Boolean.TRUE.equals(before.get("allowed"))||!Boolean.TRUE.equals(before.get("bound"))||Boolean.TRUE.equals(before.get("educationOnly")))throw new RenException("当前设置暂停了知识游戏，可以直接学习");
        if(b.containsKey("version")&&!Objects.equals(before.get("version"),b.get("version")))throw new RenException("知识上下文已变化，请重新开始");
        String child=before.get("childId").toString();
        if(b.containsKey("expectedChildId")&&!Objects.equals(child,b.get("expectedChildId")))throw new RenException("孩子的设备绑定已变化，请刷新后重试");
        var existing=pets.one("SELECT * FROM ai_pet_challenge WHERE child_id=? AND event_id=?",child,event);
        var p=pets.one("SELECT grade,revision FROM ai_edu_profile WHERE child_id=? AND enabled=1 AND cloud_consent=1",child);
        if(p==null)throw new RenException("请家长先开启学习与模型处理授权");
        if(b.get("feedId") instanceof String feed){
            pets.require(pets.one("SELECT * FROM ai_pet_feed WHERE id=? AND child_id=? AND device_mac=? AND status='COMPLETED'",feed,child,mac));
            var previous=pets.one("SELECT * FROM ai_pet_challenge WHERE feed_id=?",feed);
            if(existing==null&&previous!=null)existing=previous;
        }
        String requestedToken=b.get("gameToken") instanceof String token?token:null;
        if(requestedToken!=null&&!requestedToken.matches("[a-zA-Z0-9_-]{1,64}"))throw new RenException("游戏请求标识无效");
        // Voice registers its turn before returning from the input gate. A
        // cancelled HTTP request must never recreate that cancelled turn.
        if(requestedToken!=null&&!pets.gameCurrent(child,requestedToken))throw new RenException("本次知识互动已取消或切换");
        String turn=requestedToken==null?pets.beginGame(child,event,null):requestedToken;
        int grade=PetService.number(p.get("grade"));JsonNode step;String lesson;
        if(existing!=null){
            if(PetService.number(existing.get("grade"))!=grade)throw new RenException("年级设置已变化，请重新选择知识点开始互动");
            lesson=existing.get("lesson_id").toString();
            if(!"conversation".equals(lesson))course(child,mac,lesson,grade);
            try{step=new ObjectMapper().readTree(existing.get("step_json").toString());}
            catch(Exception e){throw new RenException("互动题目暂不可用");}
            pets.requireGameReplay(lesson,step);
        }else if(!(b.get("feedId") instanceof String)&&b.get("reference") instanceof String reference&&!reference.isBlank()){
            if(!b.containsKey("version"))throw new RenException("知识来源需要有效的设置版本");
            if(reference.length()>1800)throw new RenException("知识内容过长，请选一个小知识点");
            try{
                var c=pets.device(Map.of("mac",mac));
                int age=xiaozhi.modules.monitor.MonitorPolicy.age(java.time.LocalDate.parse(c.get("birth_date").toString()),java.time.LocalDate.now(java.time.ZoneId.of("Asia/Shanghai")));
                checkContext(before,child,mac,p.get("revision"),turn);
                var approval=ai.reviewChildContent(age,"OUTPUT",reference,List.of(),before.get("blockedTopics"));
                if("CLARIFY".equals(approval.decision()))throw new RenException("知识内容需要进一步明确，请换个知识点");
                if(!"ALLOW".equals(approval.decision()))throw new RenException("这个内容不适合当前知识互动");
                checkContext(before,child,mac,p.get("revision"),turn);
                step=pets.conversationGameStep(ai.knowledgeGame(grade,reference));lesson="conversation";
            }catch(RenException e){throw e;}catch(Exception e){throw new RenException("这次知识题暂时无法核对，可以直接学习或稍后重试");}
        }else{
            String stage=xiaozhi.modules.monitor.ChildAgeStages.current(pets.device(Map.of("mac",mac)));
            var run=pets.one("SELECT lesson_id,cursor_index FROM ai_edu_run WHERE child_id=? AND grade=? AND age_stage=? ORDER BY updated_at DESC,id DESC LIMIT 1",child,grade,stage);
            var selected=planStatic(child,mac,grade,b,run);
            lesson=selected.lesson();step=selected.step();
        }
        try{
            checkContext(before,child,mac,p.get("revision"),turn);
            var c=pets.device(Map.of("mac",mac));
            int age=xiaozhi.modules.monitor.MonitorPolicy.age(java.time.LocalDate.parse(c.get("birth_date").toString()),java.time.LocalDate.now(java.time.ZoneId.of("Asia/Shanghai")));
            var safe=ai.reviewChildContent(age,"OUTPUT",step.toString(),List.of(),before.get("blockedTopics"));
            if("CLARIFY".equals(safe.decision()))throw new RenException("知识内容需要进一步明确，请换个知识点");
            if(!"ALLOW".equals(safe.decision()))throw new RenException("这个小挑战不适合当前设置，可以换个知识点");
        }catch(RenException e){throw e;}catch(Exception e){throw new RenException("这次题目暂时无法核对，请稍后重试");}
        final JsonNode planned=step;final String selectedLesson=lesson;
        return new TransactionTemplate(transactions).execute(status->{
            pets.require(pets.one("SELECT id FROM ai_monitor_child WHERE id=? FOR UPDATE",child));
            if(!pets.gameCurrent(child,turn)||!new PetKnowledgeJobs(pets.db()).owns(ticket))throw new RenException("本次知识互动已取消或切换");
            var after=pets.gate(gateQuery,true);
            var education=pets.one("SELECT revision,enabled,cloud_consent FROM ai_edu_profile WHERE child_id=? FOR UPDATE",child);
            if(!Boolean.TRUE.equals(after.get("allowed"))||!Objects.equals(child,after.get("childId"))||!Objects.equals(before.get("version"),after.get("version"))||education==null||!PetService.yes(education.get("enabled"))||!PetService.yes(education.get("cloud_consent"))||!Objects.equals(p.get("revision"),education.get("revision")))throw new RenException("设置已变化，请重新开始知识互动");
            if(!"conversation".equals(selectedLesson))course(child,mac,selectedLesson,grade);
            var duplicate=pets.one("SELECT * FROM ai_pet_challenge WHERE child_id=? AND event_id=?",child,event);
            if(duplicate!=null)return commitView(duplicate,ticket);
            String feed=b.get("feedId") instanceof String f?f:null,key=PetService.id();
            if(feed!=null){
                var row=pets.require(pets.one("SELECT * FROM ai_pet_feed WHERE id=? AND child_id=? AND device_mac=? AND status='COMPLETED'",feed,child,mac));
                var challenge=pets.one("SELECT * FROM ai_pet_challenge WHERE feed_id=?",feed);
                if(challenge!=null){
                    return commitView(challenge,ticket);
                }else pets.db().update("INSERT INTO ai_pet_challenge(id,child_id,feed_id,lesson_id,step_json,grade,event_id) VALUES(?,?,?,?,?,?,?)",key,child,feed,selectedLesson,pets.encode(planned),grade,event);
            }else pets.db().update("INSERT INTO ai_pet_challenge(id,child_id,feed_id,lesson_id,step_json,grade,event_id) VALUES(?,?,NULL,?,?,?,?)",key,child,selectedLesson,pets.encode(planned),grade,event);
            pets.db().update("UPDATE ai_pet_challenge SET status='PAUSED' WHERE child_id=? AND status='OPEN' AND id<>?",child,key);
            return commitView(pets.require(pets.one("SELECT * FROM ai_pet_challenge WHERE id=?",key)),ticket);
        });
    }
    private Map<String,Object> commitView(Map<String,Object> challenge,PetKnowledgeJobs.Ticket ticket){var result=pets.challengeView(challenge);if(!new PetKnowledgeJobs(pets.db()).ready(ticket,challenge.get("id").toString()))throw new RenException("本次知识互动已取消或切换");return result;}
    private void checkContext(Map<String,Object> before,String child,String mac,Object revision,String turn){
        if(!pets.gameCurrent(child,turn))throw new RenException("本次知识互动已取消或切换");
        var now=pets.gate(Map.of("mac",mac,"expectedChildId",child,"active",false),true);
        var profile=pets.one("SELECT revision,enabled,cloud_consent FROM ai_edu_profile WHERE child_id=?",child);
        if(!Boolean.TRUE.equals(now.get("allowed"))||!Boolean.TRUE.equals(now.get("gameAllowed"))||!Objects.equals(child,now.get("childId"))||!Objects.equals(before.get("version"),now.get("version"))||profile==null||!PetService.yes(profile.get("enabled"))||!PetService.yes(profile.get("cloud_consent"))||!Objects.equals(revision,profile.get("revision")))throw new RenException("设置已变化，请重新开始知识互动");
    }
    record StaticPlan(String lesson,JsonNode step) {}
    StaticPlan planStatic(String child,String mac,int grade,Map<String,Object> b,Map<String,Object> run){
        String lesson=b.get("lessonId") instanceof String value?value:run==null?catalog.lessons(grade).getFirst().get("id").toString():run.get("lesson_id").toString();
        var course=course(child,mac,lesson,grade);var steps=course.path("steps");
        if(!steps.isArray()||steps.isEmpty())throw new RenException("这次没有完整的知识题，可以直接继续学习");
        int index=b.containsKey("stepIndex")?PetService.number(b.get("stepIndex")):
            b.get("feedId") instanceof String?pets.db().queryForObject("SELECT COUNT(*) FROM ai_pet_challenge WHERE child_id=? AND lesson_id=?",Integer.class,child,lesson)%steps.size():
            run!=null&&lesson.equals(run.get("lesson_id"))?Math.min(PetService.number(run.get("cursor_index")),steps.size()-1):0;
        if(index<0||index>=steps.size())throw new RenException("知识步骤已变化，请重新选择");
        try{return new StaticPlan(lesson,pets.staticGameStep(lesson,course,index));}
        catch(PetGamePresentations.Unavailable unavailable){
            // A historic course remains a learning record, even when it has no
            // reviewed standalone game. Only a generic new game may pick a
            // different reviewed source, including a completed feed with no
            // explicit topic. Explicit lessons and steps keep their source.
            if(b.containsKey("lessonId")||b.containsKey("stepIndex"))throw unavailable;
            for(var summary:catalog.lessons(grade)){
                String candidate=summary.get("id").toString();if(candidate.equals(lesson))continue;
                var alternative=course(child,mac,candidate,grade);
                var alternativeSteps=alternative.path("steps");
                if(!alternativeSteps.isArray()||alternativeSteps.isEmpty())continue;
                int alternativeIndex=b.get("feedId") instanceof String?
                    pets.db().queryForObject("SELECT COUNT(*) FROM ai_pet_challenge WHERE child_id=? AND lesson_id=?",Integer.class,child,candidate)%alternativeSteps.size():0;
                try{return new StaticPlan(candidate,pets.staticGameStep(candidate,alternative,alternativeIndex));}
                catch(PetGamePresentations.Unavailable unsupported){/* Try the next reviewed course. */}
            }
            throw unavailable;
        }
    }
    private JsonNode course(String child,String mac,String lesson,int grade){
        catalog.suitable(lesson,grade);var course=catalog.lesson(lesson);
        if(course.has("ownerChild")&&(!child.equals(course.path("ownerChild").asText())||!xiaozhi.modules.monitor.ChildAgeStages.current(pets.device(Map.of("mac",mac))).equals(course.path("ageStage").asText())))throw new RenException("这份知识课程不属于当前孩子与年龄段");
        return course;
    }
}
