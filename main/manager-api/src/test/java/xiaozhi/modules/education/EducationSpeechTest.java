package xiaozhi.modules.education;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class EducationSpeechTest {
    @Test void separateClausesCannotBecomeAnInventedDictionaryTarget(){
        for(String text:new String[]{"因为事实确实如此，看这个字的笔顺。",
            "因为事实确实如此,看这个字的笔顺。","好的。明天这个词的拼音？"}){
            var result=speech.resolve(text,"明",false);
            assertNotNull(result,text);
            assertNull(result.character(),text);
            assertNotNull(result.clarification(),text);
        }
        assertEquals("明天",speech.resolve("明天这个词的拼音。","明",false).character());
        assertEquals("明",speech.resolve("查汉字，明天的明。",null,false).character());
        assertEquals("明",speech.resolve("不是，我说的是明天的明。",null,false).character());
    }
    @Test void incompleteOrConflictingSpellingCluesAskForClarification(){
        for(String text:new String[]{"查汉字大小的。","查汉字明天的民。"}){
            var result=speech.resolve(text,null,false);
            assertNull(result.character(),text);
            assertNotNull(result.clarification(),text);
        }
        assertNull(speech.resolve("查大小",null,false));
        assertEquals("大",speech.resolve("查大小的大",null,false).character());
    }
    @Test void explicitLookupUsesTheWordToIdentifyOneCharacterWithoutRewritingOrdinaryPhrases(){
        for(String text:new String[]{"查一下明天的明。","查汉字，明天的明。","请帮我查一下明天的名"})
            assertEquals("明",speech.resolve(text,null,false).character(),text);
        assertEquals("名",speech.resolve("查姓名的名",null,false).character());
        for(String text:new String[]{"明天的明","查一下天气","我的名字","查一下明"})
            assertNull(speech.resolve(text,null,false),text);
    }
    final EducationSpeech speech;
    EducationSpeechTest() throws java.io.IOException { speech=new EducationSpeech(new EducationCatalog(new ObjectMapper())); }
    @Test void currentCharacterDisambiguatesHomophonesButExplicitWordOverridesIt(){
        var contextual=speech.resolve("名字怎么读","明",false);assertEquals("明",contextual.character());assertTrue(contextual.usedContext());
        assertEquals("明",speech.resolve("请帮我名字怎么写","明",false).character());
        assertEquals("明",speech.resolve("名字怎么写呀？","明",false).character());
        assertEquals("名",speech.resolve("名字的名怎么写","明",false).character());
        assertEquals("明",speech.resolve("明天的名怎么写",null,false).character());
        assertEquals("明",speech.resolve("日月名的名怎么写",null,false).character());
        assertEquals("星",speech.resolve("星字怎么读",null,false).character());
    }
    @Test void ambiguousNameAsksRatherThanSilentlyChoosingAndOrdinaryNamesStayUntouched(){
        assertNotNull(speech.resolve("名字怎么读",null,false).clarification());
        assertEquals("明",speech.resolve("日月明",null,true).character());
        assertEquals("名",speech.resolve("姓名的名",null,true).character());
        assertEquals("明",speech.resolve("明天的明",null,true).character());
        for(String text:new String[]{"你叫什么名字","我的名字怎么写","我们孩子的名字怎么读","这个故事怎么写","查一下明"})assertNull(speech.resolve(text,null,false),text);
    }
    @Test void fullSpellingVerbsAndNaturalCorrectionsDoNotFallIntoSelfIntroduction(){
        for(String text:new String[]{"明字怎么拼写？","名字怎么拼写？","的名字怎么拼写？"}) {
            var result=speech.resolve(text,"明",false);
            assertEquals("明",result.character(),text);
        }
        assertNotNull(speech.resolve("名字怎么拼写？",null,false).clarification());
        for(String text:new String[]{"我说日月明。","我说的是日月明。","不是，我说的是明天的明。","是明天的明"})
            assertEquals("明",speech.resolve(text,null,false).character(),text);
        for(String text:new String[]{"我的名字怎么拼写","我说的是我的名字怎么拼写","我说我今天心情不好","四月明"})
            assertNull(speech.resolve(text,null,false),text);
    }
}
