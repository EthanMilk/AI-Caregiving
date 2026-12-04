package xiaozhi.modules.mall;

import org.aspectj.lang.annotation.*;
import org.springframework.stereotype.Component;

import xiaozhi.common.page.TokenDTO;
import xiaozhi.common.utils.Result;
import xiaozhi.modules.security.user.SecurityUser;

import java.time.LocalDate;
import java.time.ZoneId;
import java.util.Map;

@Aspect
@Component
public class MallGrowth {
    private final MallStore s;
    private final MallWallet wallet;

    public MallGrowth(MallStore s, MallWallet wallet) {
        this.s = s;
        this.wallet = wallet;
    }

    private String today() {
        return LocalDate.now(ZoneId.of("Asia/Shanghai")).toString();
    }

    @AfterReturning(
            pointcut = "execution(* xiaozhi.modules.security.controller.LoginController.login(..))",
            returning = "result")
    public void login(Result<?> result) {
        if (result.getCode() == 0 && result.getData() instanceof TokenDTO dto) {
            var actor = s.one("SELECT user_id FROM sys_user_token WHERE token=?", dto.getToken());
            if (actor != null) {
                long u = ((Number) actor.get("user_id")).longValue();
                wallet.reward(u, "login", "login:" + u + ":" + today(), "家长登录奖励");
            }
        }
    }

    @AfterReturning(
            pointcut =
                    "execution(* xiaozhi.modules.monitor.MonitorWorkspaceController.overview(..))",
            returning = "result")
    public void viewed(Result<?> result) {
        Long u = SecurityUser.getUserId();
        if (u != null && result.getCode() == 0)
            wallet.reward(u, "monitor", "monitor:" + u + ":" + today(), "查看监测奖励");
    }

    void reconcile() {
        collect("lesson", "学习任务奖励", "ai_edu_run", "e.status='COMPLETED'", "e.completed_at");
        collect(
                "interaction",
                "机器人互动奖励",
                "ai_monitor_session",
                "e.assent=1 AND EXISTS(SELECT 1 FROM ai_monitor_event a WHERE a.session_id=e.id AND"
                        + " a.excluded=0 AND a.role='USER')",
                "e.created_at");
        collect(
                "milestone",
                "成长里程碑奖励",
                "ai_pet_growth_memory",
                "e.category='MILESTONE' AND e.status='APPROVED'",
                "e.updated_at");
    }

    private void collect(String kind, String title, String table, String condition, String time) {
        // Only the event identifier and family owner cross the learning/commerce boundary.
        String sql =
                "SELECT e.id,f.owner_id FROM "
                        + table
                        + " e JOIN ai_monitor_child c ON c.id=e.child_id JOIN ai_monitor_family f"
                        + " ON f.id=c.family_id JOIN mall_epoch start ON start.id=1 WHERE"
                        + " c.state='ACTIVE' AND c.cloud_consent=1 AND "
                        + time
                        + ">=start.launched_at AND "
                        + condition
                        + " AND NOT EXISTS(SELECT 1 FROM mall_reward_source r WHERE"
                        + " r.event_key=CONCAT(?,':',e.id)) ORDER BY "
                        + time
                        + ",e.id LIMIT 100";
        for (Map<String, Object> row : s.db.queryForList(sql, kind))
            wallet.reward(
                    ((Number) row.get("owner_id")).longValue(),
                    kind,
                    kind + ":" + row.get("id"),
                    title);
    }
}
