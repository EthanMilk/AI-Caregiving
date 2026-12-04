package xiaozhi.modules.mall;

import static xiaozhi.modules.mall.MallStore.*;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.*;

@Service
public class MallCatalog {
    final MallStore s;

    public MallCatalog(MallStore store) {
        s = store;
    }

    List<Map<String, Object>> settings(String kind, boolean staff) {
        String sql =
                "SELECT id,title,sort_no,enabled,data FROM mall_config WHERE kind=? "
                        + (staff ? "" : "AND enabled=1 ")
                        + ("PROMO".equals(kind)
                                ? "AND COALESCE(JSON_UNQUOTE(data->'$.type'),'')<>'FREE_SHIP' "
                                : "")
                        + "ORDER BY sort_no,id";
        var rows = s.db.queryForList(sql, kind);
        for (var row : rows) row.put("data", s.obj(row.get("data")));
        if (staff) return rows;
        long now = System.currentTimeMillis();
        return rows.stream()
                .filter(
                        row -> {
                            var data = s.obj(row.get("data"));
                            return instant(data.get("start"), 0) <= now
                                    && now < instant(data.get("end"), Long.MAX_VALUE);
                        })
                .toList();
    }

    static long instant(Object v, long fallback) {
        if (v == null || v.toString().isBlank()) return fallback;
        try {
            return java.time.Instant.parse(v.toString()).toEpochMilli();
        } catch (Exception e) {
            throw problem("起止时间格式无效");
        }
    }

    List<Map<String, Object>> products(
            String query,
            String category,
            String mode,
            String sort,
            int page,
            boolean staff,
            Long favoriteUser) {
        var args = new ArrayList<Object>();
        var sql =
                new StringBuilder(
                        "SELECT p.* FROM mall_product p WHERE p.archived=0 AND p.kind='DIGITAL' ");
        if (!staff)
            sql.append(
                    "AND p.published=1 AND EXISTS(SELECT 1 FROM mall_offer o WHERE"
                            + " o.product_id=p.id AND o.enabled=1) ");
        if (!category.isBlank()) {
            sql.append("AND p.category=? ");
            args.add(category);
        }
        if (!query.isBlank()) {
            sql.append(
                    "AND (p.title LIKE ? OR EXISTS(SELECT 1 FROM mall_config c WHERE"
                            + " c.kind='CATEGORY' AND c.id=p.category AND c.title LIKE ?)) ");
            args.add("%" + query + "%");
            args.add("%" + query + "%");
        }
        if (!mode.isBlank()) {
            choice(mode, "POINTS", "MIXED", "CASH", "REDEEM");
            sql.append(
                    "AND EXISTS(SELECT 1 FROM mall_offer o WHERE o.product_id=p.id AND o.enabled=1"
                            + " AND ");
            if (mode.equals("REDEEM")) sql.append("o.points>0) ");
            else {
                sql.append("o.mode=?) ");
                args.add(mode);
            }
        }
        if (favoriteUser != null) {
            sql.append(
                    "AND EXISTS(SELECT 1 FROM mall_favorite f WHERE f.product_id=p.id AND"
                            + " f.user_id=?) ");
            args.add(favoriteUser);
        }
        sql.append(
                switch (sort) {
                    case "new" -> "ORDER BY p.created_at DESC,p.id";
                    case "sales" -> "ORDER BY p.sold DESC,p.rank_no,p.id";
                    case "price" ->
                            "ORDER BY (SELECT MIN(o.cents) FROM mall_offer o WHERE"
                                    + " o.product_id=p.id AND o.enabled=1),p.rank_no,p.id";
                    default -> "ORDER BY p.rank_no,p.id";
                });
        sql.append(" LIMIT 24 OFFSET ?");
        args.add(Math.max(0, Math.min(page - 1, 50000)) * 24);
        var rows = s.db.queryForList(sql.toString(), args.toArray());
        attachOffers(rows, staff);
        return rows;
    }

    void attachOffers(List<Map<String, Object>> rows, boolean staff) {
        if (rows.isEmpty()) return;
        var ids = rows.stream().map(r -> r.get("id")).toList();
        var offers =
                s.db.queryForList(
                        "SELECT * FROM mall_offer WHERE product_id IN ("
                                + String.join(",", Collections.nCopies(ids.size(), "?"))
                                + ") "
                                + (staff ? "" : "AND enabled=1 ")
                                + "ORDER BY FIELD(mode,'POINTS','MIXED','CASH')",
                        ids.toArray());
        for (var p : rows) {
            var details = s.obj(p.get("details"));
            details.remove("shipping");
            if (!staff) details.remove("delivery");
            p.put("details", details);
            p.put(
                    "offers",
                    offers.stream().filter(o -> o.get("product_id").equals(p.get("id"))).toList());
        }
    }

    Map<String, Object> product(long user, String id) {
        var p =
                s.must(
                        "SELECT * FROM mall_product WHERE id=? AND published=1 AND archived=0 AND kind='DIGITAL'",
                        id);
        attachOffers(List.of(p), false);
        p.put(
                "favorite",
                s.one(
                                "SELECT product_id FROM mall_favorite WHERE user_id=? AND"
                                        + " product_id=?",
                                user,
                                id)
                        != null);
        p.put(
                "reviews",
                s.db.queryForList(
                        "SELECT stars,body,created_at FROM mall_review WHERE product_id=? ORDER BY"
                                + " created_at DESC LIMIT 100",
                        id));
        return p;
    }

    @Transactional
    public String saveProduct(long actor, Map<String, Object> b) {
        s.allow(actor, "GOODS");
        String id = str(b, "id", 32);
        if (id.isBlank()) id = id();
        var product = s.one("SELECT archived,kind FROM mall_product WHERE id=? FOR UPDATE", id);
        if (product != null && (yes(product.get("archived")) || !"DIGITAL".equals(product.get("kind"))))
            throw problem("这件商品已下架，请新建虚拟商品");
        String category = required(b, "category", 64);
        s.must("SELECT id FROM mall_config WHERE kind='CATEGORY' AND id=?", category);
        if (b.containsKey("kind") && !"DIGITAL".equals(b.get("kind"))) throw problem("商城仅支持虚拟商品");
        var d = s.obj(b.get("details"));
        var clean = new LinkedHashMap<String, Object>();
        for (String k : List.of("age", "description", "spec"))
            clean.put(k, str(d, k, k.equals("description") ? 4000 : 220));
        clean.put("delivery", url(str(d, "delivery", 500), false));
        String version = str(d, "bookVersion", 32);
        if (!version.isBlank()) {
            s.must("SELECT id FROM mall_book_version WHERE id=?", version);
            clean.put("bookVersion", version);
            clean.put("bookAuthor", str(d, "bookAuthor",100));
            clean.remove("delivery");
        } else if (yes(b.get("published")) && clean.get("delivery").toString().isBlank())
            throw problem("请为虚拟商品填写交付链接");
        List<?> gallery = d.get("gallery") instanceof List<?> l ? l : List.of();
        if (gallery.size() > 12) throw problem("商品最多 12 张图片");
        clean.put("gallery", gallery.stream().map(v -> url(v.toString(), true)).toList());
        var offers = s.list(b.get("offers"));
        if (offers == null || offers.isEmpty() || offers.size() > 3) throw problem("请选择购买方式");
        s.db.update(
                """
INSERT INTO mall_product(id,title,category,published,kind,cover,details,original_cents,rank_no) VALUES(?,?,?,?,?,?,?,?,?)
ON DUPLICATE KEY UPDATE title=VALUES(title),category=VALUES(category),published=VALUES(published),kind=VALUES(kind),
cover=VALUES(cover),details=VALUES(details),original_cents=VALUES(original_cents),rank_no=VALUES(rank_no)
""",
                id,
                required(b, "title", 100),
                category,
                yes(b.get("published")),
                "DIGITAL",
                url(required(b, "cover", 500), true),
                s.json(clean),
                number(b, "original_cents", 0, 100000000),
                number(b, "rank_no", 0, 1000000));
        var modes = new HashSet<String>();
        for (var o : offers) {
            String mode = choice(required(o, "mode", 12), "CASH", "POINTS", "MIXED");
            int pts = number(o, "points", 0, 1000000), cents = number(o, "cents", 0, 100000000);
            if (!modes.add(mode)
                    || (mode.equals("CASH") != (pts == 0))
                    || (mode.equals("POINTS") != (cents == 0))) throw problem("购买方式与价格不匹配");
            var old =
                    s.one(
                            "SELECT stock FROM mall_offer WHERE product_id=? AND mode=? FOR UPDATE",
                            id,
                            mode);
            int stock = number(o, "stock", 0, 1000000);
            if (old != null
                    && (!o.containsKey("baseStock")
                            || num(old.get("stock")) != num(o.get("baseStock"))))
                throw problem("库存已变化，请刷新后再编辑");
            s.db.update(
                    """
INSERT INTO mall_offer(product_id,mode,points,cents,stock,warning) VALUES(?,?,?,?,?,?)
ON DUPLICATE KEY UPDATE enabled=1,points=VALUES(points),cents=VALUES(cents),stock=VALUES(stock),warning=VALUES(warning)
""",
                    id,
                    mode,
                    pts,
                    cents,
                    stock,
                    number(o, "warning", 0, 100000));
            int delta = stock - (old == null ? 0 : num(old.get("stock")));
            if (delta != 0) stockLog(id, mode, delta, actor, "运营调整");
        }
        for (String mode : List.of("CASH", "POINTS", "MIXED"))
            if (!modes.contains(mode))
                s.db.update(
                        "UPDATE mall_offer SET enabled=0 WHERE product_id=? AND mode=?", id, mode);
        s.audit(actor, "PRODUCT_SAVE", id, "商品与购买方式");
        return id;
    }

    void stockLog(String product, String mode, int delta, long actor, String reason) {
        s.db.update(
                "INSERT INTO mall_stock_log(product_id,mode,delta,actor,reason) VALUES(?,?,?,?,?)",
                product,
                mode,
                delta,
                actor,
                reason);
    }

    @Transactional
    public void deleteProduct(long actor, String id) {
        s.allow(actor, "GOODS");
        s.db.update("UPDATE mall_product SET published=0,archived=1 WHERE id=?", id);
        s.db.update("UPDATE mall_offer SET enabled=0 WHERE product_id=?", id);
        s.audit(actor, "PRODUCT_REMOVE", id, "商品退出在售目录");
    }

    @Transactional
    public void cart(long u, Map<String, Object> b) {
        String product = required(b, "product", 32),
                mode = choice(required(b, "mode", 12), "CASH", "POINTS", "MIXED");
        int qty = number(b, "qty", 0, 99);
        if (qty == 0) {
            s.db.update(
                    "DELETE FROM mall_cart WHERE user_id=? AND product_id=? AND mode=?",
                    u,
                    product,
                    mode);
            return;
        }
        s.must(
                "SELECT o.product_id FROM mall_offer o JOIN mall_product p ON p.id=o.product_id"
                        + " WHERE o.product_id=? AND o.mode=? AND o.enabled=1 AND p.published=1 AND"
                        + " p.archived=0 AND p.kind='DIGITAL'",
                product,
                mode);
        s.db.update(
                "INSERT INTO mall_cart(user_id,product_id,mode,qty) VALUES(?,?,?,?) ON DUPLICATE"
                        + " KEY UPDATE qty=VALUES(qty)",
                u,
                product,
                mode,
                qty);
    }

    List<Map<String, Object>> cart(long u) {
        return s.db.queryForList(
                "SELECT c.product_id"
                    + " product,c.qty,c.mode,p.title,p.cover,o.points,o.cents,o.stock,(o.enabled"
                    + " AND p.published) enabled FROM mall_cart c JOIN mall_offer o ON"
                    + " o.product_id=c.product_id AND o.mode=c.mode JOIN mall_product p ON"
                    + " p.id=c.product_id WHERE c.user_id=? AND p.kind='DIGITAL' ORDER BY"
                    + " p.rank_no,p.id,c.mode",
                u);
    }
}
