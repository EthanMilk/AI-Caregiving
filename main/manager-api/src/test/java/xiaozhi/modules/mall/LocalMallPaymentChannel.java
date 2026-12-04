package xiaozhi.modules.mall;

import org.springframework.context.annotation.Primary;
import org.springframework.context.annotation.Profile;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Service;

import java.util.Map;

/**
 * Only loaded from test-classes in the private acceptance JVM. Real notification verification is
 * inherited.
 */
@Service
@Primary
@Profile("mall-local-acceptance")
public class LocalMallPaymentChannel extends MallPayments {
    public LocalMallPaymentChannel(Environment env, MallStore s, MallOrders orders) {
        super(env, s, orders);
    }

    @Override
    public Map<String, Object> begin(
            long user, String order, String channel, boolean mobile, boolean app, String ip)
            throws Exception {
        orders.beginPayment(user, order, channel);
        return mobile
                ? Map.of("url", returnPath(order, app))
                : Map.of("qr", qr("mall-acceptance:" + channel + ":" + order));
    }

    @Override
    void reconcile(Map<String, Object> order) {
        /* The test gateway sends signed notifications. */
    }

    @Override
    void refund(Map<String, Object> job) {
        orders.refundDone(job.get("id").toString());
    }
}
