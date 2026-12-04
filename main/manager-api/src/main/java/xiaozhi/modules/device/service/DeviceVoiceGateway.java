package xiaozhi.modules.device.service;

import java.util.Locale;
import java.util.regex.Pattern;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import xiaozhi.modules.device.dto.DeviceReportRespDTO;

@Component
public class DeviceVoiceGateway {
    private static final Pattern DNS_NAME = Pattern.compile(
            "(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}");
    private static final Pattern MAC = Pattern.compile("(?:[0-9a-f]{2}:){5}[0-9a-f]{2}");

    private final String host;
    private final String mac;

    public DeviceVoiceGateway(@Value("${xiaozhi.device-gateway.host:}") String host,
            @Value("${xiaozhi.device-gateway.mac:}") String mac) {
        this.host = host.trim().toLowerCase(Locale.ROOT);
        this.mac = mac.trim().toLowerCase(Locale.ROOT);
        if (!this.host.isEmpty() || !this.mac.isEmpty()) {
            if (!DNS_NAME.matcher(this.host).matches() || !MAC.matcher(this.mac).matches()) {
                throw new IllegalArgumentException("Device gateway needs a DNS hostname and a device MAC address");
            }
        }
    }

    /** Called only after the Manager has accepted the device's signed OTA report. */
    public void useFor(String deviceId, String requestHost, DeviceReportRespDTO response) {
        if (!host.isEmpty() && mac.equalsIgnoreCase(deviceId) && host.equalsIgnoreCase(requestHost)
                && response.getWebsocket() != null) {
            response.getWebsocket().setUrl("wss://" + host + "/xiaozhi/v1/");
        }
    }
}
