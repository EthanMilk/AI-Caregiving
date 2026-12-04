package xiaozhi.modules.mall;

import static xiaozhi.modules.mall.MallStore.*;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.*;

@Service
public class MallCheckout {
    final MallStore s;
    final MallCatalog catalog;
    final MallWallet wallet;
    final MallPrivacy privacy;

    public MallCheckout(MallStore s, MallCatalog catalog, MallWallet wallet, MallPrivacy privacy) {
        this.s = s;
        this.catalog = catalog;
        this.wallet = wallet;
        this.privacy = privacy;
    }

    record Item(
            String product,
            String mode,
            String title,
            String cover,
            String bookVersion,
            String delivery,
            String category,
            int qty,
            int points,
            int cents,
            int stock) {}

    record Quote(List<Item> items, int points, int cash, int discount, int gap, boolean books) {}

    private static boolean applies(Map<String, Object> d, Item item) {
        String scope = str(d, "category", 64), product = str(d, "product", 32);
        return (scope.isBlank() || scope.equals(item.category))
                && (product.isBlank() || product.equals(item.product));
    }

    Quote quote(long u, Map<String, Object> b, boolean lock) {
        var lines = s.list(b.get("items"));
        if (lines == null || lines.isEmpty() || lines.size() > 60) throw problem("请勾选 1–60 项商品");
        var ordered = new TreeMap<String, Map<String, Object>>();
        for (var line : lines) {
            String key =
                    required(line, "product", 32)
                            + "/"
                            + choice(required(line, "mode", 12), "CASH", "MIXED", "POINTS");
            if (ordered.put(key, line) != null) throw problem("商品重复，请修改数量");
        }
        var offers =
                catalog.settings("PROMO", false).stream()
                        .map(row -> s.obj(row.get("data")))
                        .toList();
        boolean newcomer =
                s.one(
                                "SELECT id FROM mall_order WHERE user_id=? AND (paid_at IS NOT NULL"
                                        + " OR status='PENDING') LIMIT 1",
                                u)
                        == null;
        var items = new ArrayList<Item>();
        int points = 0, cash = 0;
        var versions = new HashSet<String>();
        for (var line : ordered.values()) {
            String product = required(line, "product", 32), mode = required(line, "mode", 12);
            var offer =
                    s.must(
                            "SELECT p.title,p.cover,p.category,p.details,o.points,o.cents,o.stock"
                                + " FROM mall_offer o JOIN mall_product p ON p.id=o.product_id"
                                + " WHERE o.product_id=? AND o.mode=? AND o.enabled=1 AND"
                                + " p.published=1 AND p.archived=0 AND p.kind='DIGITAL'"
                                    + (lock ? " FOR UPDATE" : ""),
                            product,
                            mode);
            int qty = number(line, "qty", 1, 99), stock = num(offer.get("stock"));
            if (qty > stock) throw problem(offer.get("title") + "库存不足，当前可购买 " + stock + " 件");
            var details = s.obj(offer.get("details"));
            String delivery = str(details, "delivery", 500);
            String version = str(details, "bookVersion", 32);
            if (!version.isBlank() && (qty != 1 || !versions.add(version))) throw problem("每次兑换请为孩子选择一本相同的书");
            if (version.isBlank() && delivery.isBlank()) throw problem("该商品尚未配置交付内容");
            int pts = num(offer.get("points")), cents = num(offer.get("cents"));
            var raw =
                    new Item(
                            product,
                            mode,
                            offer.get("title").toString(),
                            offer.get("cover").toString(),
                            version, delivery,
                            offer.get("category").toString(),
                            qty,
                            pts,
                            cents,
                            stock);
            for (var promo : offers)
                if ("POINT_DISCOUNT".equals(promo.get("type"))
                        && applies(promo, raw)
                        && raw.points > 0)
                    pts =
                            Math.min(
                                    pts,
                                    Math.max(
                                            1,
                                            (int)
                                                    ((long) raw.points
                                                            * num(promo.get("percent"))
                                                            / 100)));
            items.add(
                    new Item(
                            product,
                            mode,
                            raw.title,
                            raw.cover,
                            raw.bookVersion, raw.delivery,
                            raw.category,
                            qty,
                            pts,
                            cents,
                            stock));
            points = Math.addExact(points, Math.multiplyExact(qty, pts));
            cash = Math.addExact(cash, Math.multiplyExact(qty, cents));
        }
        int discount = 0, gap = 0;
        for (var promo : offers) {
            int eligible = 0;
            for (var i : items) if (applies(promo, i)) eligible += i.qty * i.cents;
            int threshold = num(promo.get("threshold"));
            String type = str(promo, "type", 24);
            if (eligible <= 0) continue;
            if (eligible < threshold) {
                if (type.equals("REDUCTION"))
                    gap = gap == 0 ? threshold - eligible : Math.min(gap, threshold - eligible);
                continue;
            }
            if (type.equals("REDUCTION")
                    || (type.equals("NEWCOMER") && newcomer)
                    || (type.equals("COUPON")
                            && !str(promo, "code", 40).isBlank()
                            && str(promo, "code", 40).equals(str(b, "coupon", 40))))
                discount = Math.max(discount, Math.min(eligible, num(promo.get("amount"))));
        }
        return new Quote(items, points, cash - discount, discount, gap, !versions.isEmpty());
    }

    Map<String, Object> preview(long u, Map<String, Object> b) {
        var q = quote(u, b, false);
        return Map.of("points", q.points, "cash", q.cash, "discount", q.discount, "gap", q.gap, "books", q.books);
    }

    private String priorOrder(long user, String request) {
        var prior =
                s.one("SELECT id FROM mall_order WHERE user_id=? AND request_key=?", user, request);
        return prior == null ? null : prior.get("id").toString();
    }

    @Transactional(isolation = org.springframework.transaction.annotation.Isolation.READ_COMMITTED)
    public String submit(long u, Map<String, Object> b) {
        String request = required(b, "request", 64), existing = priorOrder(u, request);
        if (existing != null) return existing;
        var requested = s.list(b.get("items"));
        if (requested == null || requested.isEmpty() || requested.size() > 60)
            throw problem("请勾选 1–60 项商品");
        // Release readers immediately when a popular offer is gone. The locked quote below is
        // authoritative.
        for (var i : requested) {
            String product = required(i, "product", 32),
                    mode = choice(required(i, "mode", 12), "CASH", "MIXED", "POINTS");
            var offer =
                    s.must(
                            "SELECT stock FROM mall_offer WHERE product_id=? AND mode=? AND"
                                    + " enabled=1",
                            product,
                            mode);
            if (number(i, "qty", 1, 99) > num(offer.get("stock"))) {
                String retry = priorOrder(u, request);
                if (retry != null) return retry;
                throw problem("库存不足，请调整数量或选择其他商品");
            }
        }
        wallet.lock(u);
        existing = priorOrder(u, request);
        if (existing != null) return existing;
        var rule = s.config("RULE", "wallet");
        int count =
                num(
                        s.must(
                                        "SELECT COUNT(*) n FROM mall_order WHERE user_id=? AND"
                                                + " created_at>=CURRENT_DATE",
                                        u)
                                .get("n"));
        if (count >= num(rule.get("maxDailyOrders"))) throw problem("今日下单次数已达上限");
        Quote q = quote(u, b, true);
        if (!b.containsKey("cash")
                || !b.containsKey("points")
                || num(b.get("cash")) != q.cash
                || num(b.get("points")) != q.points) throw problem("价格已变化，请重新核对结算金额");
        String childId = null;
        if (q.books) {
            childId = required(b, "childId", 32);
            s.must("""
                    SELECT c.id FROM ai_monitor_child c JOIN ai_monitor_member m ON m.family_id=c.family_id
                    JOIN ai_edu_profile p ON p.child_id=c.id
                    WHERE c.id=? AND c.state<>'DELETED' AND m.user_id=? AND m.role IN ('OWNER','GUARDIAN')
                    FOR UPDATE
                    """, childId, u);
            for (Item item : q.items) {
                if (item.bookVersion.isBlank()) continue;
                var prior = s.one("""
                        SELECT i.id FROM mall_order_item i JOIN mall_order o ON o.id=i.order_id
                        WHERE i.reading_child_id=? AND i.book_version_id=? AND
                          (o.status IN ('PAID','SHIPPED','COMPLETE') OR
                           (o.status='PENDING' AND o.expires_at>NOW(3)))
                        LIMIT 1 FOR UPDATE
                        """, childId, item.bookVersion);
                if (prior != null) throw problem("这位孩子已有此书或有待支付订单，请查看书架和订单");
            }
        }
        String order = id();
        boolean paid = q.cash == 0;
        String state = paid ? "COMPLETE" : "PENDING";
        s.db.update(
                """
INSERT INTO mall_order(id,user_id,request_key,status,points,cents,freight,discount_cents,note,expires_at,paid_at,completed_at)
VALUES(?,?,?,?,?,?,0,?,?,DATE_ADD(NOW(3),INTERVAL 15 MINUTE),IF(?,NOW(3),NULL),IF(?,NOW(3),NULL))
""",
                order,
                u,
                request,
                state,
                q.points,
                q.cash,
                q.discount,
                privacy.optional(str(b, "note", 250), "order:" + order + ":note"),
                paid,
                paid);
        wallet.reserve(u, order, q.points, paid);
        for (Item i : q.items) {
            if (s.db.update(
                            "UPDATE mall_offer SET stock=stock-? WHERE product_id=? AND mode=? AND"
                                    + " stock>=?",
                            i.qty,
                            i.product,
                            i.mode,
                            i.qty)
                    != 1) throw problem("库存已变化");
            catalog.stockLog(i.product, i.mode, -i.qty, u, "下单 " + order);
            s.db.update(
                    "INSERT INTO"
                        + " mall_order_item(order_id,product_id,title,cover,mode,kind,qty,points,cents,delivery,book_version_id,reading_child_id)"
                        + " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    order,
                    i.product,
                    i.title,
                    i.cover,
                    i.mode,
                    "DIGITAL",
                    i.qty,
                    i.points,
                    i.cents,
                    i.delivery, i.bookVersion.isBlank() ? null : i.bookVersion, i.bookVersion.isBlank() ? null : childId);
            if (paid)
                s.db.update("UPDATE mall_product SET sold=sold+? WHERE id=?", i.qty, i.product);
            if (yes(b.get("fromCart")))
                s.db.update(
                        "DELETE FROM mall_cart WHERE user_id=? AND product_id=? AND mode=? AND"
                                + " qty=?",
                        u,
                        i.product,
                        i.mode,
                        i.qty);
        }
        s.notice(u, "order:" + order, paid ? "兑换已完成，请在我的订单查看。" : "订单已创建，请在 15 分钟内付款。");
        return order;
    }

}
