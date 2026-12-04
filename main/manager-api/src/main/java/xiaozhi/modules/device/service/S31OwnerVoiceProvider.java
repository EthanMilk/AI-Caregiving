package xiaozhi.modules.device.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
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
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import xiaozhi.modules.sys.service.SysParamsService;

@Component
@RequiredArgsConstructor
public class S31OwnerVoiceProvider {
    private final SysParamsService params;
    private final ObjectMapper json;
    @Value("${xiaozhi.s31-owner-setup.private-voiceprint-url:}")
    private String privateEndpoint = "";
    private final HttpClient http = HttpClient.newBuilder()
            .proxy(ProxySelector.of(null)).version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(3)).followRedirects(HttpClient.Redirect.NEVER).build();

    private record Endpoint(URI origin, String key) {}

    private Endpoint endpoint() {
        return parseEndpoint(privateEndpoint.isBlank()
                ? params.getValue("server.voice_print", true) : privateEndpoint);
    }

    private static Endpoint parseEndpoint(String value) {
        try {
            URI configured = URI.create(value);
            String host = configured.getHost();
            String scheme = configured.getScheme().toLowerCase(Locale.ROOT);
            if (host == null || configured.getUserInfo() != null || configured.getFragment() != null
                    || !(scheme.equals("https") || (scheme.equals("http")
                    && Set.of("127.0.0.1", "[::1]").contains(host)))) {
                return null;
            }
            String key = null;
            for (String parameter : configured.getRawQuery().split("&")) {
                if (parameter.startsWith("key=")) {
                    if (key != null) return null;
                    key = URLDecoder.decode(parameter.substring(4), StandardCharsets.UTF_8);
                }
            }
            if (key == null || !key.matches("[!-~]{1,512}")) return null;
            return new Endpoint(new URI(scheme, null, host, configured.getPort(), "/", null, null), key);
        } catch (Exception invalid) {
            return null;
        }
    }

    public boolean configured() {
        return endpoint() != null;
    }

    public boolean register(String speaker, byte[] pcm) throws IOException, InterruptedException {
        Endpoint endpoint = endpoint();
        if (endpoint == null) return false;
        String boundary = UUID.randomUUID().toString();
        String prefix = "--" + boundary + "\r\nContent-Disposition: form-data; name=\"speaker_id\"\r\n\r\n"
                + speaker + "\r\n--" + boundary + "\r\nContent-Disposition: form-data; name=\"file\"; "
                + "filename=\"enrollment.wav\"\r\nContent-Type: audio/wav\r\n\r\n";
        HttpRequest request = request(endpoint, "/voiceprint/register")
                .header("Content-Type", "multipart/form-data; boundary=" + boundary)
                .POST(HttpRequest.BodyPublishers.concat(HttpRequest.BodyPublishers.ofString(prefix),
                        HttpRequest.BodyPublishers.ofByteArray(wav(pcm)),
                        HttpRequest.BodyPublishers.ofString("\r\n--" + boundary + "--\r\n"))).build();
        var response = http.send(request, HttpResponse.BodyHandlers.ofByteArray());
        if (response.statusCode() != 200 || response.body().length > 4096) return false;
        var result = json.readTree(response.body());
        return result != null && result.path("success").isBoolean() && result.path("success").booleanValue();
    }

    static byte[] wav(byte[] pcm) {
        return ByteBuffer.allocate(44 + pcm.length).order(ByteOrder.LITTLE_ENDIAN)
                .put(new byte[]{'R', 'I', 'F', 'F'}).putInt(36 + pcm.length)
                .put(new byte[]{'W', 'A', 'V', 'E', 'f', 'm', 't', ' '}).putInt(16)
                .putShort((short) 1).putShort((short) 1).putInt(16000).putInt(32000)
                .putShort((short) 2).putShort((short) 16).put(new byte[]{'d', 'a', 't', 'a'})
                .putInt(pcm.length).put(pcm).array();
    }

    public void discard(String speaker) {
        Endpoint endpoint = endpoint();
        if (endpoint == null) return;
        try {
            http.send(request(endpoint, "/voiceprint/" + speaker).DELETE().build(),
                    HttpResponse.BodyHandlers.discarding());
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        } catch (IOException unavailable) {
            // A failed attempt ID is never exposed as an enrolled profile.
        }
    }

    private static HttpRequest.Builder request(Endpoint endpoint, String path) {
        return HttpRequest.newBuilder(endpoint.origin().resolve(path)).timeout(Duration.ofSeconds(8))
                .header("Authorization", "Bearer " + endpoint.key());
    }
}
