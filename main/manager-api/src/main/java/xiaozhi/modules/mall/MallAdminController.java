package xiaozhi.modules.mall;

import static xiaozhi.modules.mall.MallController.ok;
import static xiaozhi.modules.mall.MallStore.*;

import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;

import xiaozhi.common.utils.Result;

import java.time.LocalDate;
import java.util.*;

@RestController
@RequestMapping("/mall/admin")
public class MallAdminController {
    final MallStore s;
    final MallCatalog catalog;
    final MallOperations ops;
    final MallOrders orders;
    final MallWallet wallet;
    final MallPrivacy privacy;

    public MallAdminController(
            MallStore s,
            MallCatalog catalog,
            MallOperations ops,
            MallOrders orders,
            MallWallet wallet,
            MallPrivacy privacy) {
        this.privacy = privacy;
        this.s = s;
        this.catalog = catalog;
        this.ops = ops;
        this.orders = orders;
        this.wallet = wallet;
    }

    @org.springframework.beans.factory.annotation.Autowired private MallReadingBooks readingBooks;

    @PostMapping("/book-versions")
    public Result<Object> uploadBook(@RequestParam String title, @RequestParam String author,
            @RequestParam org.springframework.web.multipart.MultipartFile file) throws Exception {
        return MallController.ok(readingBooks.upload(user(), title, author, file));
    }

    @GetMapping("/products")
    public Result<Object> products(
            @RequestParam(defaultValue = "") String q, @RequestParam(defaultValue = "1") int page) {
        s.allow(user(), "GOODS");
        return ok(catalog.products(q, "", "", "rank", page, true, null));
    }

    @PostMapping("/products")
    public Result<Object> product(@RequestBody Map<String, Object> b) {
        return ok(catalog.saveProduct(user(), b));
    }

    @DeleteMapping("/products/{id}")
    public Result<Object> delete(@PathVariable String id) {
        catalog.deleteProduct(user(), id);
        return ok(true);
    }

    @GetMapping("/config/{kind}")
    public Result<Object> config(@PathVariable String kind) {
        s.allow(user(), MallOperations.permission(kind));
        return ok(catalog.settings(kind, true));
    }

    @PostMapping("/config/{kind}")
    public Result<Object> config(@PathVariable String kind, @RequestBody Map<String, Object> b) {
        return ok(ops.config(user(), kind, b));
    }

    @DeleteMapping("/config/{kind}/{id}")
    public Result<Object> remove(@PathVariable String kind, @PathVariable String id) {
        ops.deleteConfig(user(), kind, id);
        return ok(true);
    }

    @GetMapping("/stock")
    public Result<Object> stock() {
        s.allow(user(), "GOODS");
        return ok(
                Map.of(
                        "low",
                        s.db.queryForList(
                                "SELECT p.title,o.* FROM mall_offer o JOIN mall_product p ON"
                                    + " p.id=o.product_id WHERE o.enabled=1 AND p.published=1 AND"
                                    + " p.kind='DIGITAL' AND o.stock<=o.warning ORDER BY o.stock"
                                    + " LIMIT 300"),
                        "logs",
                        s.db.queryForList(
                                "SELECT * FROM mall_stock_log ORDER BY id DESC LIMIT 300")));
    }

    @GetMapping("/orders")
    public Result<Object> orders(@RequestParam Map<String, String> p) {
        return ok(ops.searchOrders(user(), p, false));
    }

    @GetMapping("/orders/export")
    public Result<Object> export(@RequestParam Map<String, String> p) {
        long u = user();
        s.allow(u, "FINANCE", "ORDERS");
        s.audit(u, "EXPORT", "orders", "按条件导出交易明细");
        return ok(ops.searchOrders(u, p, true));
    }

    @GetMapping("/orders/{id}")
    public Result<Object> order(@PathVariable String id) {
        return ok(orders.detail(user(), id, true));
    }

    @PostMapping("/orders/{id}/update")
    @Transactional
    public Result<Object> note(@PathVariable String id, @RequestBody Map<String, Object> b) {
        long u = user();
        s.allow(u, "ORDERS");
        if (b.containsKey("address")) throw problem("商城订单仅支持修改备注");
        s.must("SELECT id FROM mall_order WHERE id=? FOR UPDATE", id);
        s.db.update(
                "UPDATE mall_order SET staff_note=? WHERE id=?",
                privacy.optional(str(b, "note", 250), "order:" + id + ":staff_note"),
                id);
        s.audit(u, "ORDER_EDIT", id, "修改订单备注");
        return ok(true);
    }

    @PostMapping("/orders/{id}/close")
    @Transactional
    public Result<Object> close(@PathVariable String id) {
        long u = user();
        s.allow(u, "ORDERS");
        orders.cancel(
                MallOrders.owner(s.must("SELECT user_id FROM mall_order WHERE id=?", id)),
                id,
                false);
        s.audit(u, "CLOSE", id, "关闭待付款订单");
        return ok(true);
    }

    @GetMapping("/after")
    public Result<Object> after(@RequestParam(defaultValue = "1") int page) {
        s.allow(user(), "ORDERS", "FINANCE");
        return ok(
                s.db.queryForList(
                        MallOrders.AFTER_SALE_FIELDS
                                + " ORDER BY (status IN ('DONE','DENIED')),created_at DESC,id LIMIT"
                                + " 250 OFFSET ?",
                        Math.max(0L, (long) page - 1) * 250));
    }

    @PostMapping("/after/{id}")
    public Result<Object> decide(@PathVariable String id, @RequestBody Map<String, Object> b) {
        orders.decide(user(), id, b);
        return ok(true);
    }

    @GetMapping("/finance")
    public Result<Object> finance(@RequestParam String start, @RequestParam String end) {
        long u = user();
        s.allow(u, "FINANCE");
        var received =
                s.db.queryForList(
                        "SELECT id,channel,trade_id,cents,points,paid_at FROM mall_order WHERE"
                            + " paid_at>=? AND paid_at<DATE_ADD(?,INTERVAL 1 DAY) ORDER BY paid_at"
                            + " DESC",
                        LocalDate.parse(start),
                        LocalDate.parse(end));
        received.forEach(r -> privacy.openField(r, "trade_id"));
        s.audit(u, "FINANCE_VIEW", "transactions", start + " 至 " + end);
        return ok(
                Map.of(
                        "received",
                        received,
                        "returned",
                        s.db.queryForList(
                                "SELECT id,order_id,cents,reason,status,updated_at FROM"
                                    + " mall_refund_work WHERE updated_at>=? AND"
                                    + " updated_at<DATE_ADD(?,INTERVAL 1 DAY) ORDER BY updated_at"
                                    + " DESC",
                                LocalDate.parse(start),
                                LocalDate.parse(end))));
    }

    @GetMapping("/ledger")
    public Result<Object> ledger(@RequestParam Map<String, String> p) {
        s.allow(user(), "FINANCE", "SYSTEM", "SUPPORT");
        var sql =
                new StringBuilder(
                        "SELECT l.*,CAST(l.user_id AS CHAR) account,u.username FROM mall_ledger l"
                                + " LEFT JOIN sys_user u ON u.id=l.user_id WHERE 1=1");
        var values = new ArrayList<Object>();
        for (var field :
                List.of(
                        List.of("account", " AND (CAST(l.user_id AS CHAR)=? OR u.username=?)"),
                        List.of("kind", " AND l.kind=?"),
                        List.of("start", " AND l.created_at>=?"),
                        List.of("end", " AND l.created_at<DATE_ADD(?,INTERVAL 1 DAY)"))) {
            String v = p.getOrDefault(field.getFirst(), "");
            if (!v.isBlank()) {
                sql.append(field.get(1));
                values.add(v);
                if (field.getFirst().equals("account")) values.add(v);
            }
        }
        sql.append(" ORDER BY id DESC LIMIT 100 OFFSET ?");
        values.add(Math.max(0, Integer.parseInt(p.getOrDefault("page", "1")) - 1) * 100);
        return ok(s.db.queryForList(sql.toString(), values.toArray()));
    }

    @PostMapping("/adjust")
    public Result<Object> adjust(@RequestBody Map<String, Object> b) {
        long u = user();
        s.allow(u, "SYSTEM", "SUPPORT");
        String account = required(b, "account", 64);
        long target =
                ((Number)
                                s.must(
                                                "SELECT id FROM sys_user WHERE username=? OR"
                                                    + " CAST(id AS CHAR)=? ORDER BY username=? DESC"
                                                    + " LIMIT 1",
                                                account,
                                                account,
                                                account)
                                        .get("id"))
                        .longValue();
        int delta = number(b, "delta", -1000000, 1000000);
        if (delta == 0) throw problem("调整数量不能为零");
        wallet.adjust(u, target, delta, required(b, "reason", 170), required(b, "request", 64));
        return ok(true);
    }

    @GetMapping("/stats")
    public Result<Object> stats(
            @RequestParam String period, @RequestParam String start, @RequestParam String end) {
        return ok(ops.stats(user(), period, start, end));
    }

    @GetMapping("/operators")
    public Result<Object> operators() {
        s.allow(user(), "SYSTEM");
        return ok(
                s.db.queryForList(
                        "SELECT a.username,GROUP_CONCAT(o.role_id ORDER BY o.role_id) roles FROM"
                                + " mall_operator o JOIN sys_user a ON a.id=o.user_id GROUP BY"
                                + " a.username ORDER BY a.username"));
    }

    @PostMapping("/operators")
    public Result<Object> operator(@RequestBody Map<String, Object> b) {
        ops.operator(user(), b);
        return ok(true);
    }

    @GetMapping("/audit")
    public Result<Object> audit() {
        s.allow(user(), "SYSTEM");
        return ok(
                s.db.queryForList(
                        "SELECT a.id,COALESCE(u.username,CAST(a.actor AS CHAR))"
                            + " actor,a.action,a.target,a.description,a.created_at FROM mall_audit"
                            + " a LEFT JOIN sys_user u ON u.id=a.actor ORDER BY a.id DESC LIMIT"
                            + " 500"));
    }

    @GetMapping("/backup")
    public Result<Object> backup() {
        long u = user();
        s.allow(u, "SYSTEM");
        s.audit(u, "BACKUP", "mall", "导出加密商城数据快照");
        return ok(ops.backup(u));
    }

    @GetMapping("/help")
    public Result<Object> tickets() {
        s.allow(user(), "SUPPORT", "ORDERS");
        return ok(
                s.db.queryForList(
                        "SELECT id,question,answer,created_at FROM mall_help_ticket ORDER BY"
                                + " created_at DESC LIMIT 150"));
    }

    @PostMapping("/help/{id}")
    @Transactional
    public Result<Object> answer(@PathVariable String id, @RequestBody Map<String, Object> b) {
        long u = user();
        s.allow(u, "SUPPORT", "ORDERS");
        long target =
                MallOrders.owner(s.must("SELECT user_id FROM mall_help_ticket WHERE id=?", id));
        s.db.update(
                "UPDATE mall_help_ticket SET answer=? WHERE id=?", required(b, "answer", 1000), id);
        s.notice(target, "help:" + id, "你的商城咨询已收到回复。");
        s.audit(u, "HELP_REPLY", id, "回复咨询");
        return ok(true);
    }
}
