package xiaozhi.modules.mall;

import static xiaozhi.modules.mall.MallStore.*;

import org.springframework.core.env.Environment;
import org.springframework.stereotype.Service;

import java.net.*;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.*;

@Service
public class MallDelivery {
    final MallStore s;
    final Environment env;
    final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5)).build();
    String pushToken = "";
    long expires;

    public MallDelivery(MallStore s, Environment env) {
        this.s = s;
        this.env = env;
    }

    String prop(String k) {
        return env.getProperty("mall." + k, "").trim();
    }

    static String digest(String algorithm, String text) throws Exception {
        return HexFormat.of()
                .formatHex(
                        MessageDigest.getInstance(algorithm)
                                .digest(text.getBytes(StandardCharsets.UTF_8)));
    }

    Map<String, Object> post(String url, String body, String type, String token) throws Exception {
        var b =
                HttpRequest.newBuilder(URI.create(url))
                        .timeout(Duration.ofSeconds(8))
                        .header("Content-Type", type);
        if (!token.isBlank()) b.header("token", token);
        var response =
                http.send(
                        b.POST(HttpRequest.BodyPublishers.ofString(body)).build(),
                        HttpResponse.BodyHandlers.ofString());
        if (response.statusCode() / 100 != 2) throw problem("外部服务暂不可用");
        return s.obj(response.body());
    }

    synchronized String token(String base) throws Exception {
        if (System.currentTimeMillis() + 60000 < expires) return pushToken;
        String ts = String.valueOf(System.currentTimeMillis()), key = prop("push.app-key");
        var resp =
                post(
                        base + "/auth",
                        s.json(
                                Map.of(
                                        "sign",
                                        digest("SHA-256", key + ts + prop("push.master-secret")),
                                        "timestamp",
                                        ts,
                                        "appkey",
                                        key)),
                        "application/json",
                        "");
        if (num(resp.get("code")) != 0) throw problem("推送鉴权失败");
        var d = s.obj(resp.get("data"));
        pushToken = required(d, "token", 300);
        expires = Long.parseLong(d.get("expire_time").toString());
        return pushToken;
    }

    void dispatch() throws Exception {
        String app = prop("push.app-id");
        if (app.isBlank() || prop("push.master-secret").isBlank()) return;
        String base = "https://restapi.getui.com/v2/" + app;
        for (var m :
                s.db.queryForList(
                        "SELECT id,user_id FROM mall_message WHERE pushed=0 ORDER BY id LIMIT"
                                + " 30")) {
            boolean delivered = true;
            for (String cid :
                    s.db.queryForList(
                            "SELECT cid FROM mall_push_device WHERE user_id=?",
                            String.class,
                            m.get("user_id"))) {
                String request = digest("SHA-256", m.get("id") + ":" + cid).substring(0, 32);
                var notification =
                        Map.of("title", "积分商城", "body", "你有一条新的商城消息", "click_type", "startapp");
                var payload =
                        Map.of(
                                "request_id",
                                request,
                                "audience",
                                Map.of("cid", List.of(cid)),
                                "push_message",
                                Map.of("notification", notification),
                                "push_channel",
                                Map.of(
                                        "ios",
                                        Map.of(
                                                "type",
                                                "notify",
                                                "aps",
                                                Map.of(
                                                        "alert",
                                                        Map.of(
                                                                "title",
                                                                "积分商城",
                                                                "body",
                                                                "你有一条新的商城消息"),
                                                        "sound",
                                                        "default")),
                                        "android",
                                        Map.of("ups", Map.of("notification", notification))));
                var res =
                        post(
                                base + "/push/single/cid",
                                s.json(payload),
                                "application/json",
                                token(base));
                delivered &= num(res.get("code")) == 0;
            }
            if (delivered) s.db.update("UPDATE mall_message SET pushed=1 WHERE id=?", m.get("id"));
        }
    }
}
