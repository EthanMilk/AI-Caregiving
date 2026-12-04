package xiaozhi.common.utils;

import java.util.Locale;

public final class S31DeviceScope {
    public static final String MAC = resolve();

    private S31DeviceScope() {
    }

    private static String resolve() {
        String value = System.getenv().getOrDefault("XIAOZHI_S31_DEVICE_MAC", "")
                .strip().toLowerCase(Locale.ROOT);
        return value.matches("[0-9a-f]{2}(:[0-9a-f]{2}){5}") ? value : "02:00:00:00:00:31";
    }
}
