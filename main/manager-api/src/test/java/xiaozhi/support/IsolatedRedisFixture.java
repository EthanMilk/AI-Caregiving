package xiaozhi.support;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assumptions.assumeTrue;
import java.util.concurrent.TimeUnit;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.RedisTemplate;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.test.util.ReflectionTestUtils;
import xiaozhi.common.redis.RedisConfig;
import xiaozhi.common.redis.RedisUtils;

/** Real serializers and Redis operations, restricted to an explicitly owned test process. */
public final class IsolatedRedisFixture implements AutoCloseable {
    public static final String OWNER_KEY="xiaozhi:test-fixture:owner";
    private final LettuceConnectionFactory factory;
    private final RedisTemplate<String,Object> template;
    public final RedisUtils redis;
    public static void requireTestPort(String value) {
        if(!"26379".equals(value))throw new IllegalArgumentException("Redis integration requires dedicated loopback test port 26379");
    }
    public static IsolatedRedisFixture open() {
        String port=System.getenv("XIAOZHI_TEST_REDIS_PORT"),owner=System.getenv("XIAOZHI_TEST_REDIS_OWNER");
        assumeTrue(port!=null&&owner!=null,"explicit isolated Redis fixture required");
        requireTestPort(port);
        if(owner.length()<32)throw new IllegalArgumentException("Redis fixture ownership token required");
        return new IsolatedRedisFixture(owner);
    }
    private IsolatedRedisFixture(String owner) {
        factory=new LettuceConnectionFactory("127.0.0.1",26379);
        try {
            factory.afterPropertiesSet();factory.start();
            var strings=new StringRedisTemplate(factory);
            assertEquals(owner,strings.opsForValue().get(OWNER_KEY),"Redis fixture ownership mismatch; no test data written");
            var config=new RedisConfig();ReflectionTestUtils.setField(config,"factory",factory);
            template=config.redisTemplate();template.afterPropertiesSet();
            redis=new RedisUtils();ReflectionTestUtils.setField(redis,"redisTemplate",template);
        }catch(RuntimeException|Error failure){factory.destroy();throw failure;}
    }
    public Long ttl(String key){return template.getExpire(key,TimeUnit.SECONDS);}
    @Override public void close(){factory.destroy();}
}
