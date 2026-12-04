package xiaozhi.modules.monitor;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.util.Map;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;
import xiaozhi.common.redis.RedisKeys;
import xiaozhi.common.redis.RedisUtils;

/** Recheck legacy bearer download links too: an old URL must not bypass child privacy. */
@Component
@RequiredArgsConstructor
public class MonitorPrivacyInterceptor implements HandlerInterceptor, WebMvcConfigurer {
    private final MonitorService monitor;
    private final RedisUtils redis;
    @Override public void addInterceptors(InterceptorRegistry registry) { registry.addInterceptor(this).addPathPatterns("/agent/**"); }
    @Override public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
        String path = request.getServletPath();
        String[] p = path.split("/");
        String agentId = null;
        if (path.matches("/agent/[^/]+/(sessions|chat-history)(/.*)?")) {
            if (path.endsWith("/chat-history/audio")) agentId = audioAgent(p[2]);
            else agentId = p[2];
        } else if (path.startsWith("/agent/chat-history/getDownloadUrl/") && p.length >= 5) {
            agentId = p[4];
        } else if (path.startsWith("/agent/chat-history/download/") && p.length >= 5) {
            Object info = redis.get(RedisKeys.getChatHistoryKey(p[4]));
            if (info != null) agentId = info.toString().split(":", 2)[0];
        } else if (path.startsWith("/agent/audio/") && p.length == 4) {
            agentId = audioAgent(p[3]);
        } else if (path.startsWith("/agent/play/") && p.length == 4) {
            Object audio = redis.get(RedisKeys.getAgentAudioIdKey(p[3]));
            if (audio != null) agentId = audioAgent(audio.toString());
        } else if (path.startsWith("/agent/saveMemory/") && p.length == 4) {
            Map<String,Object> device = monitor.one("SELECT agent_id FROM ai_device WHERE mac_address=?", p[3]);
            if (device != null) agentId = device.get("agent_id").toString();
        }
        if (agentId != null) monitor.blockLegacy(agentId);
        return true;
    }
    private String audioAgent(String audioId) {
        Map<String,Object> row = monitor.one("SELECT agent_id FROM ai_agent_chat_history WHERE audio_id=? LIMIT 1", audioId);
        return row == null ? null : row.get("agent_id").toString();
    }
}
