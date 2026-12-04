package xiaozhi.modules.education;
import java.util.concurrent.atomic.AtomicLong;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class EducationLookupContextTest {
    @Test void contextsAreIsolatedAndExpireWithoutKeepingConversations(){
        var clock=new AtomicLong(1000);var cache=new EducationLookupContext(clock::get);
        cache.remember("childA|macA|version1","明");
        assertEquals("明",cache.recent("childA|macA|version1"));
        for(String key:new String[]{"childB|macA|version1","childA|macB|version1","childA|macA|version2"})assertNull(cache.recent(key));
        clock.addAndGet(600000);assertNull(cache.recent("childA|macA|version1"));
    }
    @Test void boundedCapacityAndTheLatestExplicitLookupTakePrecedence(){
        var cache=new EducationLookupContext(()->1000);
        for(int i=0;i<1025;i++)cache.remember("key"+i,"明");
        assertNull(cache.recent("key0"));assertEquals("明",cache.recent("key1024"));
        cache.remember("key1024","名");assertEquals("名",cache.recent("key1024"));
        cache.remember("key1024","ship");assertEquals("ship",cache.recent("key1024"));
        cache.remember("key1024","a.m.");assertEquals("a.m.",cache.recent("key1024"));
        cache.remember("key1024","not / a dictionary query");assertNull(cache.recent("key1024"));
    }
}
