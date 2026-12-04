package xiaozhi.modules.mall;

import static xiaozhi.modules.mall.MallStore.*;

import com.alipay.api.*;
import com.alipay.api.internal.util.AlipaySignature;
import com.alipay.api.request.*;
import com.google.zxing.*;
import com.wechat.pay.java.core.RSAPublicKeyConfig;
import com.wechat.pay.java.core.notification.*;
import com.wechat.pay.java.service.billdownload.BillDownloadServiceExtension;
import com.wechat.pay.java.service.billdownload.model.BillType;
import com.wechat.pay.java.service.billdownload.model.GetTradeBillRequest;
import com.wechat.pay.java.service.payments.h5.H5Service;
import com.wechat.pay.java.service.payments.model.Transaction;
import com.wechat.pay.java.service.payments.nativepay.NativePayService;
import com.wechat.pay.java.service.payments.nativepay.model.*;
import com.wechat.pay.java.service.refund.RefundService;
import com.wechat.pay.java.service.refund.model.*;

import org.springframework.core.env.Environment;
import org.springframework.stereotype.Service;

import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.math.BigDecimal;
import java.nio.file.*;
import java.time.*;
import java.util.*;

import javax.imageio.ImageIO;

@Service
public class MallPayments {
    final Environment env;
    final MallStore s;
    final MallOrders orders;
    private volatile RSAPublicKeyConfig wx;
    private volatile AlipayClient ali;

    public MallPayments(Environment env, MallStore s, MallOrders orders) {
        this.env = env;
        this.s = s;
        this.orders = orders;
    }

    String prop(String name) {
        return env.getProperty("mall." + name, "").trim();
    }

    private String need(String key) {
        String v = prop(key);
        if (v.isEmpty()) throw problem("支付渠道尚未配置");
        return v;
    }

    boolean ready(String channel) {
        var keys =
                channel.equals("WECHAT")
                        ? List.of(
                                "wx.app-id",
                                "wx.merchant",
                                "wx.serial",
                                "wx.private-key-file",
                                "wx.public-key-file",
                                "wx.public-key-id",
                                "wx.api-key",
                                "notify-base")
                        : List.of(
                                "ali.app-id",
                                "ali.seller",
                                "ali.private-key-file",
                                "ali.public-key-file",
                                "notify-base");
        return keys.stream().allMatch(k -> !prop(k).isBlank());
    }

    private synchronized RSAPublicKeyConfig wx() {
        if (wx == null)
            wx =
                    new RSAPublicKeyConfig.Builder()
                            .merchantId(need("wx.merchant"))
                            .merchantSerialNumber(need("wx.serial"))
                            .privateKeyFromPath(need("wx.private-key-file"))
                            .publicKeyFromPath(need("wx.public-key-file"))
                            .publicKeyId(need("wx.public-key-id"))
                            .apiV3Key(need("wx.api-key"))
                            .build();
        return wx;
    }

    private String pem(String key) throws Exception {
        return Files.readString(Path.of(need(key)))
                .replaceAll("-----[^-]+-----", "")
                .replaceAll("\\s", "");
    }

    private synchronized AlipayClient ali() throws Exception {
        if (ali == null)
            ali =
                    new DefaultAlipayClient(
                            "true".equals(prop("ali.sandbox"))
                                    ? "https://openapi-sandbox.dl.alipaydev.com/gateway.do"
                                    : "https://openapi.alipay.com/gateway.do",
                            need("ali.app-id"),
                            pem("ali.private-key-file"),
                            "json",
                            "UTF-8",
                            pem("ali.public-key-file"),
                            "RSA2");
        return ali;
    }

    private String callback(String channel) {
        return url(need("notify-base").replaceAll("/+$", "") + "/mall/callback/" + channel, false);
    }

    String returnPath(String id, boolean app) {
        return url(
                need("notify-base").replaceAll("/+$", "")
                        + "/mall-ui/return/"
                        + id
                        + "?surface="
                        + (app ? "app" : "web"),
                false);
    }

    String destination(String id, boolean app) {
        if (!id.matches("[a-f0-9]{32}")) throw problem("订单链接无效");
        var base = java.net.URI.create(url(need("notify-base"), false));
        if (app)
            return base.toString().replaceAll("/+$", "")
                    + "/mall-ui/index.html#view=order&id="
                    + id;
        String portal = prop("web-entry");
        return (portal.isBlank()
                        ? base.getScheme() + "://" + base.getRawAuthority() + "/"
                        : url(portal, false))
                + "#/mall?view=order&id="
                + id;
    }

    static String money(int cents) {
        return BigDecimal.valueOf(cents, 2).toPlainString();
    }

    static int cents(String money) {
        return new BigDecimal(money).movePointRight(2).intValueExact();
    }

    String qr(String data) throws Exception {
        var bits = new MultiFormatWriter().encode(data, BarcodeFormat.QR_CODE, 245, 245);
        var image = new BufferedImage(245, 245, BufferedImage.TYPE_INT_RGB);
        for (int x = 0; x < 245; x++)
            for (int y = 0; y < 245; y++) image.setRGB(x, y, bits.get(x, y) ? 0x172340 : 0xffffff);
        var buf = new ByteArrayOutputStream();
        ImageIO.write(image, "png", buf);
        return "data:image/png;base64," + Base64.getEncoder().encodeToString(buf.toByteArray());
    }

    public Map<String, Object> begin(
            long u, String id, String channel, boolean mobile, boolean app, String ip)
            throws Exception {
        choice(channel, "WECHAT", "ALIPAY");
        if (!ready(channel)) throw problem("此支付渠道尚未开通，订单可在有效期内继续支付");
        var o = orders.beginPayment(u, id, channel);
        int amount = num(o.get("cents"));
        String expires = timestamp(o.get("expires_at")).atOffset(ZoneOffset.ofHours(8)).toString();
        if (channel.equals("WECHAT")) {
            if (mobile) {
                var p = new com.wechat.pay.java.service.payments.h5.model.PrepayRequest();
                p.setAppid(need("wx.app-id"));
                p.setMchid(need("wx.merchant"));
                p.setOutTradeNo(id);
                p.setTimeExpire(expires);
                p.setDescription("知识积分商城订单");
                p.setNotifyUrl(callback("wechat"));
                var a = new com.wechat.pay.java.service.payments.h5.model.Amount();
                a.setCurrency("CNY");
                a.setTotal(amount);
                p.setAmount(a);
                var scene = new com.wechat.pay.java.service.payments.h5.model.SceneInfo();
                var h = new com.wechat.pay.java.service.payments.h5.model.H5Info();
                h.setType("Wap");
                scene.setH5Info(h);
                scene.setPayerClientIp(ip);
                p.setSceneInfo(scene);
                String redirect =
                        java.net.URLEncoder.encode(
                                returnPath(id, app), java.nio.charset.StandardCharsets.UTF_8);
                String gateway = new H5Service.Builder().config(wx()).build().prepay(p).getH5Url();
                return Map.of(
                        "url",
                        gateway + (gateway.contains("?") ? "&" : "?") + "redirect_url=" + redirect);
            }
            var p = new PrepayRequest();
            p.setAppid(need("wx.app-id"));
            p.setMchid(need("wx.merchant"));
            p.setOutTradeNo(id);
            p.setTimeExpire(expires);
            p.setDescription("知识积分商城订单");
            p.setNotifyUrl(callback("wechat"));
            var a = new com.wechat.pay.java.service.payments.nativepay.model.Amount();
            a.setCurrency("CNY");
            a.setTotal(amount);
            p.setAmount(a);
            return Map.of(
                    "qr",
                    qr(new NativePayService.Builder().config(wx()).build().prepay(p).getCodeUrl()));
        }
        var data = new LinkedHashMap<String, Object>();
        data.put("out_trade_no", id);
        data.put("total_amount", money(amount));
        data.put("subject", "知识积分商城订单");
        data.put(
                "time_expire",
                timestamp(o.get("expires_at"))
                        .atZone(ZoneId.of("Asia/Shanghai"))
                        .format(
                                java.time.format.DateTimeFormatter.ofPattern(
                                        "yyyy-MM-dd HH:mm:ss")));
        if (mobile) {
            String back = returnPath(id, app);
            data.put("product_code", "QUICK_WAP_WAY");
            data.put("quit_url", back);
            var p = new AlipayTradeWapPayRequest();
            p.setBizContent(s.json(data));
            p.setNotifyUrl(callback("alipay"));
            p.setReturnUrl(back);
            return Map.of("url", ali().pageExecute(p, "GET").getBody());
        }
        var p = new AlipayTradePrecreateRequest();
        p.setBizContent(s.json(data));
        p.setNotifyUrl(callback("alipay"));
        var res = ali().execute(p);
        if (!res.isSuccess()) throw problem("支付宝暂未受理，请稍后重试");
        return Map.of("qr", qr(res.getQrCode()));
    }

    private void wechatPaid(Transaction t) {
        if (t.getTradeState() != Transaction.TradeStateEnum.SUCCESS) return;
        if (!need("wx.merchant").equals(t.getMchid())
                || !need("wx.app-id").equals(t.getAppid())
                || !"CNY".equals(t.getAmount().getCurrency())) throw problem("商户信息或币种不符");
        orders.paid(t.getOutTradeNo(), "WECHAT", t.getTransactionId(), t.getAmount().getTotal());
    }

    void notifyWechat(String serial, String ts, String nonce, String sign, String body) {
        if (Math.abs(Instant.now().getEpochSecond() - Long.parseLong(ts)) > 300)
            throw problem("支付通知已过期");
        var req =
                new RequestParam.Builder()
                        .serialNumber(serial)
                        .timestamp(ts)
                        .nonce(nonce)
                        .signature(sign)
                        .body(body)
                        .build();
        wechatPaid(new NotificationParser(wx()).parse(req, Transaction.class));
    }

    void notifyAlipay(Map<String, String> p) throws Exception {
        if (!"RSA2".equals(p.get("sign_type"))
                || !AlipaySignature.rsaCheckV1(p, pem("ali.public-key-file"), "UTF-8", "RSA2")
                || !need("ali.app-id").equals(p.get("app_id"))
                || !need("ali.seller").equals(p.get("seller_id"))) throw problem("支付宝通知校验失败");
        if (Set.of("TRADE_SUCCESS", "TRADE_FINISHED").contains(p.getOrDefault("trade_status", "")))
            orders.paid(
                    p.get("out_trade_no"),
                    "ALIPAY",
                    p.get("trade_no"),
                    cents(p.get("total_amount")));
    }

    void reconcile(Map<String, Object> order) throws Exception {
        String id = order.get("id").toString(),
                channel = Objects.toString(order.get("channel"), "");
        if (channel.isEmpty() || !ready(channel)) return;
        if (channel.equals("WECHAT")) {
            var req = new QueryOrderByOutTradeNoRequest();
            req.setMchid(need("wx.merchant"));
            req.setOutTradeNo(id);
            wechatPaid(
                    new NativePayService.Builder()
                            .config(wx())
                            .build()
                            .queryOrderByOutTradeNo(req));
        } else {
            var req = new AlipayTradeQueryRequest();
            req.setBizContent(s.json(Map.of("out_trade_no", id)));
            var a = ali().execute(req);
            if (a.isSuccess()
                    && id.equals(a.getOutTradeNo())
                    && Set.of("TRADE_SUCCESS", "TRADE_FINISHED").contains(a.getTradeStatus()))
                orders.paid(id, channel, a.getTradeNo(), cents(a.getTotalAmount()));
        }
    }

    void refund(Map<String, Object> job) throws Exception {
        String id = job.get("id").toString(), order = job.get("order_id").toString();
        int amount = num(job.get("cents"));
        if (!ready(job.get("channel").toString())) return;
        boolean complete;
        if ("WECHAT".equals(job.get("channel"))) {
            var svc = new RefundService.Builder().config(wx()).build();
            var q = new CreateRequest();
            q.setOutTradeNo(order);
            q.setOutRefundNo(id);
            var a = new AmountReq();
            a.setCurrency("CNY");
            a.setRefund((long) amount);
            a.setTotal(((Number) job.get("original_cash")).longValue());
            q.setAmount(a);
            Refund result;
            if ("SUBMITTED".equals(job.get("status"))) {
                var query = new QueryByOutRefundNoRequest();
                query.setOutRefundNo(id);
                result = svc.queryByOutRefundNo(query);
            } else {
                result = svc.create(q);
                s.db.update(
                        "UPDATE mall_refund_work SET status='SUBMITTED' WHERE id=? AND"
                                + " status='PENDING'",
                        id);
            }
            complete =
                    "SUCCESS".equals(String.valueOf(result.getStatus()))
                            && id.equals(result.getOutRefundNo())
                            && result.getAmount().getRefund() == (long) amount;
        } else {
            var q = new AlipayTradeRefundRequest();
            q.setBizContent(
                    s.json(
                            Map.of(
                                    "out_trade_no",
                                    order,
                                    "out_request_no",
                                    id,
                                    "refund_amount",
                                    money(amount))));
            var result = ali().execute(q);
            if (!result.isSuccess()) throw problem("支付宝退款待重试");
            var verify = new AlipayTradeFastpayRefundQueryRequest();
            verify.setBizContent(s.json(Map.of("out_trade_no", order, "out_request_no", id)));
            var a = ali().execute(verify);
            complete =
                    a.isSuccess()
                            && "REFUND_SUCCESS".equals(a.getRefundStatus())
                            && cents(a.getRefundAmount()) == amount;
        }
        if (complete) orders.refundDone(id);
    }

    Map<String, Object> bill(String channel, LocalDate day) throws Exception {
        choice(channel, "WECHAT", "ALIPAY");
        if (!ready(channel)) throw problem("商户账单渠道尚未配置");
        if (!day.isBefore(LocalDate.now(ZoneId.of("Asia/Shanghai")))) throw problem("请选择已结束的账单日");
        if (channel.equals("ALIPAY")) {
            var request = new AlipayDataDataserviceBillDownloadurlQueryRequest();
            request.setBizContent(
                    s.json(Map.of("bill_type", "trade", "bill_date", day.toString())));
            var result = ali().execute(request);
            if (!result.isSuccess()) throw problem("该日支付宝账单尚不可用");
            return Map.of(
                    "url",
                    url(result.getBillDownloadUrl().replaceFirst("^http:", "https:"), false));
        }
        var request = new GetTradeBillRequest();
        request.setBillType(BillType.ALL);
        request.setBillDate(day.toString());
        var file =
                new BillDownloadServiceExtension.Builder()
                        .config(wx())
                        .build()
                        .getTradeBill(request);
        try (var stream = file.getInputStream()) {
            byte[] bytes = stream.readNBytes(16 * 1024 * 1024 + 1);
            if (bytes.length > 16 * 1024 * 1024 || !file.verifyHash())
                throw problem("微信账单超出限制或校验失败");
            return Map.of("csv", new String(bytes, java.nio.charset.StandardCharsets.UTF_8));
        }
    }
}
