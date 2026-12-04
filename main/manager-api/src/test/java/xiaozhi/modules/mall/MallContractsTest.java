package xiaozhi.modules.mall;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.ObjectMapper;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.core.env.MapPropertySource;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.multipart.MultipartFile;

import xiaozhi.common.exception.RenException;
import xiaozhi.common.page.TokenDTO;
import xiaozhi.common.utils.Result;
import xiaozhi.modules.security.user.SecurityUser;

import java.net.URI;
import java.net.URLDecoder;
import java.nio.charset.Charset;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyPairGenerator;
import java.security.Signature;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.*;

class MallContractsTest {
    private static final String ORDER = "0123456789abcdef0123456789abcdef";

    @Test
    void operatorCannotPublishPhysicalGoodsOrAnEmptyDigitalDelivery() {
        var db = mock(JdbcTemplate.class);
        var store = spy(new MallStore(db, new ObjectMapper()));
        doReturn(Set.of("GOODS")).when(store).permissions(7L);
        when(db.queryForList(contains("kind='CATEGORY'"), eq("picture")))
                .thenReturn(List.of(Map.of("id", "picture")));
        var catalog = new MallCatalog(store);
        var product =
                new HashMap<String, Object>(
                        Map.of(
                                "category",
                                "picture",
                                "kind",
                                "PHYSICAL",
                                "published",
                                true,
                                "details",
                                Map.of("delivery", "https://example.test/book")));
        assertEquals(
                "商城仅支持虚拟商品",
                assertThrows(RenException.class, () -> catalog.saveProduct(7, product))
                        .getMessage());
        product.put("kind", "DIGITAL");
        product.put("details", Map.of());
        assertEquals(
                "请为虚拟商品填写交付链接",
                assertThrows(RenException.class, () -> catalog.saveProduct(7, product))
                        .getMessage());
    }

    @Test
    void legacyMixedOrderCannotPayAndASettledPaymentIsCompensated() {
        var db = mock(JdbcTemplate.class);
        var wallet = mock(MallWallet.class);
        var store = new MallStore(db, new ObjectMapper());
        var privacy = mock(MallPrivacy.class);
        var orders = new MallOrders(store, wallet, mock(MallCatalog.class), privacy);
        var pending =
                new HashMap<String, Object>(
                        Map.of(
                                "status",
                                "PENDING",
                                "points",
                                300,
                                "cents",
                                1200,
                                "channel",
                                "ALIPAY",
                                "expires_at",
                                java.sql.Timestamp.from(java.time.Instant.now().plusSeconds(300))));
        when(db.queryForList(startsWith("SELECT user_id FROM mall_order"), eq(ORDER)))
                .thenReturn(List.of(Map.of("user_id", 7L)));
        when(db.queryForList(contains("AND user_id=? FOR UPDATE"), eq(ORDER), eq(7L)))
                .thenReturn(List.of(pending));
        when(db.queryForList(startsWith("SELECT * FROM mall_order_item"), eq(ORDER)))
                .thenReturn(
                        List.of(
                                Map.of(
                                        "kind",
                                        "DIGITAL",
                                        "product_id",
                                        "audio",
                                        "mode",
                                        "MIXED",
                                        "qty",
                                        1),
                                Map.of(
                                        "kind",
                                        "PHYSICAL",
                                        "product_id",
                                        "book",
                                        "mode",
                                        "CASH",
                                        "qty",
                                        1)));
        when(privacy.index("trade", "trade:ALIPAY")).thenReturn("hash");
        when(privacy.seal("trade", "order:" + ORDER + ":trade_id")).thenReturn("encrypted");

        assertThrows(RenException.class, () -> orders.beginPayment(7, ORDER, "ALIPAY"));
        orders.paid(ORDER, "ALIPAY", "trade", 1200);
        pending.put("trade_hash", "hash");
        orders.paid(ORDER, "ALIPAY", "trade", 1200);
        verify(wallet, times(1)).restore(7, ORDER, 300, "cancel:" + ORDER, true);
        verify(wallet, never()).capture(anyLong(), anyString(), anyInt());
        verify(db, times(1))
                .update(
                        startsWith("INSERT INTO mall_refund_work"),
                        anyString(),
                        eq(ORDER),
                        eq(1200));
    }

    @Test
    void alipayWapSignsOrderAmountAndBothReturnAddresses(@TempDir Path temp) throws Exception {
        var generator = KeyPairGenerator.getInstance("RSA");
        generator.initialize(2048);
        var merchant = generator.generateKeyPair();
        var provider = generator.generateKeyPair();
        Path privateKey = temp.resolve("merchant"), publicKey = temp.resolve("provider");
        Files.writeString(
                privateKey, Base64.getEncoder().encodeToString(merchant.getPrivate().getEncoded()));
        Files.writeString(
                publicKey, Base64.getEncoder().encodeToString(provider.getPublic().getEncoded()));
        var env = new StandardEnvironment();
        env.getPropertySources()
                .addFirst(
                        new MapPropertySource(
                                "local",
                                Map.of(
                                        "mall.ali.sandbox",
                                        "true",
                                        "mall.ali.app-id",
                                        "2088000000000000",
                                        "mall.ali.seller",
                                        "seller",
                                        "mall.ali.private-key-file",
                                        privateKey.toString(),
                                        "mall.ali.public-key-file",
                                        publicKey.toString(),
                                        "mall.notify-base",
                                        "https://merchant.example.invalid/xiaozhi",
                                        "mall.web-entry",
                                        "https://portal.example.invalid/")));
        var orders = mock(MallOrders.class);
        when(orders.beginPayment(7, ORDER, "ALIPAY"))
                .thenReturn(
                        Map.of("cents", 1200, "expires_at", LocalDateTime.now().plusMinutes(15)));
        var store = new MallStore(mock(JdbcTemplate.class), new ObjectMapper());
        var payments = new MallPayments(env, store, orders);
        for (boolean app : List.of(true, false)) {
            var url =
                    URI.create(
                            payments.begin(7, ORDER, "ALIPAY", true, app, "127.0.0.1")
                                    .get("url")
                                    .toString());
            var fields = new TreeMap<String, String>();
            for (String pair : url.getRawQuery().split("&")) {
                String[] parts = pair.split("=", 2);
                fields.put(
                        URLDecoder.decode(parts[0], StandardCharsets.UTF_8),
                        URLDecoder.decode(parts[1], StandardCharsets.UTF_8));
            }
            assertEquals("alipay.trade.wap.pay", fields.get("method"));
            assertEquals(
                    "https://merchant.example.invalid/xiaozhi/mall/callback/alipay",
                    fields.get("notify_url"));
            String expected =
                    "https://merchant.example.invalid/xiaozhi/mall-ui/return/"
                            + ORDER
                            + "?surface="
                            + (app ? "app" : "web");
            assertEquals(expected, fields.get("return_url"));
            var business = store.obj(fields.get("biz_content"));
            assertEquals(ORDER, business.get("out_trade_no"));
            assertEquals("12.00", business.get("total_amount"));
            assertEquals(expected, business.get("quit_url"));
            assertEquals(
                    app
                            ? "https://merchant.example.invalid/xiaozhi/mall-ui/index.html#view=order&id="
                                    + ORDER
                            : "https://portal.example.invalid/#/mall?view=order&id=" + ORDER,
                    payments.destination(ORDER, app));
            byte[] signed = Base64.getDecoder().decode(fields.remove("sign"));
            String content =
                    String.join(
                            "&",
                            fields.entrySet().stream()
                                    .filter(e -> !e.getValue().isEmpty())
                                    .map(e -> e.getKey() + "=" + e.getValue())
                                    .toList());
            var verify = Signature.getInstance("SHA256withRSA");
            verify.initVerify(merchant.getPublic());
            verify.update(content.getBytes(StandardCharsets.UTF_8));
            assertTrue(verify.verify(signed));
        }
    }

    @Test
    void exportedChannelBillsMatchIncomeAndRefundAndReportMissingRows() throws Exception {
        var db = mock(JdbcTemplate.class);
        var day = LocalDate.of(2026, 11, 30);
        when(db.queryForList(startsWith("SELECT id,cents"), eq("ALIPAY"), eq(day), eq(day)))
                .thenReturn(List.of(Map.of("id", ORDER, "cents", 1200)));
        when(db.queryForList(startsWith("SELECT w.id"), eq("ALIPAY"), eq(day), eq(day)))
                .thenReturn(List.of(Map.of("id", "R1", "cents", 600)));
        var store = spy(new MallStore(db, new ObjectMapper()));
        doReturn(Set.of("FINANCE")).when(store).permissions(7);
        var reconciliation = new MallReconciliation(store, null);
        var csv = mock(MultipartFile.class);
        String head = "商户订单号,订单金额（元）,商户退款单号,退款金额\r\n";
        String paid = String.valueOf((char) 96) + ORDER + ",12.00,,\r\n";
        String refund = ORDER + ",12.00,R1,6.00\r\n";
        try (var session = mockStatic(SecurityUser.class)) {
            session.when(SecurityUser::getUserId).thenReturn(7L);
            for (var encoding : List.of(StandardCharsets.UTF_8, Charset.forName("GB18030"))) {
                when(csv.getBytes()).thenReturn((head + paid + refund).getBytes(encoding));
                var matched = store.obj(reconciliation.compare("ALIPAY", day, csv).getData());
                assertEquals(2, matched.get("matched"));
                assertEquals(List.of(), matched.get("differences"));
            }
            when(csv.getBytes()).thenReturn((head + paid).getBytes(StandardCharsets.UTF_8));
            var difference = store.obj(reconciliation.compare("ALIPAY", day, csv).getData());
            var rows = store.list(difference.get("differences"));
            assertEquals(1, rows.size());
            assertEquals("R1", rows.getFirst().get("id"));
            assertNull(rows.getFirst().get("channel"));
        }
    }

    @Test
    void ciphertextIsBoundToItsOwnerAndRecoverableWithTheSameKey(@TempDir Path temp) {
        var path = temp.resolve("data.key").toString();
        var first = new MallPrivacy(path);
        String text = "家长订单备注";
        String cipher = first.seal(text, "order:7:note");
        assertNotEquals(cipher, first.seal(text, "order:7:note"));
        assertEquals(text, new MallPrivacy(path).open(cipher, "order:7:note"));
        assertThrows(RenException.class, () -> first.open(cipher, "order:8:note"));
    }

    @Test
    void successfulLoginRewardsTheAuthenticatedAccountWithOneDailyEventId() {
        var store = mock(MallStore.class);
        var wallet = mock(MallWallet.class);
        when(store.one("SELECT user_id FROM sys_user_token WHERE token=?", "fixture"))
                .thenReturn(Map.of("user_id", 77L));
        var dto = new TokenDTO();
        dto.setToken("fixture");
        var growth = new MallGrowth(store, wallet);
        var success = new Result<TokenDTO>().ok(dto);
        growth.login(success);
        growth.login(success);
        verify(wallet, times(2))
                .reward(
                        eq(77L),
                        eq("login"),
                        eq("login:77:" + LocalDate.now(java.time.ZoneId.of("Asia/Shanghai"))),
                        eq("家长登录奖励"));
    }
}
