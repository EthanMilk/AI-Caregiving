package xiaozhi.modules.mall;

import static xiaozhi.modules.mall.MallStore.*;

import cn.hutool.core.text.csv.CsvUtil;

import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

import xiaozhi.common.utils.Result;

import java.io.*;
import java.nio.charset.*;
import java.time.LocalDate;
import java.util.*;

@RestController
@RequestMapping("/mall/admin/bills")
public class MallReconciliation {
    private final MallStore s;
    private final MallPayments payments;

    public MallReconciliation(MallStore s, MallPayments payments) {
        this.s = s;
        this.payments = payments;
    }

    @GetMapping
    public Result<Object> download(@RequestParam String channel, @RequestParam LocalDate day)
            throws Exception {
        long u = user();
        s.allow(u, "FINANCE");
        var bill = payments.bill(channel, day);
        s.audit(u, "BILL_DOWNLOAD", channel, day.toString());
        return MallController.ok(bill);
    }

    private static String clean(String v) {
        return v.strip().replaceFirst("^[\uFEFF\u0060]+", "").strip();
    }

    private static int column(List<String> names, String... options) {
        for (String t : options) {
            int i = names.indexOf(t);
            if (i >= 0) return i;
        }
        return -1;
    }

    @PostMapping
    public Result<Object> compare(
            @RequestParam String channel,
            @RequestParam LocalDate day,
            @RequestParam("file") MultipartFile file)
            throws IOException {
        long u = user();
        s.allow(u, "FINANCE");
        choice(channel, "WECHAT", "ALIPAY");
        if (file.getSize() > 16 * 1024 * 1024) throw problem("请按单日导入 16 MB 以内的交易明细 CSV");
        var bytes = file.getBytes();
        String body = new String(bytes, StandardCharsets.UTF_8);
        if (body.contains("\uFFFD")) body = new String(bytes, Charset.forName("GB18030"));
        var local = new LinkedHashMap<String, Integer>();
        var remote = new LinkedHashMap<String, Integer>();
        for (var o :
                s.db.queryForList(
                        "SELECT id,cents FROM mall_order WHERE channel=? AND paid_at>=? AND"
                                + " paid_at<DATE_ADD(?,INTERVAL 1 DAY)",
                        channel,
                        day,
                        day)) local.put(o.get("id").toString(), num(o.get("cents")));
        for (var r :
                s.db.queryForList(
                        "SELECT w.id,w.cents FROM mall_refund_work w JOIN mall_order o ON"
                                + " o.id=w.order_id WHERE o.channel=? AND w.status='DONE' AND"
                                + " w.updated_at>=? AND w.updated_at<DATE_ADD(?,INTERVAL 1 DAY)",
                        channel,
                        day,
                        day)) local.put(r.get("id").toString(), -num(r.get("cents")));
        int order = -1, amount = -1, refund = -1, refundAmount = -1;
        for (var row : CsvUtil.getReader().read(new StringReader(body))) {
            var v = row.getRawList().stream().map(MallReconciliation::clean).toList();
            if (order < 0) {
                order = column(v, "商户订单号", "商户订单编号", "商户交易号", "订单号", "order_id");
                if (order < 0) continue;
                amount = column(v, "订单金额", "订单金额（元）", "订单金额(元)", "应结订单金额", "总金额", "金额", "amount");
                if (amount < 0) throw problem("未找到交易金额列");
                refund = column(v, "商户退款单号", "商家退款单号", "商户退款订单号", "退款批次号/请求号", "refund_id");
                refundAmount = column(v, "申请退款金额", "退款金额", "退款金额（元）", "refund_amount");
                continue;
            }
            if (v.size() <= Math.max(order, amount)) continue;
            String no = v.get(order);
            if (no.isBlank() || no.startsWith("总") || no.startsWith("#")) continue;
            boolean isRefund =
                    refund >= 0
                            && refund < v.size()
                            && !v.get(refund).isBlank()
                            && !"0".equals(v.get(refund));
            String k = isRefund ? v.get(refund) : no;
            String val =
                    isRefund && refundAmount >= 0 && refundAmount < v.size()
                            ? v.get(refundAmount)
                            : v.get(amount);
            try {
                int cents = MallPayments.cents(val.replace(",", ""));
                remote.merge(k, isRefund ? -Math.abs(cents) : cents, Math::addExact);
            } catch (NumberFormatException e) {
                continue;
            }
        }
        if (order < 0) throw problem("请解压并上传渠道交易明细 CSV");
        var ids = new LinkedHashSet<>(local.keySet());
        ids.addAll(remote.keySet());
        var differences = new ArrayList<Map<String, Object>>();
        int matched = 0;
        for (String id : ids) {
            Integer l = local.get(id), r = remote.get(id);
            if (Objects.equals(l, r)) {
                matched++;
                continue;
            }
            var d = new LinkedHashMap<String, Object>();
            d.put("id", id);
            d.put("local", l);
            d.put("channel", r);
            differences.add(d);
        }
        s.audit(u, "BILL_COMPARE", channel, day + "　差异 " + differences.size());
        return MallController.ok(Map.of("matched", matched, "differences", differences));
    }
}
