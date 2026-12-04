package xiaozhi.modules.device.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Map;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import xiaozhi.common.constant.Constant;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.sys.service.SysParamsService;

/** Internal server-to-server transport. Device ownership is checked before calling. */
@Service
@RequiredArgsConstructor
public class DeviceControlBridge {
    private final SysParamsService params;
    private final ObjectMapper json;
    private final HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2))
        .version(HttpClient.Version.HTTP_1_1).followRedirects(HttpClient.Redirect.NEVER).build();

    public Object list(String mac) { return request(mac,null); }
    public Map<String,Object> call(String mac,String name,Map<String,Object> arguments) {
        return request(mac,Map.of("name",name,"arguments",arguments==null?Map.of():arguments));
    }
    public void revalidate(String mac) {
        request(mac, Map.of(), "revalidate", Duration.ofSeconds(4));
    }
    private Map<String,Object> request(String mac,Map<String,Object> body) {
        return request(mac, body, "tools", Duration.ofSeconds(30));
    }
    private Map<String,Object> request(String mac,Map<String,Object> body,String path,Duration timeout) {
        String endpoint=params.getValue("server.device_control_api",true);
        if (endpoint==null || endpoint.isBlank() || "null".equals(endpoint)) return null;
        String device=DeviceDiagnosticsService.mac(mac);
        try {
            URI base=URI.create(endpoint.strip());
            if (!java.util.Set.of("http","https").contains(base.getScheme()) || base.getHost()==null || base.getUserInfo()!=null
                || base.getQuery()!=null || base.getFragment()!=null || !(base.getPath().isEmpty() || "/".equals(base.getPath())))
                throw new RenException("设备管理服务地址须为 HTTP(S) 主机地址");
            String secret=params.getValue(Constant.SERVER_SECRET,false);
            if (secret==null || secret.isBlank()) throw new RenException("设备管理服务密钥未配置");
            HttpRequest.Builder request=HttpRequest.newBuilder(base.resolve("/internal/devices/"+device+"/"+path))
                .timeout(timeout).header("Authorization","Bearer "+secret);
            if (body==null) request.GET();
            else request.header("Content-Type","application/json").POST(HttpRequest.BodyPublishers.ofString(json.writeValueAsString(body),StandardCharsets.UTF_8));
            HttpResponse<String> response=client.send(request.build(),HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
            // Only a definitive absence permits MQTT fallback. Ambiguous writes
            // and timeouts must not be dispatched a second time.
            if (response.statusCode()==404) return null;
            if (response.statusCode()==401) throw new RenException("设备管理服务鉴权失败，请检查服务配置");
            if (response.statusCode()==409) throw new RenException("设备管理连接正在初始化，请稍后重试");
            if (response.statusCode()!=200) throw new RenException("设备管理命令未完成，请检查设备连接和运行状态");
            return json.readValue(response.body(),new TypeReference<>(){});
        } catch (RenException error) {
            throw error;
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt(); throw new RenException("设备管理请求已中断");
        } catch (Exception error) {
            throw new RenException("设备管理服务暂不可达，命令结果需重新确认");
        }
    }
}
