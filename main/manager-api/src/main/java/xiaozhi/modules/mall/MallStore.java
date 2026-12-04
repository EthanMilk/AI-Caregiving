package xiaozhi.modules.mall;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import xiaozhi.common.exception.RenException;
import xiaozhi.modules.security.user.SecurityUser;

import java.net.URI;
import java.util.*;

@Component
public class MallStore {
    final JdbcTemplate db;
    final ObjectMapper mapper;

    public MallStore(JdbcTemplate db, ObjectMapper mapper) {
        this.db = db;
        this.mapper = mapper;
    }

    static String id() {
        return UUID.randomUUID().toString().replace("-", "");
    }

    static RenException problem(String message) {
        return new RenException(message);
    }

    static long user() {
        Long id = SecurityUser.getUserId();
        if (id == null || id <= 0) throw problem("请先登录家长账号");
        return id;
    }

    static java.time.Instant timestamp(Object value) {
        if (value instanceof java.util.Date date) return date.toInstant();
        if (value instanceof java.time.LocalDateTime time)
            return time.atZone(java.time.ZoneId.of("Asia/Shanghai")).toInstant();
        throw problem("订单时间无效");
    }

    static int num(Object value) {
        return value == null ? 0 : new java.math.BigDecimal(value.toString()).intValueExact();
    }

    static int number(Map<String, ?> b, String key, int min, int max) {
        try {
            int value = num(b.get(key));
            if (value >= min && value <= max) return value;
        } catch (RuntimeException ignored) {
        }
        throw problem("请检查数值范围：" + key);
    }

    static String str(Map<String, ?> b, String key, int max) {
        String value = Objects.toString(b.get(key), "").trim();
        if (value.length() > max) throw problem("文字过长：" + key);
        return value;
    }

    static String required(Map<String, ?> b, String key, int max) {
        String value = str(b, key, max);
        if (value.isBlank()) throw problem("请填写：" + key);
        return value;
    }

    static String choice(String value, String... options) {
        if (!Arrays.asList(options).contains(value)) throw problem("选项无效");
        return value;
    }

    static boolean yes(Object v) {
        return Boolean.TRUE.equals(v)
                || "1".equals(String.valueOf(v))
                || "true".equalsIgnoreCase(String.valueOf(v));
    }

    static String url(String text, boolean art) {
        if (text.isEmpty()
                || (art
                        && Set.of("art:fox", "art:forest", "art:star", "art:rainbow")
                                .contains(text))) return text;
        if (text.matches("/mall-ui/media/[a-f0-9]{32}\\.(png|jpg|webp)")) return text;
        try {
            URI u = URI.create(text);
            if ("https".equals(u.getScheme()) && u.getHost() != null && u.getUserInfo() == null)
                return text;
        } catch (RuntimeException ignored) {
        }
        throw problem("请使用 HTTPS 链接或商城图片");
    }

    Map<String, Object> one(String sql, Object... args) {
        var rows = db.queryForList(sql, args);
        return rows.isEmpty() ? null : rows.getFirst();
    }

    Map<String, Object> must(String sql, Object... args) {
        var row = one(sql, args);
        if (row == null) throw problem("记录不存在或无权访问");
        return row;
    }

    String json(Object x) {
        try {
            return mapper.writeValueAsString(x);
        } catch (Exception e) {
            throw problem("数据格式错误");
        }
    }

    Map<String, Object> obj(Object v) {
        if (v == null) return new LinkedHashMap<>();
        try {
            return v instanceof Map
                    ? mapper.convertValue(v, new TypeReference<>() {})
                    : mapper.readValue(
                            v instanceof byte[] bytes
                                    ? new String(bytes, java.nio.charset.StandardCharsets.UTF_8)
                                    : v.toString(),
                            new TypeReference<>() {});
        } catch (Exception e) {
            throw problem("配置格式错误");
        }
    }

    List<Map<String, Object>> list(Object v) {
        try {
            return mapper.convertValue(v, new TypeReference<>() {});
        } catch (Exception e) {
            throw problem("明细格式错误");
        }
    }

    Map<String, Object> config(String kind, String id) {
        var r = must("SELECT data FROM mall_config WHERE kind=? AND id=? AND enabled=1", kind, id);
        return obj(r.get("data"));
    }

    void notice(long user, String source, String body) {
        db.update(
                "INSERT IGNORE INTO mall_message(user_id,source_key,body) VALUES(?,?,?)",
                user,
                source,
                body);
    }

    void audit(long user, String action, String target, String note) {
        db.update(
                "INSERT INTO mall_audit(actor,action,target,description) VALUES(?,?,?,?)",
                user,
                action,
                target,
                note);
    }

    Set<String> permissions(long actor) {
        var account = one("SELECT super_admin,status FROM sys_user WHERE id=?", actor);
        if (account == null || !yes(account.get("status"))) return Set.of();
        if (yes(account.get("super_admin")))
            return Set.of("SYSTEM", "GOODS", "CONTENT", "ORDERS", "SUPPORT", "FINANCE");
        var result = new HashSet<String>();
        for (var row :
                db.queryForList(
                        "SELECT c.data FROM mall_operator o JOIN mall_config c ON c.kind='ROLE' AND"
                                + " c.id=o.role_id AND c.enabled=1 WHERE o.user_id=?",
                        actor)) {
            var all = obj(row.get("data")).get("permissions");
            if (all instanceof List<?> items) items.forEach(p -> result.add(String.valueOf(p)));
        }
        return result;
    }

    void allow(long actor, String... required) {
        var grants = permissions(actor);
        if (Arrays.stream(required).noneMatch(grants::contains)) throw problem("当前账号没有此项运营权限");
    }
}
