package xiaozhi.modules.mall;

import org.springframework.context.annotation.Primary;
import org.springframework.context.annotation.Profile;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Service;

import java.util.*;

/** Loopback transport fixture for the production push signing and dispatch code. */
@Service
@Primary
@Profile("mall-local-acceptance")
public class LocalMallDelivery extends MallDelivery {
    public LocalMallDelivery(MallStore s, Environment env) {
        super(s, env);
    }

    @Override
    Map<String, Object> post(String url, String body, String type, String token) throws Exception {
        var data = s.obj(body);
        if (url.endsWith("/auth")) {
            String ts = String.valueOf(data.get("timestamp"));
            if (!digest("SHA-256", "fixture-key" + ts + "fixture-secret").equals(data.get("sign")))
                throw new AssertionError("Push signature");
            return Map.of(
                    "code",
                    0,
                    "data",
                    Map.of(
                            "token",
                            "local-push",
                            "expire_time",
                            System.currentTimeMillis() + 3600000));
        }
        if (!url.endsWith("/push/single/cid")
                || !token.equals("local-push")
                || !data.containsKey("request_id")) throw new AssertionError("Push dispatch");
        return Map.of("code", 0);
    }
}
