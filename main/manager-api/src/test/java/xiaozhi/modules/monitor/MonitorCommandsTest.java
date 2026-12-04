package xiaozhi.modules.monitor;

import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class MonitorCommandsTest {
    @Test void aBareTargetValueRequiresTheExplicitVerifiedValuePromptAndCannotBecomeAWriteFromOrdinaryConversation() {
        var asked=Map.of("kind","VOLUME","valueRequested",true);
        for(String text:List.of("六十","60%","百分之六十","六十吧"))
            assertEquals(Map.of("kind","VOLUME","value",60),MonitorCommands.device(text,asked),text);
        assertNull(MonitorCommands.device("六十","VOLUME"));
        assertNull(MonitorCommands.device("六十",Map.of("kind","VOLUME")));
        assertNull(MonitorCommands.device("六十",Map.of("valueRequested",true,"unknown",true)));
        for(String text:List.of("不要六十","我的答案是六十")) assertNull(MonitorCommands.device(text,asked));
        for(String text:List.of("6060","三十三十","一百零一"))
            assertEquals("INFO",MonitorCommands.device(text,asked).get("kind"),text);
    }
    @Test void anExplicitSettingWithoutAValueFirstReadsStatusAndAsksRatherThanClaimingSuccess() {
        assertEquals(Map.of("kind","VOLUME_READ","askValue",true),MonitorCommands.device("调整音量",null));
        assertEquals(Map.of("kind","BRIGHTNESS_READ","askValue",true),MonitorCommands.device("调节屏幕亮度",null));
        for(String text:List.of("不要调整音量","怎么调整音量","他说调整音量"))
            assertNull(MonitorCommands.device(text,null),text);
    }
    @Test void repeatedRetriesOfTheSameAbsoluteSettingAreIdempotentButConflictingOrRelativeRetriesDoNotWrite() {
        for(String text:List.of("调到60%调到60%，。","调到60%调到60%调到60%","请调到60%，请调到60%。"))
            assertEquals(Map.of("kind","VOLUME","value",60),MonitorCommands.device(text,"VOLUME"),text);
        assertEquals(Map.of("kind","BRIGHTNESS","value",60),MonitorCommands.device("亮度调到60%，亮度调到60%",null));
        for(String text:List.of("调到60%调到70%","调高音量调高音量","像这营调到百分之百。"))
            assertEquals("INFO",MonitorCommands.device(text,"VOLUME").get("kind"),text);
        for(String text:List.of("现在的音量是多少？现在的音量是多少？","现在的音量是多少？视现在的音量是多少？"))
            assertEquals(Map.of("kind","VOLUME_READ"),MonitorCommands.device(text,null),text);
        for(String text:List.of("不要调到60%不要调到60%","他说“调到60%调到60%”",
                "我的答案是调到60%","我喜欢把音量调到60%","昨天把音量调到60%"))
            assertNull(MonitorCommands.device(text,"VOLUME"),text);
    }
    @Test void anEllipticalSettingUsesOnlyTheVerifiedTargetAndNeverGuessesFromAnArbitrarySentence() {
        assertEquals(Map.of("kind","VOLUME","value",100),MonitorCommands.device("调到百分之百。","VOLUME"));
        assertEquals(Map.of("kind","BRIGHTNESS","value",70),MonitorCommands.device("那就调到百分之七十","BRIGHTNESS"));
        assertEquals(Map.of("kind","VOLUME","value",50),MonitorCommands.device("元崽，请设为五十吧","VOLUME"));
        assertEquals("VOLUME",MonitorCommands.device("把音量调到60%","BRIGHTNESS").get("kind"));
        for(Object missing:List.of("", "CAMERA", Map.of("kind","VOLUME")))
            assertEquals("INFO",MonitorCommands.device("调到百分之百",missing).get("kind"));
        assertEquals("INFO",MonitorCommands.device("调到100",null).get("kind"));
        assertEquals("INFO",MonitorCommands.device("调到一百二十","VOLUME").get("kind"));
        for(String text:List.of("不要调到100","调到100是什么意思","他说调到70","他说“调到70”","调到70吗","百分之七十","我的答案是70","讲一个故事"))
            assertNull(MonitorCommands.device(text,"VOLUME"),text);
    }
    @Test void allOttoVariantsMapToExactDeviceIdsWithoutTreatingFeelingsAsCommands() {
        String[][] entries={{"待机","neutral"},{"开心","happy"},{"大笑","laughing"},{"搞怪","funny"},
            {"难过","sad"},{"生气","angry"},{"哭泣","crying"},{"爱心","loving"},{"害羞","embarrassed"},
            {"惊讶","surprised"},{"震惊","shocked"},{"思考","thinking"},{"眨眼","winking"},{"耍酷","cool"},
            {"放松","relaxed"},{"美味","delicious"},{"亲亲","kissy"},{"自信","confident"},{"困倦","sleepy"},
            {"傻笑","silly"},{"困惑","confused"}};
        for(String[] entry:entries) {
            assertEquals(entry[1],MonitorCommands.device("播放浅色"+entry[0]+"表情").get("animation"));
            assertEquals("dark_"+entry[1],MonitorCommands.device("元仔，请播放深色"+entry[0]).get("animation"));
        }
        assertEquals("dark_winking",MonitorCommands.device("播放声色眨眼").get("animation"));
        assertEquals("ANIMATION_RESET",MonitorCommands.device("恢复自动表情").get("kind"));
        for(String text:List.of("开心","我今天很开心","不要播放深色眨眼","昨天它播放深色眨眼", "播放深色眨眼是什么意思", "他说“播放深色眨眼”", "播放不存在的表情"))
            assertNull(MonitorCommands.device(text),text);
    }
    @Test void naturalStopsDoNotMatchNegationOrReportedSpeech() {
        for(String s:List.of("关机","请关机吧","元仔，请帮我待机一下。","待机吧","先不聊了","我想结束聊天","你关机吧","你先待机吧","请你关机吧")) assertTrue(MonitorCommands.stop(s),s);
        for(String s:List.of("不要关机","我不想关机","为什么关机了","妈妈让我关机","他说“关机”","关机是什么意思","你不要关机","你关机的时候会怎样","你说关机了吗")) assertFalse(MonitorCommands.stop(s),s);
    }
    @Test void decliningAnExerciseDoesNotEndTheConversation() {
        for(String text:List.of("不用了","我不愿意","休息一下")) assertFalse(MonitorCommands.stop(text),text);
        assertTrue(MonitorCommands.declineAssent("我不愿意"));
        assertFalse(MonitorCommands.declineAssent("他不同意"));
        assertEquals("今天我想聊数学",MonitorCommands.assentRemainder("好的，今天我想聊数学"));
        assertNull(MonitorCommands.assentRemainder("她说好的，今天我想聊数学"));
        assertTrue(MonitorCommands.interrupt("元仔，先别说了"));
        for(String text:List.of("停","停一下","你先停一下","请你停一停吧","你暂时别讲了","等一下")) assertTrue(MonitorCommands.interrupt(text),text);
        for(String text:List.of("不要停一下","你别停下来","停一下是什么意思","他说停一下")) assertFalse(MonitorCommands.interrupt(text),text);
        assertFalse(MonitorCommands.interrupt("他让我说停一下"));
        assertEquals("把音量调小一点",MonitorCommands.afterInterruption("先停一下，把音量调小一点"));
        assertEquals("把音量调小一点",MonitorCommands.afterInterruption("先停一下把音量调小一点"));
        assertEquals("把音量调小一点",MonitorCommands.afterInterruption("元仔，先停一下，把音量调小一点"));
        assertEquals("现在音量是多少",MonitorCommands.afterInterruption("你先停一下现在音量是多少"));
        for(String text:List.of("停一下现在的音量是多少", "停一下？现在的音量是多少", "你先停一下，当前的音量是多少")) {
            String remainder=MonitorCommands.afterInterruption(text);
            assertEquals("VOLUME_READ",MonitorCommands.device(remainder).get("kind"),text);
        }
        assertEquals(-10,MonitorCommands.device("把你的声音调小一点").get("delta"));
        for(String text:List.of("他让我停一下，把音量调小一点","先停一下不要打开摄像头")) assertEquals(text,MonitorCommands.afterInterruption(text));
    }
    @Test void informedAssentAcceptsNaturalAcknowledgements() {
        for(String s:List.of("好的","哦，好的","嗯，我愿意","我愿意","请开始陪伴","开始陪伴吧","可以开始了","我们继续聊吧","我想聊聊","好我们开始聊吧")) assertTrue(MonitorCommands.assent(s),s);
        for(String s:List.of("不可以","我不愿意","她说好的","开始陪伴是什么意思")) assertFalse(MonitorCommands.assent(s),s);
    }
    @Test void siblingStoriesDoNotChangeTheSpeaker() {
        for(String s:List.of("我是姐姐，弟弟惹我生气","我是哥哥","故事里他说我是爸爸","我妈妈说换个人试试")) assertFalse(MonitorCommands.identityChange(s),s);
        for(String s:List.of("我是妈妈","我不是本人","换我来聊","我是爸爸，我来测试一下")) assertTrue(MonitorCommands.identityChange(s),s);
    }
    @Test void onlyExplicitPauseWithdrawsObservation() {
        assertTrue(MonitorCommands.pause("请不要记录了"));
        assertFalse(MonitorCommands.pause("故事里的孩子说不要记录"));
    }
    @Test void absoluteAndRelativeControlsAreTypedAndBounded() {
        assertEquals(30,MonitorCommands.device("把音量调到百分之三十").get("value"));
        assertEquals(30,MonitorCommands.device("请把声音调到三零").get("value"));
        assertEquals(-10,MonitorCommands.device("声音小一点吧").get("delta"));
        assertEquals(60,MonitorCommands.device("屏幕亮度调到60%").get("value"));
        assertEquals(60,MonitorCommands.device("屏幕调到60%，屏幕亮度").get("value"));
        assertEquals(70,MonitorCommands.device("请把屏幕设置成百分之七十").get("value"));
        assertEquals("VOLUME_READ",MonitorCommands.device("现在音量是多少？").get("kind"));
        assertEquals("VOLUME_READ",MonitorCommands.device("当前的声音有多少").get("kind"));
        for(String s:List.of("调高音量","请调大声音","把音量调高","音量提高一点","你的声音太小了")) assertEquals(10,MonitorCommands.device(s).get("delta"),s);
        for(String s:List.of("调低音量","请降低声音","把音量调小","声音降低一点","声音太大了")) assertEquals(-10,MonitorCommands.device(s).get("delta"),s);
        assertEquals("INFO",MonitorCommands.device("音量调到一百二十").get("kind"));
        for(String s:List.of("不要把音量调到30","他让我把音量调到30","调音量是怎么做的","不要调高音量","我不想调高音量","他让我调高音量","调高音量是什么意思")) assertNull(MonitorCommands.device(s),s);
    }
    @Test void photographyRequiresAnExplicitVisualRequest() {
        for(String s:List.of("打开摄像头","请把摄像头打开","拍张照片吧","帮我看看我手里的东西","打开摄像头，看看这是什么")) assertEquals("CAMERA",MonitorCommands.device(s).get("kind"),s);
        for(String s:List.of("不要打开摄像头","我说“打开摄像头”会怎样","帮我看看这件事怎么办","摄像头怎么工作")) assertNull(MonitorCommands.device(s),s);
        for(String s:List.of("关闭摄像头","停止视频预览","把相机关掉"))
            assertEquals("CAMERA_STOP",MonitorCommands.device(s).get("kind"),s);
        for(String s:List.of("实时打开摄像头","打开实时摄像头","开启视频预览","打开实时视频"))
            assertEquals("live",MonitorCommands.device(s).get("previewMode"),s);
        for(String s:List.of("不要实时打开摄像头","他说开启视频预览","不要关闭摄像头"))
            assertNull(MonitorCommands.device(s),s);
    }
}
