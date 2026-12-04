package xiaozhi.modules.mall;

import static xiaozhi.modules.mall.MallStore.*;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.*;

@Service
public class MallWallet {
    private final MallStore s;

    public MallWallet(MallStore store) {
        s = store;
    }

    void lock(long user) {
        s.db.update(
                "INSERT INTO mall_wallet(user_id) VALUES(?) ON DUPLICATE KEY UPDATE"
                        + " user_id=VALUES(user_id)",
                user);
        s.must("SELECT user_id FROM mall_wallet WHERE user_id=? FOR UPDATE", user);
    }

    private void entry(long user, String key, String kind, int delta, String note) {
        s.db.update(
                "INSERT INTO mall_ledger(user_id,event_key,kind,delta,note) VALUES(?,?,?,?,?)",
                user,
                key,
                kind,
                delta,
                note);
    }

    private void grant(long user, int qty, int months) {
        s.db.update(
                "INSERT INTO mall_lot(user_id,granted,available,expires_at)"
                        + " VALUES(?,?,?,DATE_ADD(NOW(3),INTERVAL ? MONTH))",
                user,
                qty,
                qty,
                months);
    }

    @Transactional
    public void reward(long user, String type, String source, String title) {
        lock(user);
        if (s.db.update(
                        "INSERT IGNORE INTO mall_reward_source(event_key,user_id) VALUES(?,?)",
                        source,
                        user)
                == 0) return;
        var rule = s.config("RULE", "wallet");
        int prior =
                num(
                        s.must(
                                        "SELECT COALESCE(SUM(delta),0) n FROM mall_ledger WHERE"
                                                + " user_id=? AND kind='EARN' AND"
                                                + " created_at>=CURRENT_DATE",
                                        user)
                                .get("n"));
        int quantity =
                Math.min(num(rule.get(type)), Math.max(0, num(rule.get("dailyCap")) - prior));
        if (quantity == 0) return;
        grant(user, quantity, num(rule.get("months")));
        entry(user, source, "EARN", quantity, title);
    }

    @Transactional
    public void adjust(long actor, long user, int delta, String reason, String key) {
        s.allow(actor, "SUPPORT", "SYSTEM");
        s.must("SELECT id FROM sys_user WHERE id=?", user);
        lock(user);
        String event = "adjust:" + key;
        if (s.one("SELECT id FROM mall_ledger WHERE user_id=? AND event_key=?", user, event)
                != null) return;
        if (delta > 0) grant(user, delta, num(s.config("RULE", "wallet").get("months")));
        else consume(user, -delta, null);
        entry(user, event, "ADJUST", delta, reason);
        s.audit(actor, "POINT_ADJUST", String.valueOf(user), reason);
    }

    private void expire(long user) {
        for (var r :
                s.db.queryForList(
                        "SELECT id,available FROM mall_lot WHERE user_id=? AND available>0 AND"
                                + " expires_at<=NOW(3) ORDER BY expires_at,id FOR UPDATE",
                        user)) {
            int n = num(r.get("available"));
            s.db.update("UPDATE mall_lot SET available=0 WHERE id=?", r.get("id"));
            entry(user, "expire:" + r.get("id") + ":" + id(), "EXPIRE", -n, "积分到期");
        }
    }

    private void consume(long user, int quantity, String order) {
        expire(user);
        int left = quantity;
        for (var row :
                s.db.queryForList(
                        "SELECT id,available FROM mall_lot WHERE user_id=? AND available>0 AND"
                                + " expires_at>NOW(3) ORDER BY expires_at,id FOR UPDATE",
                        user)) {
            if (left == 0) break;
            int take = Math.min(num(row.get("available")), left);
            Object lot = row.get("id");
            s.db.update("UPDATE mall_lot SET available=available-? WHERE id=?", take, lot);
            if (order != null)
                s.db.update(
                        "INSERT INTO mall_allocation(order_id,lot_id,quantity) VALUES(?,?,?)",
                        order,
                        lot,
                        take);
            left -= take;
        }
        if (left > 0) throw problem("还差 " + left + " 积分，可选择该商品的其他购买方式");
    }

    void reserve(long user, String order, int total, boolean immediate) {
        if (total == 0) return;
        consume(user, total, order);
        entry(
                user,
                "reserve:" + order,
                immediate ? "SPEND" : "HOLD",
                -total,
                immediate ? "商品兑换扣减" : "订单待付款，积分已冻结");
    }

    void capture(long user, String order, int total) {
        if (total == 0) return;
        entry(user, "unhold:" + order, "UNHOLD", total, "支付完成，结转冻结积分");
        entry(user, "spend:" + order, "SPEND", -total, "商品兑换扣减");
    }

    void restore(long user, String order, int quantity, String key, boolean cancel) {
        if (quantity == 0) return;
        int left = quantity;
        for (var a :
                s.db.queryForList(
                        "SELECT lot_id,quantity,returned FROM mall_allocation WHERE order_id=? AND"
                                + " returned<quantity ORDER BY lot_id FOR UPDATE",
                        order)) {
            int n = Math.min(left, num(a.get("quantity")) - num(a.get("returned")));
            s.db.update(
                    "UPDATE mall_allocation SET returned=returned+? WHERE order_id=? AND lot_id=?",
                    n,
                    order,
                    a.get("lot_id"));
            s.db.update(
                    "UPDATE mall_lot SET available=available+? WHERE id=? AND user_id=?",
                    n,
                    a.get("lot_id"),
                    user);
            left -= n;
            if (left == 0) break;
        }
        if (left != 0) throw problem("积分返还与原订单不匹配");
        entry(
                user,
                key,
                cancel ? "RELEASE" : "REFUND",
                quantity,
                cancel ? "取消订单，释放冻结积分" : "售后退款，按原有效期返还");
        expire(user);
    }

    @Transactional(isolation = org.springframework.transaction.annotation.Isolation.READ_COMMITTED)
    public Map<String, Object> overview(long user) {
        if (s.one(
                        "SELECT id FROM mall_lot WHERE user_id=? AND available>0 AND"
                                + " expires_at<=NOW(3) LIMIT 1",
                        user)
                != null) {
            lock(user);
            expire(user);
        }
        var row =
                s.must(
                        "SELECT COALESCE(SUM(IF(expires_at>NOW(3),available,0)),0) available,"
                                + " COALESCE(SUM(IF(expires_at>NOW(3) AND"
                                + " expires_at<=DATE_ADD(NOW(),INTERVAL 7 DAY),available,0)),0)"
                                + " expiring, COALESCE(SUM(granted),0) earned FROM mall_lot WHERE"
                                + " user_id=?",
                        user);
        row.put(
                "held",
                s.must(
                                "SELECT COALESCE(SUM(points),0) n FROM mall_order WHERE user_id=?"
                                        + " AND status='PENDING'",
                                user)
                        .get("n"));
        row.put("rule", s.config("RULE", "wallet"));
        if (num(row.get("expiring")) > 0)
            s.notice(user, "expiry:" + java.time.LocalDate.now(), "部分积分将在 7 天内到期，请查看积分明细。");
        return row;
    }

    public List<Map<String, Object>> ledger(long user, int page) {
        return s.db.queryForList(
                "SELECT id,kind,delta,note,created_at FROM mall_ledger WHERE user_id=? ORDER BY id"
                        + " DESC LIMIT 40 OFFSET ?",
                user,
                Math.max(0, page - 1) * 40);
    }
}
