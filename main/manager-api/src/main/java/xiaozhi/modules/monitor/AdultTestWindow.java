package xiaozhi.modules.monitor;

import java.io.IOException;
import java.io.StringReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.Map;
import java.util.Optional;
import java.util.Properties;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** Operator-only, expiring time-limit exemption for one adult simulation device. */
@Component
public final class AdultTestWindow {
    private final String settingsFile;

    public AdultTestWindow(@Value("${companion.adult-test-window-file:}") String settingsFile) {
        this.settingsFile = settingsFile;
    }

    public static AdultTestWindow disabled() { return new AdultTestWindow(""); }

    public boolean active(Map<String, Object> child, String mac) {
        return expiresAt(child, mac).isPresent();
    }

    public Optional<Instant> expiresAt(Map<String, Object> child, String mac) {
        return expiresAt(child, mac, Instant.now());
    }

    Optional<Instant> expiresAt(Map<String, Object> child, String mac, Instant now) {
        if (settingsFile == null || settingsFile.isBlank() || child == null || mac == null)
            return Optional.empty();
        String nickname = String.valueOf(child.get("nickname"));
        if (!nickname.contains("成人模拟")) return Optional.empty();
        try (var input = Files.newInputStream(Path.of(settingsFile))) {
            byte[] content = input.readNBytes(4097);
            if (content.length > 4096) return Optional.empty();
            var settings = new Properties();
            settings.load(new StringReader(new String(content, StandardCharsets.UTF_8)));
            String childId = settings.getProperty("childId", "");
            String deviceMac = settings.getProperty("deviceMac", "");
            if (!childId.matches("[a-f0-9]{32}") || !childId.equals(child.get("id"))
                    || !deviceMac.matches("[a-f0-9]{2}(?::[a-f0-9]{2}){5}")
                    || !deviceMac.equals(mac)) return Optional.empty();
            Instant start = Instant.parse(settings.getProperty("startsAt", ""));
            Instant end = Instant.parse(settings.getProperty("expiresAt", ""));
            Duration length = Duration.between(start, end);
            if (length.isZero() || length.isNegative() || length.compareTo(Duration.ofHours(24)) > 0
                    || now.isBefore(start) || !now.isBefore(end)) return Optional.empty();
            return Optional.of(end);
        } catch (IOException | RuntimeException error) {
            return Optional.empty();
        }
    }
}
