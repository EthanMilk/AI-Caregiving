package xiaozhi.modules.mall;

import static xiaozhi.modules.mall.MallStore.*;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import xiaozhi.modules.sys.dto.SysUserDTO;
import xiaozhi.modules.sys.service.SysUserService;

import java.time.LocalDate;
import java.util.*;

@Service
public class MallOperations {
    final MallStore s;
    final MallCatalog catalog;
    final SysUserService users;
    final MallPrivacy privacy;

    public MallOperations(MallStore s, MallCatalog c, SysUserService users, MallPrivacy privacy) {
        this.s = s;
        catalog = c;
        this.users = users;
        this.privacy = privacy;
    }

    static String permission(String kind) {
        return switch (kind) {
            case "CATEGORY" -> "GOODS";
            case "ROLE", "RULE" -> "SYSTEM";
            case "PROMO", "BANNER", "TOPIC", "HELP", "RECOMMEND" -> "CONTENT";
            default -> throw problem("未知配置");
        };
    }

    @Transactional
    public String config(long u, String kind, Map<String, Object> b) {
        s.allow(u, permission(kind));
        String id = str(b, "id", 64);
        if (id.isEmpty()) id = id();
        var data = s.obj(b.get("data"));
        String title = required(b, "title", 120);
        if ("RULE".equals(kind)) {
            if (!id.equals("wallet") || !yes(b.get("enabled"))) throw problem("积分规则必须启用");
            for (String k :
                    List.of("login", "lesson", "monitor", "interaction", "milestone", "dailyCap"))
                number(data, k, 0, 1000000);
            data.remove("freight");
            data.remove("freeAt");
            number(data, "months", 1, 120);
            number(data, "maxDailyOrders", 1, 1000);
        }
        if ("RECOMMEND".equals(kind)) {
            choice(
                    Objects.toString(data.getOrDefault("placement", "featured")),
                    "featured",
                    "new",
                    "sales");
            choice(required(data, "sort", 12), "rank", "new", "sales", "price");
            String category = str(data, "category", 64);
            if (!category.isBlank())
                s.must("SELECT id FROM mall_config WHERE kind='CATEGORY' AND id=?", category);
        }
        if ("PROMO".equals(kind)) {
            String type =
                    choice(
                            required(data, "type", 24),
                            "REDUCTION",
                            "POINT_DISCOUNT",
                            "NEWCOMER",
                            "COUPON");
            number(data, "threshold", 0, 100000000);
            number(data, "amount", 0, 100000000);
            if (type.equals("POINT_DISCOUNT")) number(data, "percent", 1, 100);
            if (type.equals("COUPON")) required(data, "code", 40);
        }
        long start = MallCatalog.instant(data.get("start"), 0),
                end = MallCatalog.instant(data.get("end"), Long.MAX_VALUE);
        if (end <= start) throw problem("结束时间应晚于开始时间");
        if ("BANNER".equals(kind) || "CATEGORY".equals(kind)) {
            String target = str(data, "target", 500);
            if (target.startsWith("product:"))
                s.must(
                        "SELECT id FROM mall_product WHERE id=? AND archived=0 AND kind='DIGITAL'",
                        target.substring("product:".length()));
            if (!target.isBlank()
                    && !target.matches("(product|topic|category):[a-zA-Z0-9_-]{1,64}"))
                url(target, false);
            if ("BANNER".equals(kind)) {
                url(required(data, "image", 500), true);
                number(data, "seconds", 2, 60);
            }
        }
        if ("TOPIC".equals(kind)) {
            var blocks = s.list(data.get("blocks"));
            if (blocks == null || blocks.size() > 60) throw problem("专题模块数量无效");
            for (var block : blocks) {
                String type = choice(required(block, "type", 16), "text", "image", "product");
                String value = required(block, "value", type.equals("text") ? 2000 : 500);
                if (type.equals("image")) url(value, true);
                if (type.equals("product"))
                    s.must(
                            "SELECT id FROM mall_product WHERE id=? AND archived=0 AND"
                                    + " kind='DIGITAL'",
                            value);
            }
        }
        if ("ROLE".equals(kind)) {
            if (!(data.get("permissions") instanceof List<?> perms) || perms.isEmpty())
                throw problem("请选择岗位权限");
            for (Object p : perms)
                choice(p.toString(), "GOODS", "CONTENT", "ORDERS", "FINANCE", "SUPPORT", "SYSTEM");
        }
        s.db.update(
                """
INSERT INTO mall_config(kind,id,title,sort_no,enabled,data) VALUES(?,?,?,?,?,?)
ON DUPLICATE KEY UPDATE title=VALUES(title),sort_no=VALUES(sort_no),enabled=VALUES(enabled),data=VALUES(data)
""",
                kind,
                id,
                title,
                number(b, "sort_no", 0, 100000),
                yes(b.get("enabled")),
                s.json(data));
        s.audit(u, "CONFIG_" + kind, id, title);
        return id;
    }

    @Transactional
    public void deleteConfig(long u, String kind, String id) {
        s.allow(u, permission(kind));
        if (kind.equals("RULE")) throw problem("商城必须保留积分规则");
        if (kind.equals("CATEGORY")
                && s.one("SELECT id FROM mall_product WHERE category=? AND published=1 LIMIT 1", id)
                        != null) throw problem("请先移动该分类的在售商品");
        s.db.update("DELETE FROM mall_config WHERE kind=? AND id=?", kind, id);
        if (kind.equals("ROLE")) s.db.update("DELETE FROM mall_operator WHERE role_id=?", id);
        s.audit(u, "REMOVE_" + kind, id, "删除配置");
    }

    @Transactional
    public void operator(long u, Map<String, Object> b) {
        s.allow(u, "SYSTEM");
        String username = required(b, "username", 64);
        var account = s.one("SELECT id,super_admin FROM sys_user WHERE username=?", username);
        if (account == null) {
            var dto = new SysUserDTO();
            dto.setUsername(username);
            dto.setPassword(required(b, "password", 128));
            users.save(dto);
            account = s.must("SELECT id,super_admin FROM sys_user WHERE username=?", username);
        }
        if (yes(account.get("super_admin"))) throw problem("平台超级管理员由原账号系统管理");
        Object target = account.get("id");
        var roles = b.get("roles");
        if (!(roles instanceof List<?> ids)) throw problem("请选择运营角色");
        s.db.update("DELETE FROM mall_operator WHERE user_id=?", target);
        if (yes(b.get("enabled")))
            for (Object r : ids) {
                s.must("SELECT id FROM mall_config WHERE kind='ROLE' AND id=? AND enabled=1", r);
                s.db.update("INSERT INTO mall_operator(user_id,role_id) VALUES(?,?)", target, r);
            }
        s.audit(u, "OPERATOR", target.toString(), yes(b.get("enabled")) ? "配置商城岗位" : "停用商城运营权限");
    }

    List<Map<String, Object>> searchOrders(long u, Map<String, String> p, boolean export) {
        s.allow(u, "ORDERS", "FINANCE", "SUPPORT");
        var sql =
                new StringBuilder(
                        "SELECT o.id,CAST(o.user_id AS CHAR)"
                            + " user_id,o.status,o.points,o.cents,o.discount_cents,o.channel,o.trade_id,o.created_at,o.paid_at"
                            + " FROM mall_order o JOIN sys_user a ON a.id=o.user_id WHERE 1=1 ");
        var args = new ArrayList<>();
        for (var spec :
                List.of(
                        List.of("id", "o.id=?"),
                        List.of("account", "a.username=?"),
                        List.of("status", "o.status=?"),
                        List.of("start", "o.created_at>=?"),
                        List.of("end", "o.created_at<DATE_ADD(?,INTERVAL 1 DAY)"))) {
            String v = p.getOrDefault(spec.getFirst(), "").trim();
            if (!v.isBlank()) {
                sql.append(" AND ").append(spec.get(1));
                args.add(v);
            }
        }
        sql.append(" ORDER BY o.created_at DESC,o.id LIMIT ? OFFSET ?");
        args.add(export ? 5000 : 40);
        args.add(
                Math.max(0, Integer.parseInt(p.getOrDefault("page", "1")) - 1)
                        * (export ? 5000 : 40));
        var rows = s.db.queryForList(sql.toString(), args.toArray());
        rows.forEach(r -> privacy.openField(r, "trade_id"));
        return rows;
    }

    Map<String, Object> stats(long u, String period, String start, String end) {
        s.allow(u, "FINANCE", "CONTENT", "SYSTEM");
        LocalDate first = LocalDate.parse(start), until = LocalDate.parse(end).plusDays(1);
        if (!first.isBefore(until) || first.plusYears(3).isBefore(until))
            throw problem("请选择三年以内的日期范围");
        String fmt =
                switch (period) {
                    case "week" -> "%x-W%v";
                    case "month" -> "%Y-%m";
                    default -> "%Y-%m-%d";
                };
        var result = new LinkedHashMap<String, Object>();
        result.put(
                "trade",
                s.db.queryForList(
                        "SELECT DATE_FORMAT(created_at,?) period,COUNT(*) orders,COUNT(paid_at)"
                                + " paid,COALESCE(SUM(IF(paid_at IS NULL,0,cents)),0)"
                                + " sales,COALESCE(ROUND(AVG(IF(paid_at IS NULL,NULL,cents))),0)"
                                + " avg_cents,COUNT(DISTINCT IF(paid_at IS NULL,NULL,user_id))"
                                + " buyers,COUNT(DISTINCT IF(EXISTS(SELECT 1 FROM mall_after_sale a"
                                + " WHERE a.order_id=o.id AND a.status='DONE'),o.id,NULL)) refunded"
                                + " FROM mall_order o WHERE created_at>=? AND created_at<? GROUP BY"
                                + " period ORDER BY period",
                        fmt,
                        first,
                        until));
        result.put(
                "products",
                s.db.queryForList(
                        "SELECT i.title,p.category,i.mode,SUM(i.qty) qty FROM mall_order_item i"
                                + " JOIN mall_order o ON o.id=i.order_id JOIN mall_product p ON"
                                + " p.id=i.product_id WHERE o.paid_at>=? AND o.paid_at<? GROUP BY"
                                + " i.title,p.category,i.mode ORDER BY qty DESC",
                        first,
                        until));
        result.put(
                "points",
                s.db.queryForList(
                        "SELECT kind,SUM(delta) amount FROM mall_ledger WHERE created_at>=? AND"
                                + " created_at<? GROUP BY kind",
                        first,
                        until));
        result.put(
                "remaining",
                s.must("SELECT COALESCE(SUM(available),0) n FROM mall_lot WHERE expires_at>NOW()")
                        .get("n"));
        result.put(
                "traffic",
                s.must(
                        "SELECT COUNT(DISTINCT user_id) uv,COALESCE(SUM(views),0) pv FROM"
                                + " mall_visit WHERE day_key>=? AND day_key<?",
                        first,
                        until));
        result.put(
                "customers",
                s.must(
                        "SELECT COUNT(*) buyers,COALESCE(SUM(n>1),0)"
                            + " returning_buyers,COALESCE(SUM(n>0),0) paid_buyers FROM (SELECT"
                            + " user_id,COUNT(paid_at) n FROM mall_order WHERE created_at>=? AND"
                            + " created_at<? GROUP BY user_id) t",
                        first,
                        until));
        result.put(
                "issued",
                s.must(
                                "SELECT COALESCE(SUM(delta),0) amount FROM mall_ledger WHERE kind"
                                        + " IN ('EARN','ADJUST') AND delta>0 AND created_at>=? AND"
                                        + " created_at<?",
                                first,
                                until)
                        .get("amount"));
        return result;
    }

    @Transactional(readOnly = true)
    public Map<String, Object> backup(long u) {
        s.allow(u, "SYSTEM");
        var snapshot = new LinkedHashMap<String, Object>();
        for (String table :
                List.of(
                        "config",
                        "product",
                        "offer",
                        "stock_log",
                        "wallet",
                        "lot",
                        "ledger",
                        "allocation",
                        "order",
                        "order_item",
                        "after_sale",
                        "refund_work",
                        "cart",
                        "favorite",
                        "address",
                        "operator",
                        "review",
                        "visit",
                        "message",
                        "audit",
                        "reward_source",
                        "epoch",
                        "help_ticket")) {
            snapshot.put(table, s.db.queryForList("SELECT * FROM mall_" + table));
        }
        return Map.of(
                "version",
                1,
                "algorithm",
                "AES-256-GCM",
                "scope",
                "backup:v1",
                "ciphertext",
                privacy.seal(s.json(snapshot), "backup:v1"));
    }
}
