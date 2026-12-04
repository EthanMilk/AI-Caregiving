package xiaozhi.modules.mall;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.SecureRandom;
import java.util.*;

import javax.crypto.Cipher;
import javax.crypto.spec.*;

@Component
public class MallPrivacy {
    private final Path keyPath;
    private volatile byte[] key;
    private final SecureRandom random = new SecureRandom();

    public MallPrivacy(@Value("${mall.data-key-file:data/mall/commerce.key}") String location) {
        keyPath = Path.of(location).toAbsolutePath().normalize();
    }

    private synchronized byte[] key() throws Exception {
        if (key != null) return key;
        if (!Files.exists(keyPath)) {
            Files.createDirectories(keyPath.getParent());
            Path staging = Files.createTempFile(keyPath.getParent(), ".commerce-key-", ".tmp");
            try {
                if (staging.getFileSystem().supportedFileAttributeViews().contains("posix"))
                    Files.setPosixFilePermissions(
                            staging,
                            java.nio.file.attribute.PosixFilePermissions.fromString("rw-------"));
                byte[] generated = new byte[32];
                random.nextBytes(generated);
                Files.write(staging, generated);
                try {
                    Files.createLink(keyPath, staging);
                } catch (FileAlreadyExistsException existing) {
                }
            } finally {
                Files.deleteIfExists(staging);
            }
        }
        byte[] stored = Files.readAllBytes(keyPath);
        if (stored.length != 32) throw new IllegalStateException("商城数据密钥格式错误");
        key = stored;
        return key;
    }

    String seal(String plain, String scope) {
        try {
            byte[] nonce = new byte[12];
            random.nextBytes(nonce);
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
            c.init(
                    Cipher.ENCRYPT_MODE,
                    new SecretKeySpec(key(), "AES"),
                    new GCMParameterSpec(128, nonce));
            c.updateAAD(scope.getBytes(StandardCharsets.UTF_8));
            return Base64.getEncoder().encodeToString(nonce)
                    + "."
                    + Base64.getEncoder()
                            .encodeToString(c.doFinal(plain.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw MallStore.problem("商城加密存储暂不可用");
        }
    }

    String index(String value, String scope) {
        try {
            var mac = javax.crypto.Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(key(), "HmacSHA256"));
            var subkey = mac.doFinal(("index:" + scope).getBytes(StandardCharsets.UTF_8));
            mac.init(new SecretKeySpec(subkey, "HmacSHA256"));
            return HexFormat.of().formatHex(mac.doFinal(value.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw MallStore.problem("商城索引暂不可用");
        }
    }

    String optional(String value, String scope) {
        return value == null || value.isEmpty() ? null : seal(value, scope);
    }

    void openField(Map<String, Object> record, String field) {
        Object value = record.get(field);
        if (value != null)
            record.put(field, open(value.toString(), "order:" + record.get("id") + ":" + field));
    }

    String open(String value, String scope) {
        try {
            String[] parts = value.split("\\.", 2);
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
            c.init(
                    Cipher.DECRYPT_MODE,
                    new SecretKeySpec(key(), "AES"),
                    new GCMParameterSpec(128, Base64.getDecoder().decode(parts[0])));
            c.updateAAD(scope.getBytes(StandardCharsets.UTF_8));
            return new String(
                    c.doFinal(Base64.getDecoder().decode(parts[1])), StandardCharsets.UTF_8);
        } catch (Exception e) {
            throw MallStore.problem("商城数据读取失败，请检查数据密钥");
        }
    }
}
