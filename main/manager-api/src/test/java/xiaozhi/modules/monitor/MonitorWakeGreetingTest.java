package xiaozhi.modules.monitor;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class MonitorWakeGreetingTest {
    @Test void newWakeDoesNotRepeatAndRetriesKeepTheirAcknowledgement() {
        String previous = null;
        for (int i = 0; i < 50; i++) {
            String session = "wake-" + i;
            String greeting = MonitorWakeGreeting.next("greeting-device", session);
            assertNotEquals(previous, greeting);
            assertEquals(greeting, MonitorWakeGreeting.next("greeting-device", session));
            assertTrue(greeting.length() < 24);
            assertFalse(greeting.contains("开始陪伴"));
            previous = greeting;
        }
    }

    @Test void anotherDeviceDoesNotChangeTheFirstDevicesRetry() {
        String first = MonitorWakeGreeting.next("first-device", "current");
        MonitorWakeGreeting.next("another-device", "another");
        assertEquals(first, MonitorWakeGreeting.next("first-device", "current"));
    }
}
