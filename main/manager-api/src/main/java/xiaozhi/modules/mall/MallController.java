package xiaozhi.modules.mall;

import static xiaozhi.modules.mall.MallStore.*;

import jakarta.servlet.http.HttpServletRequest;

import org.springframework.http.*;
import org.springframework.web.bind.annotation.*;

import xiaozhi.common.utils.Result;
import xiaozhi.modules.education.EducationService;
import xiaozhi.modules.security.user.SecurityUser;

import java.util.*;

@RestController
@RequestMapping("/mall")
public class MallController {
    final MallStore s;
    final MallWallet wallet;
    final MallCatalog catalog;
    final MallCheckout checkout;
    final MallOrders orders;
    final MallPayments payments;
    final MallMobileSession mobile;
    final EducationService education;

    public MallController(
            MallStore s,
            MallWallet wallet,
            MallCatalog catalog,
            MallCheckout checkout,
            MallOrders orders,
            MallPayments payments,
            MallMobileSession mobile,
            EducationService education) {
        this.s = s;
        this.wallet = wallet;
        this.catalog = catalog;
        this.checkout = checkout;
        this.orders = orders;
        this.payments = payments;
        this.mobile = mobile;
        this.education = education;
    }

    static Result<Object> ok(Object value) {
        return new Result<>().ok(value);
    }

    @org.springframework.beans.factory.annotation.Value("${mall.web-entry:}")
    private String webEntry;

    @GetMapping("/home")
    public Result<Object> home(@RequestParam(defaultValue = "false") boolean catalogPage) {
        long u = user();
        var result = new LinkedHashMap<String, Object>();
        result.put("webEntry", webEntry.isBlank() ? "" : url(webEntry, false));
        result.put("wallet", wallet.overview(u));
        result.put("categories", catalog.settings("CATEGORY", false));
        result.put("banners", catalog.settings("BANNER", false));
        result.put("promos", catalog.settings("PROMO", false));
        var recommended = catalog.settings("RECOMMEND", false);
        result.put("recommend", recommended);
        var featured =
                recommended.stream()
                        .filter(
                                r ->
                                        "featured"
                                                .equals(
                                                        s.obj(r.get("data"))
                                                                .getOrDefault(
                                                                        "placement", "featured")))
                        .findFirst();
        var config = featured.map(r -> s.obj(r.get("data"))).orElseGet(Map::of);
        String sort = Objects.toString(config.get("sort"), "rank"),
                category = Objects.toString(config.get("category"), "");
        result.put("catalogSort", sort);
        result.put("catalogCategory", category);
        result.put("catalogTitle", featured.map(r -> r.get("title")).orElse("全部商品"));
        if (catalogPage)
            result.put("firstProducts", catalog.products("", category, "", sort, 1, false, null));
        result.put("permissions", s.permissions(u));
        result.put(
                "channels",
                Map.of("WECHAT", payments.ready("WECHAT"), "ALIPAY", payments.ready("ALIPAY")));
        result.put(
                "unread",
                s.must("SELECT COUNT(*) n FROM mall_message WHERE user_id=? AND is_read=0", u)
                        .get("n"));
        return ok(result);
    }

    @PostMapping("/visit")
    public Result<Object> visit() {
        s.db.update(
                "INSERT INTO mall_visit(user_id,day_key,views) VALUES(?,CURRENT_DATE,1) ON"
                        + " DUPLICATE KEY UPDATE views=views+1",
                user());
        return ok(true);
    }

    @GetMapping("/products")
    public Result<Object> products(
            @RequestParam(defaultValue = "") String q,
            @RequestParam(defaultValue = "") String category,
            @RequestParam(defaultValue = "") String mode,
            @RequestParam(defaultValue = "rank") String sort,
            @RequestParam(defaultValue = "1") int page,
            @RequestParam(defaultValue = "false") boolean favorites) {
        long u = user();
        return ok(catalog.products(q, category, mode, sort, page, false, favorites ? u : null));
    }

    @GetMapping("/products/{id}")
    public Result<Object> product(
            @PathVariable String id, @RequestParam(defaultValue = "false") boolean detail) {
        long u = user();
        var product = catalog.product(u, id);
        if (detail) {
            product.put("wallet", wallet.overview(u));
            product.put(
                    "related",
                    catalog
                            .products(
                                    "",
                                    product.get("category").toString(),
                                    "",
                                    "rank",
                                    1,
                                    false,
                                    null)
                            .stream()
                            .filter(p -> !id.equals(p.get("id")))
                            .limit(3)
                            .toList());
        }
        return ok(product);
    }

    @PostMapping("/products/{id}/favorite")
    public Result<Object> favorite(@PathVariable String id, @RequestBody Map<String, Object> b) {
        long u = user();
        if (yes(b.get("enabled"))) {
            s.must(
                    "SELECT id FROM mall_product WHERE id=? AND published=1 AND archived=0 AND"
                        + " kind='DIGITAL'",
                    id);
            s.db.update("INSERT IGNORE INTO mall_favorite(user_id,product_id) VALUES(?,?)", u, id);
        } else s.db.update("DELETE FROM mall_favorite WHERE user_id=? AND product_id=?", u, id);
        return ok(true);
    }

    @GetMapping("/topics/{id}")
    public Result<Object> topic(@PathVariable String id) {
        return ok(
                catalog.settings("TOPIC", false).stream()
                        .filter(t -> id.equals(t.get("id")))
                        .findFirst()
                        .orElseThrow(() -> problem("专题尚未开放")));
    }

    @GetMapping("/wallet")
    public Result<Object> wallet(@RequestParam(defaultValue = "1") int page) {
        long u = user();
        return ok(Map.of("overview", wallet.overview(u), "ledger", wallet.ledger(u, page)));
    }

    @GetMapping("/cart")
    public Result<Object> cart() {
        return ok(catalog.cart(user()));
    }

    @PostMapping("/cart")
    public Result<Object> cart(@RequestBody Map<String, Object> b) {
        catalog.cart(user(), b);
        return ok(true);
    }

    @PostMapping("/quote")
    public Result<Object> quote(@RequestBody Map<String, Object> b) {
        return ok(checkout.preview(user(), b));
    }

    @PostMapping("/orders")
    public Result<Object> order(@RequestBody Map<String, Object> b) {
        return ok(checkout.submit(user(), b));
    }

    @GetMapping("/orders")
    public Result<Object> list(
            @RequestParam(defaultValue = "") String state,
            @RequestParam(defaultValue = "1") int page) {
        return ok(orders.list(user(), state, page));
    }

    @GetMapping("/orders/{id}")
    public Result<Object> detail(@PathVariable String id) {
        return ok(orders.detail(user(), id, false));
    }

    @PostMapping("/orders/{id}/cancel")
    public Result<Object> cancel(@PathVariable String id) {
        orders.cancel(user(), id, false);
        return ok(true);
    }

    @PostMapping("/orders/{id}/pay")
    public Result<Object> pay(
            @PathVariable String id, @RequestBody Map<String, Object> b, HttpServletRequest req)
            throws Exception {
        return ok(
                payments.begin(
                        user(),
                        id,
                        required(b, "channel", 16),
                        yes(b.get("mobile")),
                        yes(b.get("app")),
                        req.getRemoteAddr()));
    }

    @PostMapping("/orders/{id}/review")
    public Result<Object> review(@PathVariable String id, @RequestBody Map<String, Object> b) {
        orders.review(user(), id, b);
        return ok(true);
    }

    @PostMapping("/orders/{id}/after")
    public Result<Object> after(@PathVariable String id, @RequestBody Map<String, Object> b) {
        return ok(orders.apply(user(), id, b));
    }

    @GetMapping("/messages")
    public Result<Object> messages() {
        return ok(
                s.db.queryForList(
                        "SELECT id,body,is_read,created_at FROM mall_message WHERE user_id=? ORDER"
                                + " BY id DESC LIMIT 150",
                        user()));
    }

    @PostMapping("/messages/read")
    public Result<Object> seen() {
        s.db.update("UPDATE mall_message SET is_read=1 WHERE user_id=?", user());
        return ok(true);
    }

    @GetMapping("/help")
    public Result<Object> help() {
        return ok(
                Map.of(
                        "help",
                        catalog.settings("HELP", false),
                        "tickets",
                        s.db.queryForList(
                                "SELECT question,answer,created_at FROM mall_help_ticket WHERE"
                                        + " user_id=? ORDER BY created_at DESC LIMIT 50",
                                user())));
    }

    @PostMapping("/help")
    public Result<Object> ask(@RequestBody Map<String, Object> b) {
        s.db.update(
                "INSERT INTO mall_help_ticket(id,user_id,question) VALUES(?,?,?)",
                id(),
                user(),
                required(b, "question", 500));
        return ok(true);
    }

    @PostMapping("/push")
    public Result<Object> push(@RequestBody Map<String, Object> b) {
        String cid = required(b, "cid", 128);
        long u = user();
        if (yes(b.get("enabled")))
            s.db.update(
                    "INSERT INTO mall_push_device(cid,user_id) VALUES(?,?) ON DUPLICATE KEY UPDATE"
                            + " user_id=VALUES(user_id)",
                    cid,
                    u);
        else s.db.update("DELETE FROM mall_push_device WHERE cid=? AND user_id=?", cid, u);
        return ok(true);
    }

    @PostMapping("/mobile-ticket")
    public Result<Object> ticket() {
        return ok(mobile.ticket(user(), SecurityUser.getToken()));
    }

    @PostMapping("/mobile-exchange")
    public Result<Object> exchange(@RequestBody Map<String, Object> b) {
        return ok(mobile.exchange(required(b, "ticket", 64)));
    }

    @GetMapping("/permissions")
    public Result<Object> mallPermissions() {
        return ok(s.permissions(user()));
    }

    @GetMapping("/shelf/{child}/today-learning")
    public Result<Object> todayLearning(@PathVariable String child) {
        return ok(education.todayForMall(child));
    }

    @GetMapping("/shelf")
    public Result<Object> shelf() {
        return ok(education.readingChildren());
    }

    @GetMapping("/shelf/{child}")
    public Result<Object> books(
            @PathVariable String child, @RequestParam(defaultValue = "") String q) {
        return ok(education.books(child, q, "current"));
    }

    @GetMapping("/shelf/{child}/{book}")
    public Result<Object> read(
            @PathVariable String child,
            @PathVariable String book,
            @RequestParam(required = false) Integer index) {
        return ok(education.readWeb(child, book, index, "current"));
    }

    @PostMapping("/shelf/{child}/{book}")
    public Result<Object> position(
            @PathVariable String child,
            @PathVariable String book,
            @RequestBody Map<String, Object> b) {
        return ok(education.saveReadingWeb(child, book, b));
    }

    @PostMapping("/callback/wechat")
    public ResponseEntity<Void> wx(
            @RequestBody String body,
            @RequestHeader("Wechatpay-Serial") String serial,
            @RequestHeader("Wechatpay-Timestamp") String ts,
            @RequestHeader("Wechatpay-Nonce") String nonce,
            @RequestHeader("Wechatpay-Signature") String sign) {
        try {
            payments.notifyWechat(serial, ts, nonce, sign, body);
            return ResponseEntity.noContent().build();
        } catch (Exception e) {
            return ResponseEntity.status(400).build();
        }
    }

    @PostMapping(value = "/callback/alipay", produces = "text/plain")
    public ResponseEntity<String> ali(@RequestParam Map<String, String> p) {
        try {
            payments.notifyAlipay(p);
            return ResponseEntity.ok("success");
        } catch (Exception e) {
            return ResponseEntity.badRequest().body("failure");
        }
    }
}
