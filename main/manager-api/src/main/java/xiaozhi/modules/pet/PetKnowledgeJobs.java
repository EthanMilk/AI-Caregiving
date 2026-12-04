package xiaozhi.modules.pet;

import java.util.*;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.common.exception.RenException;

/** Idempotent preparation leases. Never stores a conversation or a model prompt. */
final class PetKnowledgeJobs {
    private final JdbcTemplate db;
    PetKnowledgeJobs(JdbcTemplate db){this.db=db;}
    record Ticket(String child,String event,String lease,Map<String,Object> row,boolean acquired){}
    record Failure(String reason,boolean retryable,boolean cancelled){}
    Map<String,Object> find(String child,String event){var rows=db.queryForList("SELECT * FROM ai_pet_knowledge_job WHERE child_id=? AND event_id=?",child,event);return rows.isEmpty()?null:rows.getFirst();}
    Map<String,Object> byFeed(String child,String feed){var rows=db.queryForList("SELECT * FROM ai_pet_knowledge_job WHERE child_id=? AND feed_id=?",child,feed);return rows.isEmpty()?null:rows.getFirst();}
    Ticket claim(String child,String event,String feed,String mac,String version,String turn){
        db.update("INSERT IGNORE INTO ai_pet_knowledge_job(id,child_id,event_id,feed_id,device_mac,policy_version,game_token) VALUES(?,?,?,?,?,?,?)",PetService.id(),child,event,feed,mac,version,turn);
        var row=find(child,event);
        if(row==null||!Objects.equals(mac,row.get("device_mac"))||!Objects.equals(version,row.get("policy_version"))||!Objects.equals(feed,row.get("feed_id")))
            return new Ticket(child,event,"",Map.of("status","CANCELLED","reason","CONTEXT_CHANGED","attempts",0,"retryable",false),false);
        String lease=PetService.id();
        int changed=db.update("UPDATE ai_pet_knowledge_job SET status='PREPARING',reason='PREPARING',retryable=0,attempts=attempts+1,lease_id=?,game_token=?,updated_at=CURRENT_TIMESTAMP(3) WHERE child_id=? AND event_id=? AND attempts<2 AND ((status='FAILED' AND retryable=1) OR (status='PREPARING' AND (lease_id IS NULL OR updated_at<TIMESTAMPADD(SECOND,-100,CURRENT_TIMESTAMP(3)))))",lease,turn,child,event);
        return new Ticket(child,event,lease,find(child,event),changed==1);
    }
    boolean ready(Ticket ticket,String challenge){return db.update("UPDATE ai_pet_knowledge_job SET status='READY',reason='READY',retryable=0,lease_id=NULL,challenge_id=?,updated_at=CURRENT_TIMESTAMP(3) WHERE child_id=? AND event_id=? AND lease_id=? AND status='PREPARING'",challenge,ticket.child(),ticket.event(),ticket.lease())==1;}
    boolean owns(Ticket ticket){return !db.queryForList("SELECT id FROM ai_pet_knowledge_job WHERE child_id=? AND event_id=? AND lease_id=? AND status='PREPARING' FOR UPDATE",ticket.child(),ticket.event(),ticket.lease()).isEmpty();}
    void fail(Ticket ticket,Failure failure){db.update("UPDATE ai_pet_knowledge_job SET status=?,reason=?,retryable=IF(attempts<2,?,0),lease_id=NULL,updated_at=CURRENT_TIMESTAMP(3) WHERE child_id=? AND event_id=? AND lease_id=? AND status='PREPARING'",failure.cancelled()?"CANCELLED":"FAILED",failure.reason(),failure.retryable()?1:0,ticket.child(),ticket.event(),ticket.lease());}
    void cancel(String child,String event,String token){
        if(token==null)return;
        db.update("UPDATE ai_pet_knowledge_job SET status='CANCELLED',reason='CANCELLED',retryable=0,lease_id=NULL,updated_at=CURRENT_TIMESTAMP(3) WHERE child_id=? AND event_id=? AND game_token=? AND status IN ('PREPARING','FAILED')",child,event,token);
    }
    void cancelChild(String child){db.update("UPDATE ai_pet_knowledge_job SET status='CANCELLED',reason='CANCELLED',retryable=0,lease_id=NULL,updated_at=CURRENT_TIMESTAMP(3) WHERE child_id=? AND status IN ('PREPARING','FAILED')",child);}
    static Failure classify(Exception error){
        if(error instanceof PetGamePresentations.Unavailable)return new Failure("SOURCE_UNAVAILABLE",false,false);
        if(!(error instanceof RenException e))return new Failure("PREPARATION_UNAVAILABLE",true,false);
        return switch(e.getMsg()){
            case "知识游戏准备中，请稍后再试"->new Failure("CAPACITY_BUSY",true,false);
            case "本次知识互动已取消或切换"->new Failure("CANCELLED",false,true);
            case "这个内容不适合当前知识互动","这个小挑战不适合当前设置，可以换个知识点"->new Failure("SAFETY_REJECTED",false,false);
            case "知识内容需要进一步明确，请换个知识点"->new Failure("SOURCE_UNCLEAR",false,false);
            case "当前设置暂停了知识游戏，可以直接学习","请家长先开启学习与模型处理授权"->new Failure("AUTHORIZATION_REQUIRED",false,false);
            case "知识上下文已变化，请重新开始","设置已变化，请重新开始知识互动","孩子的设备绑定已变化，请刷新后重试","年级设置已变化，请重新选择知识点开始互动"->new Failure("CONTEXT_CHANGED",false,true);
            case "这次知识题暂时无法核对，可以直接学习或稍后重试"->new Failure("PLANNING_UNAVAILABLE",true,false);
            case "这次题目暂时无法核对，请稍后重试"->new Failure("REVIEW_UNAVAILABLE",true,false);
            case "这次没有完整的知识题，可以直接继续学习","知识步骤已变化，请重新选择","这份知识课程不属于当前孩子与年龄段","互动题目暂不可用"->new Failure("SOURCE_UNAVAILABLE",false,false);
            default->new Failure("INVALID_REQUEST",false,false);
        };
    }
    static Map<String,Object> view(Map<String,Object> row){
        if(row==null)return Map.of("knowledgeState","NOT_REQUESTED","knowledgeReason","NOT_REQUESTED","knowledgeRetryable",false,"knowledgeAttempt",0,"reply","还没有这份知识准备记录，可以开始新的知识游戏。");
        String state=Objects.toString(row.get("status"),"FAILED"),reason=Objects.toString(row.get("reason"),"INVALID_REQUEST");
        boolean retry=PetService.yes(row.get("retryable"))&&PetService.number(row.get("attempts"))<2&&"FAILED".equals(state);
        var out=new LinkedHashMap<String,Object>();out.put("knowledgeState",state);out.put("knowledgeReason",reason);out.put("knowledgeRetryable",retry);out.put("knowledgeAttempt",PetService.number(row.get("attempts")));
        if(row.get("challenge_id")!=null)out.put("knowledgeChallengeId",row.get("challenge_id"));
        out.put("reply",switch(state){
            case "PREPARING"->"知识题仍在准备，可以继续聊天，稍后说查看知识准备。";
            case "CANCELLED"->"本次知识准备已取消，新的请求不会被旧题覆盖。可以另开一个知识游戏。";
            case "READY"->"";
            default->switch(reason){
                case "SAFETY_REJECTED"->"这次题目没有通过当前安全限制，已停止准备。可以换个适龄知识点。";
                case "AUTHORIZATION_REQUIRED"->"投喂结果已保留，知识互动需要家长开启学习与模型处理授权。";
                case "SOURCE_UNAVAILABLE"->"当前没有可用的适龄知识题来源，可以直接学习或选择其他知识点。";
                case "SOURCE_UNCLEAR"->"当前知识内容需要进一步明确，已停止准备。可以选择更具体的适龄知识点。";
                case "CAPACITY_BUSY"->"知识准备当前繁忙。"+(retry?"可以说重试知识题。":"本次已达到重试上限，可以另开一个知识游戏。");
                case "PLANNING_UNAVAILABLE","REVIEW_UNAVAILABLE","PREPARATION_UNAVAILABLE"->"这次知识准备服务未完成。"+(retry?"可以说重试知识题。":"本次已达到重试上限，可以另开一个知识游戏。");
                default->"这次知识请求无法继续，请重新选择知识点。";
            };
        });return out;
    }
}
