package xiaozhi.common.logging;

import java.util.regex.Pattern;
import java.util.LinkedHashSet;

/** Removes credentials from rendered messages, SQL parameters and exception stacks. */
public final class SecretRedactor {
    private SecretRedactor() { }
    private static final LinkedHashSet<String> KNOWN = new LinkedHashSet<>();
    private static final Pattern FIELDS = Pattern.compile(
        "(?i)((?:[\"']?)(?:api[_-]?key|access[_-]?token|personal_access_token|access_key_secret|secret_key|password|secret|device_key|authorization|token)(?:[\"']?)\\s*[:=]\\s*)(?:\"[^\"\\r\\n]*\"|'[^'\\r\\n]*'|[^\\s,;}\\]\\r\\n]+)");
    private static final Pattern BEARER = Pattern.compile("(?i)Bearer[ \\t]+[A-Za-z0-9._~+/-]+=*");
    private static final Pattern PROVIDER_KEY = Pattern.compile("(?<![A-Za-z0-9])[a-fA-F0-9]{32}\\.[A-Za-z0-9]{12,}|(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20,}");

    /** Covers unlabelled SQL values for local secrets without a provider prefix. */
    public static synchronized void register(String secret) {
        if (secret == null || secret.length() < 20 || "[REDACTED]".equals(secret)) return;
        KNOWN.add(secret);
        while (KNOWN.size() > 64) KNOWN.remove(KNOWN.iterator().next());
    }

    private static synchronized String redactKnown(String value) {
        for (String secret : KNOWN) value = value.replace(secret, "[REDACTED]");
        return value;
    }

    public static String redact(String rendered) {
        if (rendered == null) return null;
        String value = BEARER.matcher(redactKnown(rendered)).replaceAll("Bearer [REDACTED]");
        value = FIELDS.matcher(value).replaceAll("$1[REDACTED]");
        return PROVIDER_KEY.matcher(value).replaceAll("[REDACTED]");
    }
}
