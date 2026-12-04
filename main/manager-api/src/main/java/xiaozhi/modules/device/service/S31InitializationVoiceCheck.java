package xiaozhi.modules.device.service;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.ProxySelector;
import java.net.URI;
import java.net.URLDecoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Arrays;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import xiaozhi.modules.sys.service.SysParamsService;

@Component
public class S31InitializationVoiceCheck {
    public static final double THRESHOLD = 0.67000;
    private static final String POLICY = "s31-owner-campp-067-v2";
    private static final Logger LOG = LoggerFactory.getLogger(S31InitializationVoiceCheck.class);

    private final SysParamsService params;
    private final ObjectMapper json;
    private final String privateUrl;
    private final HttpClient http = HttpClient.newBuilder()
            .proxy(ProxySelector.of(null)).connectTimeout(Duration.ofSeconds(2))
            .followRedirects(HttpClient.Redirect.NEVER).version(HttpClient.Version.HTTP_1_1).build();

    public S31InitializationVoiceCheck(SysParamsService params, ObjectMapper json,
            @Value("${xiaozhi.s31-initialization.voiceprint-url:}") String privateUrl) {
        this.params = params;
        this.json = json;
        this.privateUrl = privateUrl;
    }

    private record Endpoint(URI identify, String key) {}

    private Endpoint endpoint() {
        try {
            String url = privateUrl.isBlank() ? params.getValue("server.voice_print", true) : privateUrl;
            URI configured = URI.create(url);
            String host = configured.getHost();
            if (host == null || !host.matches("[0-9]{1,3}(\\.[0-9]{1,3}){3}")
                    || !"http".equalsIgnoreCase(configured.getScheme()) || configured.getPort() <= 0
                    || configured.getUserInfo() != null || configured.getFragment() != null
                    || !"/voiceprint/health".equals(configured.getPath())) {
                return null;
            }
            InetAddress address = InetAddress.getByName(host);
            if (!address.isLoopbackAddress() && NetworkInterface.getByInetAddress(address) == null) return null;

            String key = null;
            for (String item : configured.getRawQuery().split("&")) {
                if (item.startsWith("key=")) {
                    if (key != null) return null;
                    key = URLDecoder.decode(item.substring(4), StandardCharsets.UTF_8);
                }
            }
            if (key == null || !key.matches("[!-~]{1,512}")) return null;
            // The configured provider serves the local interface and loopback. Keep verification traffic on loopback.
            return new Endpoint(new URI("http", null, "127.0.0.1", configured.getPort(),
                    "/voiceprint/identify", null, null), key);
        } catch (Exception invalid) {
            return null;
        }
    }

    public boolean configured() {
        return endpoint() != null;
    }

    public record Match(Double score, String retryReason) {}

    public Match identify(String speaker, byte[] pcm) throws IOException, InterruptedException {
        Endpoint endpoint = endpoint();
        if (endpoint == null || speaker == null || !speaker.matches("[0-9a-f]{32}")) {
            return reject("invalid_provider_configuration");
        }
        String boundary = UUID.randomUUID().toString();
        String fields = "--" + boundary + "\r\nContent-Disposition: form-data; name=\"speaker_ids\"\r\n\r\n"
                + speaker + "\r\n--" + boundary + "\r\nContent-Disposition: form-data; name=\"file\"; "
                + "filename=\"verify.wav\"\r\nContent-Type: audio/wav\r\n\r\n";
        byte[] wav = wav(pcm);
        try {
            var request = HttpRequest.newBuilder(endpoint.identify()).timeout(Duration.ofSeconds(12))
                    .header("Authorization", "Bearer " + endpoint.key())
                    .header("Content-Type", "multipart/form-data; boundary=" + boundary)
                    .POST(HttpRequest.BodyPublishers.concat(HttpRequest.BodyPublishers.ofString(fields),
                            HttpRequest.BodyPublishers.ofByteArray(wav),
                            HttpRequest.BodyPublishers.ofString("\r\n--" + boundary + "--\r\n"))).build();
            var response = http.send(request, HttpResponse.BodyHandlers.ofInputStream());
            try (var body = response.body()) {
                if (response.statusCode() != 200) {
                    LOG.info("S31 initialization voice check rejected (provider_http_status, status={})",
                            response.statusCode());
                    return new Match(null, "voice_unavailable");
                }
                if (!POLICY.equals(response.headers().firstValue("X-Voiceprint-Policy").orElse(null))) {
                    return reject("unexpected_provider_policy");
                }
                byte[] document = body.readNBytes(4097);
                if (document.length > 4096) return reject("invalid_provider_response");
                JsonNode match;
                try {
                    match = json.readTree(document);
                } catch (JsonProcessingException invalid) {
                    return reject("invalid_provider_response");
                }
                if (match == null || !match.isObject()) return reject("invalid_provider_response");
                switch (match.path("kind").asText()) {
                    case "no_speech": return unmatched("provider_no_speech");
                    case "other": return unmatched("provider_other");
                    case "uncertain": return unmatched("provider_uncertain");
                    case "owner": break;
                    default: return reject("invalid_provider_response");
                }
                if (!speaker.equals(match.path("speaker_id").asText())) return reject("unexpected_speaker");
                if (!match.path("score").isNumber()) return reject("invalid_provider_response");
                double score = match.path("score").doubleValue();
                if (score > 1 || !Double.isFinite(score)) return reject("invalid_provider_response");
                if (score >= THRESHOLD) return new Match(score, null);
                return unmatched("score_outside_accepted_range");
            }
        } finally {
            Arrays.fill(wav, (byte) 0);
        }
    }

    private static Match reject(String reason) {
        LOG.info("S31 initialization voice check rejected ({})", reason);
        return new Match(null, "voice_unavailable");
    }

    private static Match unmatched(String reason) {
        LOG.info("S31 initialization voice check rejected ({})", reason);
        return new Match(null, "voice_not_matched");
    }

    private static byte[] wav(byte[] pcm) {
        return ByteBuffer.allocate(44 + pcm.length).order(ByteOrder.LITTLE_ENDIAN)
                .put(new byte[]{'R', 'I', 'F', 'F'}).putInt(36 + pcm.length)
                .put(new byte[]{'W', 'A', 'V', 'E', 'f', 'm', 't', ' '}).putInt(16)
                .putShort((short) 1).putShort((short) 1).putInt(16000).putInt(32000)
                .putShort((short) 2).putShort((short) 16).put(new byte[]{'d', 'a', 't', 'a'})
                .putInt(pcm.length).put(pcm).array();
    }
}
