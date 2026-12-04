package xiaozhi.modules.monitor;

import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import xiaozhi.common.exception.RenException;

/** Groups only authorized child dialogue signals. The existing safety pipeline is independent. */
@Component
@RequiredArgsConstructor
class MonitorAttention {
    private static final Pattern CONTEXT = Pattern.compile("[“”「」『』\"]|故事|小说|电影|游戏|台词|歌词|假如|如果|比如|例如|开玩笑|(?:他|她|同学|朋友|角色)(?:说|觉得|最近|总是)");
    private static final Pattern NEGATION = Pattern.compile("(?:没有|没|不再|并不|不是|不)(?:觉得|感到|怎么|那么|这么|太|很|特别|会){0,3}(?:难过|伤心|害怕|焦虑|担心|烦|想哭|睡不着|学不会|听不懂|做不出来|需要帮助)");
    private static final Pattern DURATION = Pattern.compile("最近|总是|一直|经常|反复|连续|好几天|好多天|每天|这几天|好几次|试了(?:很多|好几)次|每次");
    private static final Pattern FIRST_PERSON = Pattern.compile("我|自己");
    private static final Pattern EMOTION = Pattern.compile("难过|伤心|害怕|焦虑|压力很大|想哭|睡不着|很烦|不想上学");
    private static final Pattern STUDY = Pattern.compile("学不会|没学会|听不懂|看不懂|做不出来|不会做|答不出来|做(?:了|错了).{0,8}(?:好几次|很多次)");
    private static final Pattern SUBJECT = Pattern.compile("学习|作业|题|课|数学|语文|英语|单词|拼读|读书|考试|学不会");
    private static final Pattern HELP = Pattern.compile("(?:我(?:想|需要|希望)|能不能|可以|请|帮我).{0,10}(?:找|告诉|联系|请|让|跟|和)(?:家长|爸妈|爸爸|妈妈|老师|大人|监护人).{0,14}(?:帮(?:帮)?我|求助|商量|聊聊)|帮我(?:联系|告诉)(?:家长|爸妈|爸爸|妈妈|老师|大人|监护人)");
    private static final Set<String> STATES = Set.of("OPEN", "OBSERVING", "RESOLVED");
    private final JdbcTemplate db;

    record Signal(String category, boolean explicit) { }

    static Signal classify(String content, String risk) {
        if (!Set.of("NONE", "ATTENTION").contains(risk) || CONTEXT.matcher(content).find() || NEGATION.matcher(content).find()) return null;
        if (HELP.matcher(content).find()) return new Signal("HELP", true);
        if (!FIRST_PERSON.matcher(content).find()) return null;
        boolean persistent = DURATION.matcher(content).find();
        if (SUBJECT.matcher(content).find() && STUDY.matcher(content).find())
            return persistent ? new Signal("LEARNING", true) : null;
        if (EMOTION.matcher(content).find()) return new Signal("EMOTION", persistent);
        return null;
    }

    void record(Map<String,Object> child, String stage, String eventId, Signal signal) {
        String childId = child.get("id").toString();
        Object recipient = child.get("safety_contact_id");
        if (recipient == null) return;
        LocalDate day = LocalDate.now(ChildAgeStages.ZONE);
        db.update("""
            INSERT INTO ai_monitor_attention(id,child_id,recipient_id,age_stage,category,signal_day)
            SELECT ?,?,?,?,?,? FROM ai_monitor_member
            WHERE family_id=? AND user_id=? AND role IN ('OWNER','GUARDIAN')
            ON DUPLICATE KEY UPDATE id=ai_monitor_attention.id
            """, MonitorService.id(),childId,recipient,stage,signal.category(),day,child.get("family_id"),recipient);
        db.update("""
            INSERT INTO ai_monitor_attention_signal(attention_id,event_id,explicit_signal)
            SELECT a.id,?,? FROM ai_monitor_attention a
            JOIN ai_monitor_member m ON m.family_id=? AND m.user_id=a.recipient_id AND m.role IN ('OWNER','GUARDIAN')
            WHERE a.child_id=? AND a.recipient_id=? AND a.age_stage=? AND a.category=? AND a.signal_day=?
            """, eventId,signal.explicit(),child.get("family_id"),childId,recipient,stage,signal.category(),day);
    }

    List<Map<String,Object>> list(String childId, long user, String stage) {
        return db.queryForList(summary(ChildAgeStages.where("a",stage)) +
            " ORDER BY last_seen_at DESC,a.id DESC", childId,user);
    }

    int pending(String childId, long user, String stage) {
        Integer total = db.queryForObject("SELECT COUNT(*) FROM (" + summary(ChildAgeStages.where("a",stage)
            + " AND a.status<>'RESOLVED'") + ") pending", Integer.class, childId,user);
        return total == null ? 0 : total;
    }

    void update(String childId, String id, long user, String status, String expected) {
        if (!STATES.contains(status) || !STATES.contains(expected)) throw new RenException("提醒状态无效");
        if (db.queryForList(summary(" AND a.id=?"),childId,user,id).isEmpty())
            throw new RenException("提醒不存在或无权访问");
        if (db.update("""
            UPDATE ai_monitor_attention a JOIN ai_monitor_child c ON c.id=a.child_id
            SET a.status=?,a.handled_at=?
            WHERE a.id=? AND a.child_id=? AND a.recipient_id=? AND a.recipient_id=c.safety_contact_id AND a.status=?
            """,status,MonitorService.now(),id,childId,user,expected) == 0)
            throw new RenException("提醒状态已更新，请刷新后再操作");
    }

    static String summary(String where) {
        return """
            SELECT a.id,a.category,a.status,a.handled_at,COUNT(*) AS seen_count,
              MIN(e.created_at) AS first_seen_at,MAX(e.created_at) AS last_seen_at
            FROM ai_monitor_attention a
            JOIN ai_monitor_child c ON c.id=a.child_id AND c.safety_contact_id=a.recipient_id
            JOIN ai_monitor_attention_signal s ON s.attention_id=a.id
            JOIN ai_monitor_event e ON e.id=s.event_id AND e.excluded=0 AND e.correction IS NULL
            WHERE a.child_id=? AND a.recipient_id=?
            """ + where + """
             AND NOT EXISTS (
               SELECT 1 FROM ai_monitor_alert sa JOIN ai_monitor_event se ON se.id=sa.event_id
               WHERE se.session_id=e.session_id AND sa.category='SAFE_CONTACT' AND sa.recipient_id<>a.recipient_id
             )
             GROUP BY a.id,a.category,a.status,a.handled_at
             HAVING COUNT(*)>=2 OR MAX(s.explicit_signal)=1
            """;
    }
}
