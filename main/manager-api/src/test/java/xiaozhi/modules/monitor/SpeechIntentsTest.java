package xiaozhi.modules.monitor;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class SpeechIntentsTest {
    @Test void sharedContractKeepsStopStandbyAndSettingBoundariesAligned() throws Exception {
        try(var input=getClass().getResourceAsStream("/speech/intents-v1.json")) {
            var document=new ObjectMapper().readTree(input);
            for(var row:document.path("cases")) {
                String text=row.path("text").asText();
                if(row.has("pause")) {
                    assertEquals(row.path("pause").asBoolean(),MonitorCommands.interrupt(text),text);
                    assertEquals(row.path("standby").asBoolean(),MonitorCommands.stop(text),text);
                }
                if(row.has("kind")) assertEquals(Map.of("kind",row.path("kind").asText(),
                    "value",row.path("value").asInt()),MonitorCommands.device(text),text);
            }
        }
    }
    @Test void malformedNumbersAndQuotedOrNegatedSettingsNeverWrite() {
        for(String number:List.of("三十三十","一百零一","101","6060","-1","60.5","1e2","一百一"))
            assertEquals(-1,SpeechIntents.number(number),number);
        for(String text:List.of("不要调到90%音量","调到90%音量是什么意思","他说调到90%音量","他说“调到90%音量”"))
            assertNull(MonitorCommands.device(text,null),text);
    }
    @Test void stopWithNewCommandKeepsRemainderIncludingAssistantAliasAndNoPunctuation() {
        assertEquals("现在音量是多少",MonitorCommands.afterInterruption("元崽，请暂停一下，现在音量是多少"));
        assertEquals("把音量调到60%",MonitorCommands.afterInterruption("元崽别念了把音量调到60%"));
        assertEquals(Map.of("kind","VOLUME","value",60), MonitorCommands.device(
            MonitorCommands.afterInterruption("停一下调到60%"),"VOLUME"));
        assertEquals(Map.of("kind","VOLUME","value",60), MonitorCommands.device(
            MonitorCommands.afterInterruption("等等，六十"),Map.of("kind","VOLUME","valueRequested",true)));
        for(String text:List.of("不要停一下把音量调到60%","他说“停一下”现在音量是多少"))
            assertEquals(text,MonitorCommands.afterInterruption(text));
    }
}
