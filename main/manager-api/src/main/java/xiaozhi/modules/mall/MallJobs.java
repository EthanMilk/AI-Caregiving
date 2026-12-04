package xiaozhi.modules.mall;

import jakarta.annotation.PreDestroy;

import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

import java.util.concurrent.*;

@Component
@ConditionalOnProperty(name = "mall.workers.enabled", havingValue = "true", matchIfMissing = true)
public class MallJobs {
    private final MallStore s;
    private final MallGrowth growth;
    private final MallWallet wallet;
    private final MallOrders orders;
    private final MallPayments pay;
    private final MallDelivery delivery;
    private final ScheduledExecutorService pool =
            Executors.newScheduledThreadPool(
                    4,
                    r -> {
                        Thread t = new Thread(r, "mall-background");
                        t.setDaemon(true);
                        return t;
                    });

    public MallJobs(
            MallStore s,
            MallGrowth growth,
            MallWallet wallet,
            MallOrders orders,
            MallPayments pay,
            MallDelivery delivery) {
        this.s = s;
        this.growth = growth;
        this.wallet = wallet;
        this.orders = orders;
        this.pay = pay;
        this.delivery = delivery;
    }

    interface Work {
        void run() throws Exception;
    }

    private void safe(String job, Work work) {
        try {
            work.run();
        } catch (Exception e) {
            LoggerFactory.getLogger(MallJobs.class)
                    .warn("Mall job {} deferred ({})", job, e.getClass().getSimpleName());
        }
    }

    @EventListener(ApplicationReadyEvent.class)
    public void start() {
        pool.scheduleWithFixedDelay(() -> safe("orders", this::expire), 1, 2, TimeUnit.SECONDS);
        pool.scheduleWithFixedDelay(() -> safe("payments", this::payments), 2, 3, TimeUnit.SECONDS);
        pool.scheduleWithFixedDelay(
                () -> safe("growth", growth::reconcile), 2, 4, TimeUnit.SECONDS);
        pool.scheduleWithFixedDelay(
                () -> safe("points", this::expiryAlerts), 5, 60, TimeUnit.SECONDS);
        pool.scheduleWithFixedDelay(
                () -> safe("push", delivery::dispatch), 5, 10, TimeUnit.SECONDS);
    }

    void expire() {
        for (var o :
                s.db.queryForList(
                        "SELECT id,user_id FROM mall_order WHERE status='PENDING' AND"
                                + " expires_at<=NOW(3) ORDER BY expires_at LIMIT 100"))
            safe(
                    "order-timeout",
                    () -> orders.cancel(MallOrders.owner(o), o.get("id").toString(), true));
    }

    void payments() {
        for (var row :
                s.db.queryForList(
                        "SELECT id,channel FROM mall_order WHERE channel IS NOT NULL AND trade_id"
                            + " IS NULL AND next_query<=NOW(3) AND (status='PENDING' OR"
                            + " (status='CANCELLED' AND closed_at>DATE_SUB(NOW(),INTERVAL 1 DAY)))"
                            + " ORDER BY next_query LIMIT 20")) {
            if (s.db.update(
                            "UPDATE mall_order SET next_query=DATE_ADD(NOW(),INTERVAL"
                                    + " IF(status='CANCELLED',600,5) SECOND) WHERE id=? AND"
                                    + " next_query<=NOW(3)",
                            row.get("id"))
                    == 1) safe("payment-query", () -> pay.reconcile(row));
        }
        for (var job :
                s.db.queryForList(
                        "SELECT w.*,o.channel,o.cents original_cash FROM mall_refund_work w JOIN"
                            + " mall_order o ON o.id=w.order_id WHERE w.status IN"
                            + " ('PENDING','SUBMITTED') AND w.updated_at<DATE_SUB(NOW(3),INTERVAL 4"
                            + " SECOND) ORDER BY w.updated_at LIMIT 20")) {
            if (s.db.update(
                            "UPDATE mall_refund_work SET updated_at=NOW(3) WHERE id=? AND"
                                    + " updated_at=?",
                            job.get("id"),
                            job.get("updated_at"))
                    == 1) safe("refund", () -> pay.refund(job));
        }
    }

    void expiryAlerts() {
        for (Long u :
                s.db.queryForList(
                        "SELECT DISTINCT user_id FROM mall_lot WHERE available>0 AND"
                                + " expires_at<=NOW() LIMIT 150",
                        Long.class)) wallet.overview(u);
        s.db.update(
                """
INSERT IGNORE INTO mall_message(user_id,source_key,body)
SELECT DISTINCT user_id,CONCAT('expiry:',CURRENT_DATE),'部分积分将在 7 天内到期，请查看积分明细。'
FROM mall_lot WHERE available>0 AND expires_at>NOW() AND expires_at<=DATE_ADD(NOW(),INTERVAL 7 DAY)
""");
        s.db.update("DELETE FROM mall_mobile_ticket WHERE expires_at<NOW()");
        s.db.update("DELETE FROM mall_mobile_session WHERE expires_at<NOW()");
    }

    @PreDestroy
    public void close() {
        pool.shutdownNow();
    }
}
