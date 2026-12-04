package xiaozhi.modules.mall;

import static xiaozhi.modules.mall.MallStore.*;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.*;

@Service
public class MallOrders {
    private static final String ORDER_FIELDS =
            "SELECT id,user_id,status,points,cents,discount_cents,note,staff_note,channel,trade_id,"
                    + "paid_at,completed_at,closed_at,expires_at,created_at FROM mall_order";
    static final String AFTER_SALE_FIELDS =
            "SELECT"
                + " id,order_id,user_id,status,kind,reason,decision,cash_cents,points,created_at,updated_at"
                + " FROM mall_after_sale";

    final MallStore s;
    final MallWallet wallet;
    final MallCatalog catalog;
    final MallPrivacy privacy;

    public MallOrders(MallStore s, MallWallet wallet, MallCatalog catalog, MallPrivacy privacy) {
        this.s = s;
        this.wallet = wallet;
        this.catalog = catalog;
        this.privacy = privacy;
    }

    static long owner(Map<String, Object> row) {
        return ((Number) row.get("user_id")).longValue();
    }

    List<Map<String, Object>> list(long u, String state, int page) {
        String condition =
                state.isEmpty()
                        ? ""
                        : state.equals("AFTER")
                                ? "AND EXISTS(SELECT 1 FROM mall_after_sale a WHERE"
                                        + " a.order_id=o.id)"
                                : "AND status=?";
        var args = new ArrayList<Object>();
        args.add(u);
        if (!state.isEmpty() && !state.equals("AFTER")) args.add(state);
        args.add(Math.max(0, page - 1) * 30);
        var rows =
                s.db.queryForList(
                        "SELECT id,status,points,cents,created_at FROM mall_order o WHERE user_id=?"
                                + " "
                                + condition
                                + " ORDER BY created_at DESC,id LIMIT 30 OFFSET ?",
                        args.toArray());
        for (var r : rows) {
            var items =
                    s.db.queryForList(
                            "SELECT product_id,title,cover,qty,mode,kind FROM mall_order_item WHERE"
                                + " order_id=? ORDER BY id",
                            r.get("id"));
            r.put("items", items);
            r.put("payable", "PENDING".equals(r.get("status")) && digitalOrder(items));
        }
        return rows;
    }

    Map<String, Object> detail(long u, String id, boolean staff) {
        Map<String, Object> o;
        if (staff) {
            s.allow(u, "ORDERS", "FINANCE", "SUPPORT");
            o = s.must(ORDER_FIELDS + " WHERE id=?", id);
        } else o = s.must(ORDER_FIELDS + " WHERE id=? AND user_id=?", id, u);
        if (staff) {
            s.audit(u, "ORDER_VIEW", id, "查询订单详情");
            privacy.openField(o, "staff_note");
        } else o.remove("staff_note");
        privacy.openField(o, "trade_id");
        privacy.openField(o, "note");
        var items =
                s.db.queryForList(
                        "SELECT i.*,r.stars FROM mall_order_item i LEFT JOIN mall_review r ON"
                                + " r.order_item=i.id WHERE i.order_id=? ORDER BY i.id",
                        id);
        boolean purchased = !staff && Set.of("PAID", "SHIPPED", "COMPLETE").contains(o.get("status"));
        for (var item : items)
            if (!purchased || !"DIGITAL".equals(item.get("kind"))) item.remove("delivery");
        o.put("items", items);
        o.put("payable", "PENDING".equals(o.get("status")) && digitalOrder(items));
        o.put(
                "after",
                s.db.queryForList(
                        AFTER_SALE_FIELDS + " WHERE order_id=? ORDER BY created_at DESC", id));
        return o;
    }

    private Map<String, Object> lock(String id, long u) {
        wallet.lock(u);
        return s.must("SELECT * FROM mall_order WHERE id=? AND user_id=? FOR UPDATE", id, u);
    }

    private List<Map<String, Object>> lines(String order) {
        return s.db.queryForList(
                "SELECT * FROM mall_order_item WHERE order_id=? ORDER BY product_id,mode", order);
    }

    private static boolean digitalOrder(List<Map<String, Object>> items) {
        return !items.isEmpty() && items.stream().allMatch(i -> "DIGITAL".equals(i.get("kind")));
    }

    void returnStock(String order, long u, boolean sold) {
        for (var i : lines(order)) {
            int qty = num(i.get("qty"));
            s.db.update(
                    "UPDATE mall_offer SET stock=stock+? WHERE product_id=? AND mode=?",
                    qty,
                    i.get("product_id"),
                    i.get("mode"));
            if (sold)
                s.db.update(
                        "UPDATE mall_product SET sold=GREATEST(0,sold-?) WHERE id=?",
                        qty,
                        i.get("product_id"));
            catalog.stockLog(
                    i.get("product_id").toString(),
                    i.get("mode").toString(),
                    qty,
                    u,
                    "订单返库 " + order);
        }
    }

    @Transactional
    public void cancel(long u, String order, boolean timedOut) {
        var o = lock(order, u);
        if ("CANCELLED".equals(o.get("status"))) return;
        if (!"PENDING".equals(o.get("status"))) throw problem("订单状态已变化");
        if (timedOut && timestamp(o.get("expires_at")).isAfter(Instant.now())) return;
        cancelPending(u, order, num(o.get("points")));
    }

    private void cancelPending(long u, String order, int points) {
        s.db.update("UPDATE mall_order SET status='CANCELLED',closed_at=NOW(3) WHERE id=?", order);
        wallet.restore(u, order, points, "cancel:" + order, true);
        returnStock(order, u, false);
        s.notice(u, "cancel:" + order, "订单已取消，预留库存与冻结积分已释放。");
    }

    @Transactional
    public Map<String, Object> beginPayment(long u, String order, String channel) {
        choice(channel, "WECHAT", "ALIPAY");
        var o = lock(order, u);
        if (!"PENDING".equals(o.get("status"))
                || !timestamp(o.get("expires_at")).isAfter(Instant.now()))
            throw problem("订单已结束或已超时，请刷新订单");
        if (!digitalOrder(lines(order))) throw problem("历史实物订单已停止付款，可取消订单释放积分");
        if (o.get("channel") != null && !channel.equals(o.get("channel")))
            throw problem("此订单已发起其他渠道支付，请用原渠道继续或取消后重新下单");
        s.db.update("UPDATE mall_order SET channel=? WHERE id=?", channel, order);
        o.put("channel", channel);
        return o;
    }

    @Transactional
    public void paid(String order, String channel, String trade, int cents) {
        var ref = s.must("SELECT user_id FROM mall_order WHERE id=?", order);
        long u = owner(ref);
        var o = lock(order, u);
        if (!channel.equals(o.get("channel"))
                || num(o.get("cents")) != cents
                || trade == null
                || trade.isBlank()) throw problem("支付记录与原订单不符");
        String fingerprint = privacy.index(trade, "trade:" + channel);
        if (o.get("trade_hash") != null) {
            if (!fingerprint.equals(o.get("trade_hash"))) throw problem("交易号不一致");
            return;
        }
        String encrypted = privacy.seal(trade, "order:" + order + ":trade_id");
        String state = o.get("status").toString();
        var items = lines(order);
        if ("PENDING".equals(state) && !digitalOrder(items)) {
            // A payment initiated before the catalog switched to digital may still settle.
            cancelPending(u, order, num(o.get("points")));
            state = "CANCELLED";
        }
        if ("CANCELLED".equals(state)) {
            s.db.update(
                    "UPDATE mall_order SET trade_id=?,trade_hash=?,paid_at=NOW(3) WHERE id=?",
                    encrypted,
                    fingerprint,
                    order);
            s.db.update(
                    "INSERT INTO mall_refund_work(id,order_id,cents,reason)"
                            + " VALUES(?,?,?,'LATE_PAYMENT')",
                    id(),
                    order,
                    cents);
            s.notice(u, "late:" + order, "已取消订单收到付款，将原路退回现金。");
            return;
        }
        if (!"PENDING".equals(state)) throw problem("当前订单无法入账");
        for (var item : items) {
            s.db.update(
                    "UPDATE mall_product SET sold=sold+? WHERE id=?",
                    item.get("qty"),
                    item.get("product_id"));
        }
        s.db.update(
                "UPDATE mall_order SET"
                    + " trade_id=?,trade_hash=?,paid_at=NOW(3),status='COMPLETE',completed_at=NOW(3)"
                    + " WHERE id=?",
                encrypted,
                fingerprint,
                order);
        wallet.capture(u, order, num(o.get("points")));
        s.notice(u, "paid:" + order, "付款成功，订单详情已更新。");
    }

    boolean activeAfter(String order) {
        return s.one(
                        "SELECT id FROM mall_after_sale WHERE order_id=? AND status NOT IN"
                                + " ('DONE','DENIED') LIMIT 1",
                        order)
                != null;
    }

    @Transactional
    public String apply(long u, String order, Map<String, Object> b) {
        var o = lock(order, u);
        String state = o.get("status").toString();
        if (!Set.of("PAID", "SHIPPED", "COMPLETE").contains(state) || activeAfter(order))
            throw problem("当前订单无法申请新的售后");
        String kind = choice(required(b, "kind", 20), "REFUND"),
                reason = required(b, "reason", 250);
        boolean quality = yes(b.get("quality"));
        var contents = lines(order);
        boolean digital = digitalOrder(contents);
        if (digital && !quality) throw problem("虚拟商品交付后仅支持质量问题退款");
        if (o.get("shipped_at") != null
                && !quality
                && timestamp(o.get("shipped_at")).plusSeconds(7 * 86400L).isBefore(Instant.now()))
            throw problem("已超过 7 天无理由售后时限，质量问题可联系客服");
        int totalCash = num(o.get("cents")), totalPoints = num(o.get("points"));
        var totals =
                s.must(
                        "SELECT COALESCE(SUM(cash_cents),0) cash,COALESCE(SUM(points),0) pts FROM"
                                + " mall_after_sale WHERE order_id=? AND status='DONE'",
                        order);
        int prior = num(totals.get("cash")), priorPts = num(totals.get("pts"));
        int cash = 0, pts;
        if (totalCash > 0) {
            cash = number(b, "cash", 1, totalCash - prior);
            pts = (int) ((long) (cash + prior) * totalPoints / totalCash) - priorPts;
        } else pts = number(b, "points", 1, totalPoints - priorPts);
        if (!quality
                && !digital
                && contents.stream().anyMatch(i -> "DIGITAL".equals(i.get("kind")))) {
            long goodsCash = 0, physicalCash = 0, physicalPoints = 0;
            for (var i : contents) {
                long value = (long) num(i.get("qty")) * num(i.get("cents"));
                goodsCash += value;
                if ("PHYSICAL".equals(i.get("kind"))) {
                    physicalCash += value;
                    physicalPoints += (long) num(i.get("qty")) * num(i.get("points"));
                }
            }
            int freight = num(o.get("freight"));
            long eligibleCash =
                    freight
                            + (goodsCash == 0
                                    ? 0
                                    : (totalCash - freight) * physicalCash / goodsCash);
            if (cash + prior > eligibleCash || pts + priorPts > physicalPoints)
                throw problem("虚拟商品仅支持质量问题退款，请按实体商品的金额或积分申请");
        }
        String id = id();
        s.db.update(
                "INSERT INTO"
                    + " mall_after_sale(id,order_id,user_id,status,kind,reason,cash_cents,points)"
                    + " VALUES(?,?,?,'REQUESTED',?,?,?,?)",
                id,
                order,
                u,
                kind,
                reason,
                cash,
                pts);
        s.notice(u, "apply:" + id, "售后申请已提交。");
        return id;
    }

    @Transactional
    public void decide(long actor, String id, Map<String, Object> b) {
        String action =
                choice(required(b, "action", 16), "APPROVE", "DENY", "FINANCE", "FINANCE_DENY");
        s.allow(actor, action.startsWith("FINANCE") ? "FINANCE" : "ORDERS");
        var ref = s.must("SELECT order_id,user_id FROM mall_after_sale WHERE id=?", id);
        long u = owner(ref);
        String order = ref.get("order_id").toString();
        lock(order, u);
        var a = s.must("SELECT * FROM mall_after_sale WHERE id=? FOR UPDATE", id);
        String old = a.get("status").toString(), kind = a.get("kind").toString();
        String next =
                switch (action) {
                    case "FINANCE_DENY" -> {
                        if (!old.equals("FINANCE")) throw problem("当前申请无需财务复核");
                        yield "DENIED";
                    }
                    case "DENY" -> {
                        if (!Set.of("REQUESTED", "WAIT_RETURN", "RETURN_SENT").contains(old))
                            throw problem("当前状态不可驳回");
                        yield "DENIED";
                    }
                    case "APPROVE" -> {
                        if (!Set.of("REQUESTED", "WAIT_RETURN", "RETURN_SENT").contains(old))
                            throw problem("申请已处理");
                        yield kind.equals("EXCHANGE") ? "DONE" : "FINANCE";
                    }
                    default -> {
                        if (!old.equals("FINANCE")) throw problem("请先由客服审核");
                        yield "PROCESSING";
                    }
                };
        String note = str(b, "note", 250);
        if (action.endsWith("DENY") && note.isBlank()) throw problem("请填写驳回原因");
        if (kind.equals("EXCHANGE") && next.equals("DONE") && note.isBlank())
            throw problem("请填写历史换货申请的协商处理结果");
        s.db.update(
                "UPDATE mall_after_sale SET status=?,decision=?,updated_at=NOW(3) WHERE id=?",
                next,
                note,
                id);
        if (next.equals("PROCESSING")) {
            wallet.restore(u, order, num(a.get("points")), "refund:" + id, false);
            if (num(a.get("cash_cents")) > 0)
                s.db.update(
                        "INSERT INTO mall_refund_work(id,order_id,cents,reason)"
                                + " VALUES(?,?,?,'AFTER_SALE')",
                        id,
                        order,
                        a.get("cash_cents"));
            else finish(id, order, u);
        }
        s.audit(actor, "AFTER_" + action, id, note);
        s.notice(u, "after:" + id + ":" + next, "售后进度已更新，请查看订单。");
    }

    @Transactional
    public void refundDone(String id) {
        var ref =
                s.must(
                        "SELECT w.order_id,o.user_id FROM mall_refund_work w JOIN mall_order o ON"
                                + " o.id=w.order_id WHERE w.id=?",
                        id);
        String order = ref.get("order_id").toString();
        long u = owner(ref);
        lock(order, u);
        if (s.db.update(
                        "UPDATE mall_refund_work SET status='DONE',updated_at=NOW(3) WHERE id=? AND"
                                + " status<>'DONE'",
                        id)
                == 0) return;
        if (s.one("SELECT id FROM mall_after_sale WHERE id=?", id) != null) finish(id, order, u);
        s.notice(u, "cash-refund:" + id, "现金退款已由原支付渠道确认。");
    }

    private void finish(String id, String order, long u) {
        s.db.update("UPDATE mall_after_sale SET status='DONE',updated_at=NOW(3) WHERE id=?", id);
        var o = s.must("SELECT status,cents,points FROM mall_order WHERE id=?", order);
        var done =
                s.must(
                        "SELECT COALESCE(SUM(cash_cents),0) cash,COALESCE(SUM(points),0) pts FROM"
                                + " mall_after_sale WHERE order_id=? AND status='DONE'",
                        order);
        if (num(done.get("cash")) == num(o.get("cents"))
                && num(done.get("pts")) == num(o.get("points"))) {
            s.db.update(
                    "UPDATE mall_order SET status='REFUNDED',closed_at=NOW(3) WHERE id=?", order);
            if ("PAID".equals(o.get("status"))
                    || s.one("SELECT id FROM mall_after_sale WHERE id=? AND kind='RETURN'", id)
                            != null) returnStock(order, u, true);
        }
    }

    @Transactional
    public void review(long u, String order, Map<String, Object> b) {
        var o = lock(order, u);
        if (!"COMPLETE".equals(o.get("status"))) throw problem("订单完成后可以评价");
        var i =
                s.must(
                        "SELECT id,product_id FROM mall_order_item WHERE order_id=? AND id=?",
                        order,
                        required(b, "item", 24));
        if (s.db.update(
                        "INSERT IGNORE INTO mall_review(order_item,product_id,user_id,stars,body)"
                                + " VALUES(?,?,?,?,?)",
                        i.get("id"),
                        i.get("product_id"),
                        u,
                        number(b, "stars", 1, 5),
                        required(b, "body", 500))
                == 0) throw problem("该商品已评价");
    }
}
