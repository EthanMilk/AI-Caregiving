package xiaozhi.modules.monitor;

import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class ChassisVoiceCommandsTest {
    @Test void explicitMotionRequestsHaveTypedDirections() {
        for(String text:List.of("前进","请前进","往前走一点","让底座向前移动一下","元崽，请你前进一下"))
            assertEquals(Map.of("kind","CHASSIS_MOVE","direction","FORWARD"),MonitorPolicy.deviceAction(text,null),text);
        assertEquals("BACKWARD",MonitorCommands.device("后退一下",null).get("direction"));
        assertEquals("LEFT",MonitorCommands.device("向左转",null).get("direction"));
        assertEquals("RIGHT",MonitorCommands.device("往右转一点",null).get("direction"));
    }
    @Test void negationsNarrationAndSimilarSoundingWordsCannotMoveTheRobot() {
        for(String text:List.of("不要前进","请不要往前走","你别后退","不用向左转","不能右转",
                "前进是什么意思","你能前进吗","能不能前进一下","他说前进","故事里机器人前进了",
                "如果机器人前进","我想前进","我们要前进","我的答案是前进","请进","前景","前进后退",
                "前进一下不要后退","他说“前进”"))
            assertNull(MonitorCommands.device(text,null),text);
    }
    @Test void repeatedMovementCannotBecomeRepeatedOrDelayedMotorOutput() {
        for(String text:List.of("前进前进","前进，前进","后退后退","左转左转左转"))
            assertEquals("INFO",MonitorCommands.device(text,null).get("kind"),text);
    }
    @Test void anExplicitCommandFollowingAPauseRemainsAnExplicitHardwareAction() {
        assertEquals("FORWARD",MonitorCommands.device(MonitorCommands.afterInterruption("停一下，前进"),null).get("direction"));
        assertNull(MonitorCommands.device(MonitorCommands.afterInterruption("停一下，不要前进"),null));
    }
}
