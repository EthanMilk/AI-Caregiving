package xiaozhi.modules.knowledge.config;

import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.EnableScheduling;

/**
 * 知识库模块定时任务配置
 * 启用 Spring Schedule 能力
 */
@Configuration
@org.springframework.boot.autoconfigure.condition.ConditionalOnProperty(
        name = "xiaozhi.scheduling.enabled", havingValue = "true", matchIfMissing = true)
@EnableScheduling
public class RAGTaskConfig {
}
